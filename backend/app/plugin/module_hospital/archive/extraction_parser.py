"""Normalize local PDF, image and Office parsing to archive source locations."""

import re
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

import cv2
import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageOps

from app.plugin.module_knowledge.parser.factory import DocumentProcessorFactory
from app.plugin.module_knowledge.parser.rapid_ocr import PDFIUM_LOCK

from .extraction_schema import (
    IMAGE_TYPES,
    LOW_CONFIDENCE,
    MAX_CELL_CHARS,
    MAX_COLS,
    MAX_FRAGMENT_CHARS,
    MAX_FRAGMENTS,
    MAX_PAGES,
    MAX_RENDER_EDGE,
    MAX_ROWS,
    MAX_TABLES,
    MAX_TOTAL_CHARS,
    OFFICE_TYPES,
    PDF,
)


class ExtractionError(Exception):
    """A stable failure code safe to expose in the archive workbench."""


def bounds(points):
    xs, ys = zip(*points, strict=True)
    return [round(float(min(1, max(0, value))), 5) for value in (min(xs), min(ys), max(xs), max(ys))]


def fragment(text, box=None, confidence=None):
    return {"text": text.strip(), "bbox": box, "confidence": confidence}


def native_fragments(page):
    left, bottom, right, top = page.get_bbox()
    width, height = right - left, top - bottom
    rotation = page.get_rotation()
    if min(width, height) <= 0:
        return []

    def display_point(x, y):
        u, v = (x - left) / width, (top - y) / height
        return {0: (u, v), 90: (1 - v, u), 180: (1 - u, 1 - v), 270: (v, 1 - u)}[rotation]

    items = []
    with closing(page.get_textpage()) as text_page:
        for index in range(min(text_page.count_rects(), MAX_FRAGMENTS + 1)):
            x1, y1, x2, y2 = text_page.get_rect(index)
            text = text_page.get_text_bounded(x1, y1, x2, y2).strip()
            if text:
                items.append(fragment(text, bounds([display_point(x1, y1), display_point(x2, y2)])))
    return items


def ocr_fragments(image):
    engine = DocumentProcessorFactory.get_processor("rapid_ocr")
    with image.convert("RGB") as rgb:
        result = engine.recognize_image(rgb)
    if not result.txts:
        return []
    return [
        fragment(
            text,
            bounds([(x / image.width, y / image.height) for x, y in box]),
            round(float(np.clip(score, 0, 1)), 4),
        )
        for text, box, score in zip(result.txts, result.boxes, result.scores, strict=True)
        if text.strip()
    ]


def line_centers(projection, minimum):
    indexes = np.flatnonzero(projection >= minimum)
    runs = np.split(indexes, np.where(np.diff(indexes) > 1)[0] + 1)
    return [int(run.mean()) for run in runs if len(run)]


