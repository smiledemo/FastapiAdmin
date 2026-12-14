"""Render private, rasterized copies with a visible recipient watermark."""

from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from itertools import accumulate
from pathlib import Path
from struct import unpack
from unicodedata import category

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, ByteStringObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject, StreamObject

from app.config.setting import settings

from .extraction_schema import IMAGE_TYPES, MAX_PAGES, OFFICE_TYPES, PDF
from .files import MAX_RENDITION_BYTES

PDF_EDGE = 1400
OFFICE_WIDTH, OFFICE_HEIGHT = 1400, 1850


class WatermarkError(ValueError):
    pass


@dataclass(frozen=True)
class Watermark:
    recipient: str
    department: str
    issued_at: str
    trace: str
    operation: str

    def lines(self):
        recipient = "".join(char for char in self.recipient[:150] if category(char)[0] != "C")
        department = "".join(char for char in self.department[:64] if category(char)[0] != "C")
        return (
            f"{self.operation}  {recipient}  ·  {department}",
            f"{self.issued_at}  ·  {self.trace}",
        )


def font_path():
    configured = settings.HOSPITAL_ARCHIVE_WATERMARK_FONT
    paths = (
        (configured,)
        if configured
        else (
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
        )
    )
    for path in paths:
        if Path(path).is_file():
            return path
    raise WatermarkError("水印字体未配置")


def flatten(image):
    with image.convert("RGBA") as rgba:
        result = Image.new("RGB", rgba.size, "white")
        result.paste(rgba, mask=rgba.getchannel("A"))
        return result


