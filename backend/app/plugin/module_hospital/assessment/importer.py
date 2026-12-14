"""Normalize the supplied inspection DOCX and accreditation XLSX layouts."""

import re
from dataclasses import dataclass, field
from io import BytesIO
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .schema import ACCREDITATION

MAX_UPLOAD = 12 * 1024 * 1024
MAX_NODES = 8000
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HEADERS = ("顺序", "部分", "章节", "一级指标", "二级指标", "序号", "三级指标", "计量单位", "分子", "分母", "指标导向", "指标分类", "指标类型")


@dataclass
class ImportTree:
    nodes: list[dict] = field(default_factory=list)
    groups: dict = field(default_factory=dict)
    diagnostics: dict = field(default_factory=dict)

    def add(self, title, *, parent=None, code="", leaf=False, source=None):
        if len(self.nodes) >= MAX_NODES:
            raise ValueError("标准文件节点过多")
        key = str(len(self.nodes) + 1)
        self.nodes.append(
            {
                "key": key,
                "parent_key": parent,
                "code": str(code)[:80],
                "title": title,
                "actionable": leaf,
                "position": len(self.nodes) + 1,
                "source": source or {},
            }
        )
        return key

    def group(self, parent, label, level, *, code="", source=None):
        identifier = (parent, label, level)
        if identifier not in self.groups:
            self.groups[identifier] = self.add(label, parent=parent, code=code, source=source)
        return self.groups[identifier]


def workbook_tree(content):
    tree = ImportTree()
    workbook = load_workbook(BytesIO(content), data_only=True, keep_links=False)
    try:
        sheets = [sheet for sheet in workbook.worksheets if sheet.sheet_state == "visible"]
        tree.diagnostics = {"sheets": [], "hidden_sheets": len(workbook.worksheets) - len(sheets), "unlabelled_cells": []}
        for sheet in sheets:
            if tuple(sheet.cell(1, column).value for column in range(1, 14)) != HEADERS:
                continue
            if sheet.max_row > MAX_NODES or sheet.max_column > 256:
                raise ValueError("标准工作表超出导入范围")
            merges = {}
            for span in sheet.merged_cells.ranges:
                if span.min_col == span.max_col and 2 <= span.min_col <= 5:
                    value = sheet.cell(span.min_row, span.min_col).value
                    merges.update({(row, span.min_col): value for row in range(span.min_row + 1, span.max_row + 1)})
            count = 0
            parts = {}
            for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
                if not row[6]:
                    continue
                parent = None
                for column in range(2, 6):
                    value = row[column - 1] if row[column - 1] is not None else merges.get((row_number, column))
                    if value:
                        parent = tree.group(parent, str(value), column)
                source = {"sheet": sheet.title, "row": row_number, "fields": dict(zip(HEADERS, row[:13], strict=True))}
                tree.add(str(row[6]), parent=parent, code=row[5] if row[5] is not None else "", leaf=True, source=source)
                count += 1
                part = str(row[1] or merges.get((row_number, 2)) or "")
                parts[part] = parts.get(part, 0) + 1
                for column, value in enumerate(row[13:], 14):
                    if value is not None and sheet.cell(1, column).value is None:
                        coordinates = tree.diagnostics["unlabelled_cells"]
                        if len(coordinates) < 100:
                            coordinates.append(f"{sheet.title}!{sheet.cell(row_number, column).coordinate}")
            tree.diagnostics["sheets"].append({"name": sheet.title, "items": count, "parts": parts})
    finally:
        workbook.close()
    return tree


def word_text(node):
    return "\n".join("".join(value.text or "" for value in paragraph.iter(WORD + "t")) for paragraph in ([node] if node.tag == WORD + "p" else node.findall(WORD + "p"))).strip()


def inspection_tree(archive):
    tree = ImportTree()
    body = ElementTree.fromstring(archive.read("word/document.xml")).find(WORD + "body")
    if body is None:
        raise ValueError("巡查文件缺少正文")
    heading = ""
    tables = []
    notes = []
    for element in body:
        if element.tag == WORD + "p":
            heading = word_text(element) or heading
            if heading and "巡查内部工作表" not in heading and heading not in notes:
                notes.append(heading)
            continue
        if element.tag != WORD + "tbl":
            continue
        rows = element.findall(WORD + "tr")
        if not rows or [word_text(cell) for cell in rows[0].findall(WORD + "tc")][:3] != ["巡查内容", "巡查要点", "巡查路径"]:
            if not tables and rows:
                notes.extend(" | ".join(word_text(cell) for cell in row.findall(WORD + "tc")) for row in rows)
            continue
        table = len(tables) + 1
        root = tree.add(heading or f"巡查工作表 {table}", source={"table": table})
        groups = {}
        last_item = None
        count = 0
        for position, row in enumerate(rows[1:], 2):
            cells = row.findall(WORD + "tc")
            if len(cells) < 3:
                continue
            content, point, path = (word_text(cell) for cell in cells[:3])
            group_code = re.match(r"[★☆\s]*(\d+)[.．]", content)
            if group_code:
                code = group_code[1]
                groups[code] = tree.group(root, content, "content", code=code, source={"table": table, "row": position})
            merge = cells[1].find(f"{WORD}tcPr/{WORD}vMerge")
            if not point and merge is not None and merge.get(WORD + "val") in (None, "continue") and last_item:
                last_item["source"]["rows"].append(position)
                if path:
                    last_item["source"]["path"] += "\n" + path
                continue
            last_item = None
            if not point:
                continue
            point_code = re.match(r"[★☆\s]*(\d+)\.(\d+)", point)
            code = point_code[0].strip("★☆ ") if point_code else ""
            parent = groups.get(point_code[1], root) if point_code else root
            tree.add(
                point,
                parent=parent,
                code=code,
                leaf=True,
                source={
                    "table": table,
                    "sheet": heading,
                    "rows": [position],
                    "path": path,
                    "starred": "★" in point or "☆" in point,
                    "path_codes": list(dict.fromkeys(re.findall(r"(?<![\d.])(\d+\.\d+\.\d+)(?![\d.])", path))),
                },
            )
            last_item = tree.nodes[-1]
            count += 1
        tables.append({"name": heading, "items": count})
    tree.diagnostics = {"tables": tables, "rating_notes": notes}
    return tree


def parse_standard(content, business_type):
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 4096 or sum(entry.file_size for entry in entries) > 96 * 1024 * 1024:
                raise ValueError("标准文件解压大小超限")
            if business_type == ACCREDITATION:
                archive.getinfo("xl/workbook.xml")
                tree = workbook_tree(content)
            else:
                tree = inspection_tree(archive)
    except (BadZipFile, InvalidFileException, KeyError, OSError, ElementTree.ParseError) as exc:
        raise ValueError("文件与业务类型不匹配或已损坏") from exc
    if not any(node["actionable"] for node in tree.nodes):
        raise ValueError("未找到符合模板的检查要点或指标")
    return tree
