"""Read the supplied 2026 Word dictionary and inventory the accompanying value sets."""

import argparse
import hashlib
import json
import re
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from openpyxl import load_workbook

LINK_COLUMNS = ("表名", "主键", "外键", "主表名", "关联主表键")
FIELD_COLUMNS = ("标识符", "名称", "数据类型", "数据长度", "值域代码", "填报要求", "说明")
TABLE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def cells(row, *, merged_header=False):
    values = tuple(cell.text.strip() for cell in row.cells)
    if merged_header and len(values) == len(FIELD_COLUMNS) + 1 and values[0] == values[1]:
        return values[1:]
    return values


def dictionary(path):
    tables, pending = [], None
    for index, table in enumerate(Document(path).tables, 1):
        rows = iter(table.rows)
        header = cells(next(rows))
        if header == LINK_COLUMNS:
            if pending:
                raise ValueError(f"第 {index} 个 Word 表前缺失字段定义")
            links = [dict(zip(LINK_COLUMNS, cells(row), strict=True)) for row in rows]
            names = {link["表名"] for link in links}
            if len(names) != 1 or not TABLE_NAME.fullmatch(next(iter(names))):
                raise ValueError(f"第 {index} 个 Word 表的表名无法定位")
            pending = {"table": names.pop(), "keys": links, "key_table": index}
            continue
        merged = header == ("标识符", *FIELD_COLUMNS)
        if pending is None or cells(table.rows[0], merged_header=merged) != FIELD_COLUMNS:
            raise ValueError(f"第 {index} 个 Word 表表头无法识别")
        fields = []
        for number, row in enumerate(rows, 2):
            values = cells(row, merged_header=merged)
            fields.append({"row": number, **dict(zip(FIELD_COLUMNS, values, strict=True))})
        tables.append(dict(pending, field_table=index, fields=fields))
        pending = None
    if pending or not tables or len({item["table"] for item in tables}) != len(tables):
        raise ValueError("标准表定义缺失或表名重复")
    return tables


def value_sets(root):
    entries = []
    for path in sorted(root.rglob("*")):
        extension = path.suffix.lower()
        if not path.is_file() or path.name.startswith(("~$", ".")) or extension not in (".xlsx", ".xls", ".pdf"):
            continue
        entries.append({"file": path.relative_to(root).as_posix(), "sha256": checksum(path), "format": extension[1:]})
    return entries


def build_catalog(document, values):
    tables = dictionary(document)
    fields = [field for table in tables for field in table["fields"]]
    return {
        "document": {"file": document.name, "sha256": checksum(document)},
        "value_set_directory": values.name,
        "counts": {
            "tables": len(tables), "fields": len(fields),
            "mandatory": sum(field["填报要求"] == "是" for field in fields),
            "conditionally_mandatory": sum(field["填报要求"] == "条件必填" for field in fields),
            "missing_declared_type": sum(not field["数据类型"] for field in fields),
        },
        "tables": tables, "value_sets": value_sets(values),
    }


def draft_table(catalog, name, profile):
    from app.plugin.module_hospital.integration.standard_datasets import StandardTable

    table = next((item for item in catalog["tables"] if item["table"] == name), None)
    if table is None:
        raise ValueError(f"省标来源中未找到 {name}")
    primary = {link["主键"] for link in table["keys"]}
    if len(primary) != 1:
        raise ValueError("主键定义有分歧，须先核对原文")
    fields, issues = [], []
    for raw in table["fields"]:
        key = raw["标识符"]
        custom = dict(profile.get("fields", {}).get(key, {}))
        value_domain_role = custom.pop("value_domain_role", "code")
        if value_domain_role not in ("code", "label"):
            raise ValueError(f"{key} 的值域用途须为 code 或 label")
        source_type = raw["数据类型"]
        length = raw["数据长度"]
        properties = {}
        if source_type in ("VARCHAR2", "CHAR", "VARCHAR", "CLOB"):
            properties = {"data_type": "string", "length": int(length) if length.isdecimal() else None}
        elif source_type == "INTEGER":
            properties = {"data_type": "integer"}
        elif source_type == "NUMBER":
            properties = {"data_type": "decimal"}
            if re.fullmatch(r"\d+(,\d+)?", length):
                precision, _, scale = length.partition(",")
                properties.update(precision=int(precision), scale=int(scale or "0"))
        elif source_type == "TIMESTAMP(6)":
            properties = {"data_type": "datetime"}
        properties.update(custom)
        if "data_type" not in properties:
            issues.append(f"{key} 须确认源文档类型及日期或时间语义")
        if raw["值域代码"] and value_domain_role == "code" and not properties.get("code_set_version_id"):
            issues.append(f"{key} 须指定已复核的值域版本 {raw['值域代码']}")
        if value_domain_role == "label" and properties.get("code_set_version_id"):
            issues.append(f"{key} 为名称字段，不得按编码检查")
        if raw["填报要求"] == "条件必填" and not properties.get("required_when"):
            issues.append(f"{key} 须录入可执行的必填条件")
        fields.append({
            **properties, "key": key, "name": key, "title": raw["名称"], "meaning": raw["名称"],
            "required": raw["填报要求"] == "是",
        })
    if issues:
        raise ValueError("待确认字段\n" + "\n".join(issues))
    return StandardTable.model_validate({
        "key": name, "name": name, "title": profile["title"], "grain": profile["grain"],
        "primary_key": [key.strip() for key in next(iter(primary)).split(",")], "fields": fields,
    }).model_dump(mode="json")