def ruled_tables(gray, fragments):
    """Detect complete ruled grids and fill cells from source fragments."""
    height, width = gray.shape
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 12)
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, max(18, width // 30)), np.uint8))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((max(18, height // 35), 1), np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(cv2.bitwise_or(horizontal, vertical))
    tables = []
    for x, y, w, h, _ in sorted(components[1:], key=lambda part: (part[1], part[0])):
        if w < width * 0.15 or h < height * 0.035:
            continue
        ys = line_centers(np.count_nonzero(horizontal[y : y + h, x : x + w], axis=1), w * 0.75)
        xs = line_centers(np.count_nonzero(vertical[y : y + h, x : x + w], axis=0), h * 0.75)
        if not (3 <= len(ys) <= MAX_ROWS + 1 and 3 <= len(xs) <= MAX_COLS + 1):
            continue
        cells = [[[] for _ in xs[1:]] for _ in ys[1:]]
        for item in fragments:
            if item["bbox"] is None:
                continue
            x1, y1, x2, y2 = item["bbox"]
            cx, cy = (x1 + x2) * width / 2 - x, (y1 + y2) * height / 2 - y
            col = int(np.searchsorted(xs, cx, side="right")) - 1
            row = int(np.searchsorted(ys, cy, side="right")) - 1
            if 0 <= row < len(cells) and 0 <= col < len(cells[row]):
                cells[row][col].append((y1, x1, item["text"]))
        rows = [[" ".join(text for _, _, text in sorted(cell))[:MAX_CELL_CHARS] for cell in row] for row in cells]
        if not any(any(row) for row in rows):
            continue
        tables.append(
            {
                "bbox": bounds([((x + xs[0]) / width, (y + ys[0]) / height), ((x + xs[-1]) / width, (y + ys[-1]) / height)]),
                "rows": rows,
            }
        )
        if len(tables) == MAX_TABLES:
            break
    return tables


def visual_page(image, number, native=None, *, recognize=ocr_fragments):
    with image.convert("L") as grayscale:
        gray = np.asarray(grayscale)
        with grayscale.resize((128, 128), Image.Resampling.LANCZOS) as reduced:
            fingerprint = sha256(reduced.tobytes()).hexdigest()
    fragments = native if native is not None else recognize(image)
    warnings = []
    if not fragments:
        warnings.append("no_text")
    if any(item["confidence"] is not None and item["confidence"] < LOW_CONFIDENCE for item in fragments):
        warnings.append("low_confidence")
    if native is None:
        normalized = cv2.resize(gray, tuple(max(1, round(side * 800 / max(gray.shape))) for side in reversed(gray.shape)))
        if normalized.std() >= 5 and cv2.Laplacian(normalized, cv2.CV_64F).var() < 65:
            warnings.append("blurry")
    return {
        "number": number,
        "label": f"第 {number} 页",
        "kind": "page",
        "engine": "pdf_text" if native is not None else "rapid_ocr",
        "width": image.width,
        "height": image.height,
        "fragments": fragments,
        "tables": ruled_tables(gray, fragments),
        "warnings": warnings,
        "fingerprint": fingerprint,
    }


def pdf_pages(content, deadline, *, recognize):
    # PDFium is not thread safe. Keep the render/text operation scoped to one local document.
    with PDFIUM_LOCK, pdfium.PdfDocument(content) as document:
        if not 1 <= len(document) <= MAX_PAGES:
            raise ExtractionError("page_limit")
        for index in range(len(document)):
            if monotonic() >= deadline:
                raise ExtractionError("timeout")
            with closing(document[index]) as page:
                native = native_fragments(page)
                scale = min(2.5, MAX_RENDER_EDGE / max(page.get_size()))
                with closing(page.render(scale=scale)) as bitmap:
                    with bitmap.to_pil() as image:
                        yield visual_page(image, index + 1, native or None, recognize=recognize)


def parse_office_bytes(content, suffix):
    from app.plugin.module_knowledge.parser.unified import parse_local_office_document

    with BytesIO(content) as buffer, ZipFile(buffer) as archive:
        members = archive.infolist()
        if len(members) > 3000 or sum(item.file_size for item in members) > 80 * 1024 * 1024:
            raise ExtractionError("size_limit")
    with TemporaryDirectory(prefix="archive-parse-") as directory:
        path = Path(directory) / ("source" + suffix)
        path.write_bytes(content)
        return parse_local_office_document(path)


def office_pages(content, suffix):
    from docling_core.types.doc import TableItem, TextItem

    document = parse_office_bytes(content, suffix)
    pages = {}
    continuations = {}
    kind = {".xlsx": "sheet", ".pptx": "slide", ".docx": "document"}[suffix]
    labels = {"sheet": "工作表", "slide": "幻灯片", "document": "文档正文"}
    if len(document.pages) > MAX_PAGES:
        raise ExtractionError("page_limit")
    for item, _ in document.iterate_items():
        if not isinstance(item, (TableItem, TextItem)):
            continue
        provenance = item.prov[0] if item.prov else None
        source_number = provenance.page_no if provenance else 1
        label = labels[kind] if kind == "document" else f"{labels[kind]} {source_number}"
        if kind == "sheet" and item.parent is not None:
            parent = item.parent.resolve(document)
            if getattr(parent, "name", None):
                label = f"{label} · {parent.name}"
        if kind == "document":
            source_number = 1
        source_page = document.pages.get(source_number) if kind != "document" else None
        width = source_page.size.width if source_page else None
        height = source_page.size.height if source_page else None
        box = None
        if provenance and width and height:
            top = provenance.bbox.to_top_left_origin(height)
            box = bounds([(top.l / width, top.t / height), (top.r / width, top.b / height)])
        page = pages.setdefault(
            source_number,
            {
                "kind": kind,
                "label": label,
                "engine": "docling",
                "width": width,
                "height": height,
                "fragments": [],
                "tables": [],
                "warnings": [],
            },
        )
        if isinstance(item, TextItem) and item.text.strip() and len(page["fragments"]) <= MAX_FRAGMENTS:
            page["fragments"].append(fragment(item.text, box))
        elif isinstance(item, TableItem):
            start = round(top.t) + 1 if kind == "sheet" and box else 1
            add_office_table(page, continuations.setdefault(source_number, []), item.data, box, start)
    if not pages:
        raise ExtractionError("no_content")
    index = 0
    for source_number, page in sorted(pages.items()):
        sections = continuations.get(source_number, [])
        if page["fragments"] or page["tables"] or not sections:
            sections = [page, *sections]
        for section in sections:
            index += 1
            if index > MAX_PAGES:
                raise ExtractionError("page_limit")
            yield dict(section, number=index, source_number=source_number)


def add_office_table(page, sections, data, box, row_origin):
    nrows = data.num_rows
    ncols = min(data.num_cols, MAX_COLS)
    if not nrows or not ncols:
        return
    if nrows * ncols > 200_000:
        raise ExtractionError("size_limit")
    rows = [[""] * ncols for _ in range(nrows)]
    for cell in data.table_cells:
        row, col = cell.start_row_offset_idx, cell.start_col_offset_idx
        if 0 <= row < nrows and 0 <= col < ncols:
            rows[row][col] = cell.text[:MAX_CELL_CHARS]
    truncated = data.num_cols > MAX_COLS or any(len(cell.text) > MAX_CELL_CHARS for cell in data.table_cells)
    if nrows <= MAX_ROWS and len(page["tables"]) < MAX_TABLES:
        if truncated and "truncated" not in page["warnings"]:
            page["warnings"].append("truncated")
        page["tables"].append({"bbox": box, "rows": rows, "source_row_start": row_origin})
        return
    for start in range(0, nrows, MAX_ROWS):
        end = min(start + MAX_ROWS, nrows)
        section_box = None
        if box is not None:
            x1, y1, x2, y2 = box
            section_box = bounds([(x1, y1 + (y2 - y1) * start / nrows), (x2, y1 + (y2 - y1) * end / nrows)])
        first, last = row_origin + start, row_origin + end - 1
        sections.append(
            dict(
                page,
                label=f"{page['label']} · 表格续段 {len(sections) + 1} · 第 {first} 至 {last} 行",
                tables=[{"bbox": section_box, "rows": rows[start:end], "source_row_start": first}],
                fragments=[],
                warnings=["truncated"] if truncated else [],
            )
        )


def parse_archive(content, media_type, expected_pages=None, *, recognize=ocr_fragments):
    deadline = monotonic() + 480
    if media_type == PDF:
        pages = pdf_pages(content, deadline, recognize=recognize)
    elif media_type in IMAGE_TYPES:
        with Image.open(BytesIO(content), formats=[IMAGE_TYPES[media_type]]) as source:
            if source.width * source.height > 32_000_000 or getattr(source, "n_frames", 1) != 1:
                raise ExtractionError("size_limit")
            with ImageOps.exif_transpose(source) as oriented:
                oriented.thumbnail((MAX_RENDER_EDGE, MAX_RENDER_EDGE))
                pages = [visual_page(oriented, 1, recognize=recognize)]
    elif media_type in OFFICE_TYPES:
        pages = office_pages(content, OFFICE_TYPES[media_type])
    elif media_type == "text/plain":
        text = content.decode("utf-8-sig")
        pages = [
            {
                "number": 1,
                "label": "文本正文",
                "kind": "document",
                "engine": "text",
                "width": None,
                "height": None,
                "fragments": [fragment(line) for line in text.splitlines()[: MAX_FRAGMENTS + 1] if line.strip()],
                "tables": [],
                "warnings": ["no_text"] if not text.strip() else [],
            }
        ]
    else:
        raise ExtractionError("unsupported")

    result = []
    seen = {}
    character_count = 0
    item_count = 0
    for page in pages:
        fingerprint = page.pop("fingerprint", None)
        text = re.sub(r"\s+", "", "".join(item["text"] for item in page["fragments"]))
        keys = [fingerprint] if fingerprint else []
        if len(text) >= 80 and page["kind"] == "page":
            keys.append(sha256(text.casefold().encode()).hexdigest())
        duplicate = next((seen[key] for key in keys if key in seen), None)
        if duplicate:
            page["warnings"].append("duplicate_page")
            page["duplicate_of"] = duplicate
        for key in keys:
            seen.setdefault(key, page["number"])
        if len(page["fragments"]) > MAX_FRAGMENTS or len(page["tables"]) > MAX_TABLES or any(len(item["text"]) > MAX_FRAGMENT_CHARS for item in page["fragments"]):
            if "truncated" not in page["warnings"]:
                page["warnings"].append("truncated")
        page["fragments"] = page["fragments"][:MAX_FRAGMENTS]
        page["tables"] = page["tables"][:MAX_TABLES]
        for item in page["fragments"]:
            item["text"] = item["text"][:MAX_FRAGMENT_CHARS]
        character_count += sum(len(item["text"]) for item in page["fragments"])
        character_count += sum(len(cell) for table in page["tables"] for row in table["rows"] for cell in row)
        item_count += len(page["fragments"]) + sum(len(row) for table in page["tables"] for row in table["rows"])
        if character_count > MAX_TOTAL_CHARS or item_count > 200_000:
            raise ExtractionError("size_limit")
        result.append(page)
    warnings = []
    if expected_pages is not None and len(result) != expected_pages:
        warnings.append("missing_pages" if len(result) < expected_pages else "page_count_mismatch")
    return {"schema": 1, "page_count": len(result), "warnings": warnings, "pages": result}