def stamp(image, mark, font_file):
    width, height = image.size
    if min(width, height) < 56:
        raise WatermarkError("页面过窄，无法可靠添加水印")
    lines = mark.lines()
    size = max(12, min(28, width // 42))
    font = ImageFont.truetype(font_file, size)
    while max(font.getlength(line) for line in lines) > width - 22 and size > 11:
        size -= 1
        font = ImageFont.truetype(font_file, size)
    if max(font.getlength(line) for line in lines) > width - 22:
        raise WatermarkError("页面宽度不足以展示水印标识")
    line_height = size + 5
    block_width = round(max(font.getlength(line) for line in lines)) + 14
    block_height = line_height * 2 + 8
    with Image.new("RGBA", (block_width, block_height), (255, 255, 255, 0)) as tile:
        draw = ImageDraw.Draw(tile)
        for index, line in enumerate(lines):
            draw.text((7, 3 + line_height * index), line, font=font, fill=(28, 57, 101, 125), stroke_width=1, stroke_fill=(255, 255, 255, 110))
        with tile.rotate(19, expand=True, resample=Image.Resampling.BICUBIC) as diagonal:
            for fraction in (0.23, 0.50, 0.77):
                at = ((width - diagonal.width) // 2, round(height * fraction) - diagonal.height // 2)
                image.paste(diagonal, at, diagonal)

    result = ImageOps.expand(image, border=(0, 0, 0, block_height + 10), fill="#f5f7fb")
    draw = ImageDraw.Draw(result)
    draw.line((0, height, width, height), fill="#617690")
    for index, line in enumerate(lines):
        draw.text((10, height + 4 + line_height * index), line, font=font, fill="#142a4c")
    return result


def pdf_pages(content):
    import pypdfium2 as pdfium
    from pypdfium2 import raw

    from app.plugin.module_knowledge.parser.rapid_ocr import PDFIUM_LOCK

    with PDFIUM_LOCK, pdfium.PdfDocument(content) as document:
        form_type = document.get_formtype()
        if form_type in (raw.FORMTYPE_XFA_FULL, raw.FORMTYPE_XFA_FOREGROUND):
            raise WatermarkError("暂不支持 XFA 表单生成带水印副本")
        if form_type == raw.FORMTYPE_ACRO_FORM:
            document.init_forms(raw.FPDF_FORMFILLINFO(version=2, xfa_disabled=True))
        if not 1 <= len(document) <= MAX_PAGES:
            raise WatermarkError("PDF 页数超过处理范围")
        for index in range(len(document)):
            with closing(document[index]) as page:
                width, height = page.get_size()
                if min(width, height) <= 0:
                    raise WatermarkError("PDF 页面尺寸无效")
                with closing(page.render(scale=PDF_EDGE / max(width, height), draw_annots=True)) as bitmap:
                    with bitmap.to_pil() as image:
                        yield flatten(image), (width, height)


def png_image_data(image):
    with BytesIO() as buffer:
        image.save(buffer, "PNG", bits=8, compress_level=5)
        buffer.seek(8)
        blocks = []
        while header := buffer.read(8):
            length, kind = unpack(">I4s", header)
            data = buffer.read(length)
            buffer.seek(4, 1)
            if kind == b"IDAT":
                blocks.append(data)
        return b"".join(blocks)


def append_raster_page(writer, image, width, height, quality, *, use_palette=False):
    # Pick the smaller encoding. Flate preserves fine text and grids on sparse Office pages.
    with BytesIO() as buffer:
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        jpeg = buffer.getvalue()
    colors = 3
    color_space = NameObject("/DeviceRGB")
    if use_palette:
        with image.quantize(colors=64, dither=Image.Dither.NONE) as indexed:
            png = png_image_data(indexed)
            palette = indexed.getpalette()
            color_space = ArrayObject([NameObject("/Indexed"), NameObject("/DeviceRGB"), NumberObject(len(palette) // 3 - 1), ByteStringObject(bytes(palette))])
        colors = 1
    else:
        png = png_image_data(image)
    metadata = {
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
        NameObject("/Width"): NumberObject(image.width),
        NameObject("/Height"): NumberObject(image.height),
        NameObject("/BitsPerComponent"): NumberObject(8),
    }
    if len(png) < len(jpeg):
        metadata[NameObject("/ColorSpace")] = color_space
        metadata[NameObject("/Filter")] = NameObject("/FlateDecode")
        metadata[NameObject("/DecodeParms")] = DictionaryObject(
            {
                NameObject("/Predictor"): NumberObject(15),
                NameObject("/Colors"): NumberObject(colors),
                NameObject("/BitsPerComponent"): NumberObject(8),
                NameObject("/Columns"): NumberObject(image.width),
            }
        )
        data = png
    else:
        metadata[NameObject("/Filter")] = NameObject("/DCTDecode")
        data = jpeg
    stream = StreamObject.initialize_from_dictionary(dict(metadata, __streamdata__=data))
    page = writer.add_blank_page(width=width, height=height)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/XObject"): DictionaryObject({NameObject("/ArchivePage"): writer._add_object(stream)}),
        }
    )
    painting = DecodedStreamObject()
    painting.set_data(f"q\n{width:.6f} 0 0 {height:.6f} 0 0 cm\n/ArchivePage Do\nQ\n".encode("ascii"))
    page.replace_contents(painting)
    return len(data)


def write_pdf(pages, mark, font_file, *, quality=77, use_palette=False):
    writer = PdfWriter()
    accumulated = 0
    for index, (image, dimensions) in enumerate(pages, 1):
        with image:
            if index > MAX_PAGES:
                raise WatermarkError("转换版页数超过处理范围")
            with stamp(image, mark, font_file) as copy:
                height = copy.height * dimensions[1] / image.height
                accumulated += append_raster_page(writer, copy, dimensions[0], height, quality, use_palette=use_palette)
            if accumulated > MAX_RENDITION_BYTES:
                raise WatermarkError("带水印副本超过允许大小")
    if not writer.pages:
        raise WatermarkError("没有可交付的页面")
    writer.add_metadata({"/ArchiveTrace": mark.trace})
    output = BytesIO()
    writer.write(output)
    if output.tell() > MAX_RENDITION_BYTES:
        raise WatermarkError("带水印副本超过允许大小")
    return output.getvalue()


def wrap_text(value, font, width):
    for paragraph in value.splitlines() or [""]:
        if not paragraph:
            yield ""
            continue
        remaining = paragraph
        while remaining:
            left, right = 1, len(remaining)
            while left < right:
                middle = (left + right + 1) // 2
                if font.getlength(remaining[:middle]) <= width:
                    left = middle
                else:
                    right = middle - 1
            yield remaining[:left]
            remaining = remaining[left:]


def table_rows(item, font, width):
    data = item.data
    if not data.num_rows or not data.num_cols:
        return
    if data.num_cols > 45 or data.num_rows * data.num_cols > 200_000:
        raise WatermarkError("办公表格尺寸超出转换范围")
    by_row = {}
    samples = [[] for _ in range(data.num_cols)]
    for cell in data.table_cells:
        by_row.setdefault(cell.start_row_offset_idx, []).append(cell)
        column = cell.start_col_offset_idx
        if 0 <= column < data.num_cols and cell.text and cell.col_span == 1:
            samples[column].append(max(map(len, cell.text.splitlines()), default=0))
    minimum = min(44, width // data.num_cols)
    weights = [max(4, sorted(lengths)[(len(lengths) - 1) * 9 // 10]) if lengths else 4 for lengths in samples]
    extra = width - minimum * data.num_cols
    total = sum(weights)
    offsets = [index * minimum + extra * weight // total for index, weight in enumerate(accumulate(weights, initial=0))]
    for index in range(data.num_rows):
        cells = []
        for cell in by_row.get(index, []):
            column = cell.start_col_offset_idx
            span = min(max(1, cell.col_span), data.num_cols - column)
            if 0 <= column < data.num_cols:
                lines = list(wrap_text(cell.text, font, offsets[column + span] - offsets[column] - 10))
                cells.append((column, span, lines))
        yield offsets, cells


def office_pages(content, suffix, font_file):
    from docling_core.types.doc import PictureItem, TableItem, TextItem

    from .extraction_parser import parse_office_bytes

    document = parse_office_bytes(content, suffix)
    body = ImageFont.truetype(font_file, 22)
    small = ImageFont.truetype(font_file, 16)
    title = ImageFont.truetype(font_file, 28)
    line_height, margin = 30, 48
    width = OFFICE_WIDTH - margin * 2
    dim = (OFFICE_WIDTH * 0.54, OFFICE_HEIGHT * 0.54)
    bottom = OFFICE_HEIGHT - 104
    page, draw, cursor = new_office_page(title, margin)
    last_label = None
    try:
        for item, _ in document.iterate_items():
            if not isinstance(item, (TextItem, TableItem, PictureItem)):
                continue
            provenance = item.prov[0] if item.prov else None
            if suffix in {".xlsx", ".pptx"} and provenance and provenance.page_no != last_label:
                last_label = provenance.page_no
                if cursor + line_height > bottom:
                    yield page, dim
                    page, draw, cursor = new_office_page(title, margin)
                label = "工作表" if suffix == ".xlsx" else "幻灯片"
                if suffix == ".xlsx" and item.parent is not None:
                    sheet = getattr(item.parent.resolve(document), "name", "")
                    if sheet:
                        label += f" · {sheet[:64]}"
                draw.text((margin, cursor), f"{label} {last_label}", font=title, fill="#20344b")
                cursor += line_height + 12
            if isinstance(item, TextItem):
                for line in wrap_text(item.text, body, width):
                    if cursor + line_height > bottom:
                        yield page, dim
                        page, draw, cursor = new_office_page(title, margin)
                    draw.text((margin, cursor), line, font=body, fill="#152233")
                    cursor += line_height
                cursor += 8
            elif isinstance(item, TableItem):
                for offsets, cells in table_rows(item, small, width):
                    rows = max((len(lines) for _, _, lines in cells), default=1)
                    start = 0
                    while start < rows:
                        available = (bottom - cursor - 10) // 23
                        if available < 1:
                            yield page, dim
                            page, draw, cursor = new_office_page(title, margin)
                            available = (bottom - cursor - 10) // 23
                        end = min(rows, start + available)
                        row_height = (end - start) * 23 + 10
                        covered = set()
                        for col, span, lines in cells:
                            covered.update(range(col, col + span))
                            x = margin + offsets[col]
                            draw.rectangle((x, cursor, margin + offsets[col + span], cursor + row_height), outline="#9aabc0")
                            for offset, line in enumerate(lines[start:end]):
                                draw.text((x + 5, cursor + 4 + offset * 23), line, font=small, fill="#152233")
                        for col in set(range(len(offsets) - 1)) - covered:
                            x = margin + offsets[col]
                            draw.rectangle((x, cursor, margin + offsets[col + 1], cursor + row_height), outline="#9aabc0")
                        cursor += row_height
                        start = end
                cursor += 14
            elif item.image is not None and str(item.image.uri).startswith("data:") and (picture := item.image.pil_image):
                with flatten(picture) as converted:
                    converted.thumbnail((width, (bottom - margin) // 2))
                    if cursor + converted.height > bottom:
                        yield page, dim
                        page, draw, cursor = new_office_page(title, margin)
                    page.paste(converted, (margin, cursor))
                    cursor += converted.height + 12
        if cursor > margin + 50:
            yield page, dim
    finally:
        page.close()


def new_office_page(font, margin, label="办公档案转换版"):
    page = Image.new("RGB", (OFFICE_WIDTH, OFFICE_HEIGHT), "white")
    draw = ImageDraw.Draw(page)
    draw.text((margin, margin), label, font=font, fill="#152233")
    return page, draw, margin + 52


def text_pages(content, font_file):
    text = content.decode("utf-8-sig")
    font = ImageFont.truetype(font_file, 22)
    dimensions = (OFFICE_WIDTH * 0.54, OFFICE_HEIGHT * 0.54)
    page, draw, cursor = new_office_page(font, 48, "文本档案转换版")
    try:
        for line in wrap_text(text, font, OFFICE_WIDTH - 96):
            if cursor + 30 > OFFICE_HEIGHT - 48:
                yield page, dimensions
                page, draw, cursor = new_office_page(font, 48, "文本档案转换版")
            draw.text((48, cursor), line, font=font, fill="#152233")
            cursor += 30
        yield page, dimensions
    finally:
        page.close()


def render_watermarked(content, media_type, mark):
    font_file = font_path()
    if media_type == PDF:
        with closing(pdf_pages(content)) as pages:
            return write_pdf(pages, mark, font_file), PDF
    if media_type in OFFICE_TYPES:
        with closing(office_pages(content, OFFICE_TYPES[media_type], font_file)) as pages:
            return write_pdf(pages, mark, font_file, quality=64, use_palette=True), PDF
    if media_type == "text/plain":
        with closing(text_pages(content, font_file)) as pages:
            return write_pdf(pages, mark, font_file), PDF
    if media_type in IMAGE_TYPES:
        with Image.open(BytesIO(content), formats=[IMAGE_TYPES[media_type]]) as source:
            if source.width * source.height > 32_000_000 or getattr(source, "n_frames", 1) != 1:
                raise WatermarkError("图片尺寸或帧数超过处理范围")
            with ImageOps.exif_transpose(source) as oriented, flatten(oriented) as image:
                ratio = min(1, 2400 / max(image.size))
                if image.width * ratio < 950:
                    ratio = min(2400 / max(image.size), 950 / image.width)
                size = (max(1, round(image.width * ratio)), max(1, round(image.height * ratio)))
                with image.resize(size, Image.Resampling.LANCZOS) as copy:
                    output = BytesIO()
                    with stamp(copy, mark, font_file) as stamped:
                        stamped.save(output, "PNG", optimize=True)
                    if output.tell() > MAX_RENDITION_BYTES:
                        raise WatermarkError("带水印图片超过允许大小")
                    return output.getvalue(), "image/png"
    raise WatermarkError("该格式暂不支持生成带水印副本")