def code_value(cell):
    if isinstance(cell.value, str):
        return cell.value.strip()
    if type(cell.value) is int:
        if re.fullmatch("0+", cell.number_format):
            return str(cell.value).zfill(len(cell.number_format))
        if cell.number_format == "General":
            return str(cell.value)
    raise ValueError("代码类型或格式需人工核对")


@dataclass
class LegacyCell:
    value: object
    number_format: str


def legacy_rows(book, sheet, header_row):
    import xlrd

    for index in range(header_row - 1, sheet.nrows):
        cells = []
        for cell in sheet.row(index):
            value = cell.value
            style = "General"
            if cell.ctype == xlrd.XL_CELL_NUMBER:
                if value.is_integer():
                    value = int(value)
                style = book.format_map[book.xf_list[cell.xf_index].format_key].format_str
            elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                value = None
            elif cell.ctype != xlrd.XL_CELL_TEXT:
                value = None
            cells.append(LegacyCell(value, style))
        yield cells


@contextmanager
def spreadsheet_rows(workbook, sheet_name, header_row):
    if workbook.suffix.lower() == ".xls":
        try:
            import xlrd
        except ImportError:
            raise ValueError("读取旧版 .xls 须在工具环境中安装 xlrd 2.0.2") from None
        book = xlrd.open_workbook(workbook, formatting_info=True, on_demand=True)
        try:
            yield legacy_rows(book, book.sheet_by_name(sheet_name), header_row)
        finally:
            book.release_resources()
    else:
        book = load_workbook(workbook, read_only=True, data_only=True)
        try:
            yield book[sheet_name].iter_rows(min_row=header_row)
        finally:
            book.close()


def extract_codes(workbook, sheet_name, header_row, code_header, title_header):
    if header_row < 1:
        raise ValueError("表头行号须从 1 开始")
    with spreadsheet_rows(workbook, sheet_name, header_row) as rows:
        header = [str(cell.value).strip() for cell in next(rows)]
        if header.count(code_header) != 1 or header.count(title_header) != 1 or code_header == title_header:
            raise ValueError("代码列和名称列须在指定表头中各出现一次")
        code_index, title_index = header.index(code_header), header.index(title_header)
        entries, findings, seen = [], [], {}
        for row_index, row in enumerate(rows, header_row + 1):
            code = row[code_index] if code_index < len(row) else LegacyCell(None, "General")
            title = row[title_index].value if title_index < len(row) else None
            if code.value in (None, "") and title in (None, ""):
                continue
            try:
                value = code_value(code)
            except ValueError as error:
                findings.append({"row": row_index, "reason": str(error)})
                continue
            if not value or not isinstance(title, str) or not title.strip():
                findings.append({"row": row_index, "reason": "缺少代码或名称"})
                continue
            if value in seen:
                findings.append({"row": row_index, "first_row": seen[value], "code": value, "reason": "代码重复"})
            else:
                seen[value] = row_index
            entries.append({"code": value, "title": title.strip(), "row": row_index})
        if not entries and not findings:
            raise ValueError("指定工作表没有值域条目")
        return {
            "file": workbook.name, "sha256": checksum(workbook), "sheet": sheet_name,
            "code_column": code_header, "title_column": title_header, "entries": entries, "findings": findings,
            "review_required": bool(findings),
        }


def draft_codes(extracted, source_id, revision, version, change_note):
    from app.plugin.module_hospital.integration.standard_codesets import CodeSetVersionInput

    if extracted.get("review_required") is not False or extracted.get("findings") != []:
        raise ValueError("来源存在待复核条目，须解决后再生成版本登记请求")
    return CodeSetVersionInput.model_validate({
        "source_id": source_id, "source_revision": revision, "version": version, "change_note": change_note,
        "entries": [{"code": item["code"], "title": item["title"]} for item in extracted["entries"]],
    }).model_dump(mode="json")


def sheet_names(path):
    if path.suffix.lower() == ".xls":
        import xlrd
        book = xlrd.open_workbook(path, on_demand=True)
        try:
            return book.sheet_names()
        finally:
            book.release_resources()
    book = load_workbook(path, read_only=True)
    try:
        return book.sheetnames
    finally:
        book.close()


def prepare_values(catalog, directory):
    """Offer reviewed-column candidates only. Keep the other files in the review queue."""
    candidates, pending = [], []
    for item in catalog["value_sets"]:
        path = directory / item["file"]
        if not path.resolve().is_relative_to(directory.resolve()) or checksum(path) != item["sha256"]:
            raise ValueError(f"来源目录和原件不一致：{item['file']}")
        if item["format"] == "pdf":
            pending.append(dict(item, reason="PDF 需逐项核对"))
            continue
        if not item["file"].startswith("普通值域/"):
            pending.append(dict(item, reason="大型或分卷字典须确认适用版本与编码列"))
            continue
        populated = []
        for sheet in sheet_names(path):
            with spreadsheet_rows(path, sheet, 1) as rows:
                first = next((row for row in rows if any(c.value not in (None, "") for c in row)), None)
                if first:
                    populated.append((sheet, [str(c.value or "").strip() for c in first]))
        if len(populated) != 1:
            pending.append(dict(item, reason="须核实工作表", sheets=[sheet for sheet, _ in populated]))
            continue
        sheet, header = populated[0]
        if len(header) < 2 or header[0] not in {"值域代码", "值域编码", "值", "代码"} or header[1] not in {"值域含义", "值域名称", "名称", "值含义", "含义"}:
            pending.append(dict(item, reason="须指定代码与名称列", sheet=sheet))
            continue
        try:
            result = extract_codes(path, sheet, 1, header[0], header[1])
        except (StopIteration, ValueError):
            pending.append(dict(item, reason="工作表首行或编码格式待核验", sheet=sheet))
            continue
        entries = result["entries"]
        if result["findings"] or len(entries) > 50_000 or any(
            not re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,80}", row["code"]) or len(row["title"]) > 120 for row in entries
        ):
            pending.append(dict(item, sheet=sheet, reason="编码重复、缺项或超出登记限制", findings=result["findings"]))
            continue
        candidates.append({**result, **item})
    return {"document_sha256": catalog["document"]["sha256"], "candidates": candidates, "pending": pending}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    catalog = commands.add_parser("catalog")
    catalog.add_argument("document", type=Path)
    catalog.add_argument("value_sets", type=Path)
    catalog.add_argument("output", type=Path)
    batch = commands.add_parser("prepare-values")
    batch.add_argument("catalog", type=Path)
    batch.add_argument("directory", type=Path)
    batch.add_argument("output", type=Path)
    values = commands.add_parser("values")
    values.add_argument("workbook", type=Path)
    values.add_argument("output", type=Path)
    values.add_argument("--sheet", required=True)
    values.add_argument("--header-row", type=int, default=1)
    values.add_argument("--code-column", required=True)
    values.add_argument("--title-column", required=True)
    draft = commands.add_parser("draft-table")
    draft.add_argument("catalog", type=Path)
    draft.add_argument("profile", type=Path)
    draft.add_argument("output", type=Path)
    draft.add_argument("--table", required=True)
    codes = commands.add_parser("draft-codes")
    codes.add_argument("extracted", type=Path)
    codes.add_argument("output", type=Path)
    codes.add_argument("--source-id", type=int, required=True)
    codes.add_argument("--source-revision", type=int, required=True)
    codes.add_argument("--version", required=True)
    codes.add_argument("--change-note", required=True)
    args = parser.parse_args()
    if args.command == "catalog":
        result = build_catalog(args.document, args.value_sets)
        counts = Counter(entry["format"] for entry in result["value_sets"])
        print(result["counts"], dict(counts))
    elif args.command == "prepare-values":
        result = prepare_values(json.loads(args.catalog.read_text()), args.directory)
        print(len(result["candidates"]), len(result["pending"]))
    elif args.command == "values":
        result = extract_codes(args.workbook, args.sheet, args.header_row, args.code_column, args.title_column)
        print(f"{len(result['entries'])} 条值域，{len(result['findings'])} 行待复核")
    elif args.command == "draft-table":
        result = draft_table(json.loads(args.catalog.read_text()), args.table, json.loads(args.profile.read_text()))
    else:
        result = draft_codes(json.loads(args.extracted.read_text()), args.source_id, args.source_revision, args.version, args.change_note)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
