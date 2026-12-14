"""CSV contract and validation shared by preview and commit."""

import csv
from calendar import monthrange
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext
from io import StringIO

from .batch_schema import Entry
from .ratio import FACTORS

HEADER = ("batch_id", "version_id", "row_id", "revision", "numerator", "denominator", "source")
ROUNDING = {"down": ROUND_DOWN, "half_even": ROUND_HALF_EVEN, "half_up": ROUND_HALF_UP}
MAX_BYTES = 256 * 1024


def period_end(period, start, cutoff):
    if period == "day":
        end = start
    elif start.day != 1 or (period == "quarter" and start.month not in (1, 4, 7, 10)) or (period == "year" and start.month != 1):
        raise ValueError("起始日期须为所选统计周期的第一天")
    else:
        month = start.month + {"month": 0, "quarter": 2, "year": 11}[period]
        end = date(start.year, month, monthrange(start.year, month)[1])
    if cutoff < end:
        raise ValueError("数据截止日期不能早于统计周期末日")
    return end


def entry_error(formula, entry):
    if formula["kind"] == "count" and entry.denominator is not None:
        return "计数口径须留空分母"
    if formula["kind"] == "ratio":
        if entry.denominator is None:
            return "比率口径须填写分母"
        if entry.denominator == 0 and formula["zero_denominator"] == "error":
            return "当前口径不允许零分母"
    return None


def totals(formula, rows):
    numerator = sum(row.numerator for row in rows)
    denominator = sum(row.denominator for row in rows) if formula["kind"] == "ratio" else None
    return result_value(formula, numerator, denominator)


def result_value(formula, numerator, denominator):
    value = numerator
    if denominator is not None:
        if denominator == 0:
            value = 0 if formula["zero_denominator"] == "zero" else None
        else:
            with localcontext() as context:
                context.prec = 40
                factor = FACTORS[formula["ratio_scale"]]
                value = (Decimal(numerator) * factor / denominator).quantize(Decimal(1).scaleb(-formula["precision"]), rounding=ROUNDING[formula["rounding"]])
    return {"numerator": numerator, "denominator": denominator, "value": str(value) if value is not None else None, "unit": formula["unit"]}


def template(batch, rows):
    result = StringIO(newline="")
    writer = csv.writer(result)
    writer.writerow(HEADER)
    writer.writerows((batch.id, batch.version_id, row.id, row.revision, "", "", "") for row in rows)
    return result.getvalue().encode("utf-8-sig")


def parse_csv(raw, batch, rows, formula):
    accepted, errors, used = [], [], set()
    try:
        reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(next(reader, ())) != HEADER:
            return [], [{"line": 1, "message": "表头不匹配，请重新下载本批次模板"}]
        for line, fields in enumerate(reader, 2):
            if line > 101:
                errors.append({"line": line, "message": "单次最多导入 100 行"})
                break
            if len(fields) != len(HEADER):
                errors.append({"line": line, "message": "列数错误"})
                continue
            batch_id, version_id, row_id, revision, numerator, denominator, source = map(str.strip, fields)
            if not numerator and not denominator and not source:
                continue
            row = rows.get(row_id)
            if batch_id != str(batch.id) or version_id != str(batch.version_id) or row is None:
                issue = "批次、版本或分工行不匹配"
            elif row_id in used:
                issue = "分工行重复"
            elif revision != str(row.revision):
                issue = "分工行已有新修订，请重新下载模板"
            else:
                try:
                    if (
                        not (numerator.isascii() and numerator.isdecimal() and len(numerator) <= 12)
                        or denominator
                        and not (denominator.isascii() and denominator.isdecimal() and len(denominator) <= 12)
                    ):
                        raise ValueError
                    entry = Entry(numerator=int(numerator), denominator=int(denominator) if denominator else None, source=source)
                    issue = entry_error(formula, entry)
                    if issue is None:
                        accepted.append((row, entry))
                except ValueError:
                    issue = "分子、分母须为不超过 12 位的非负整数，且须注明来源"
                used.add(row_id)
            if issue:
                errors.append({"line": line, "message": issue})
    except (UnicodeError, csv.Error):
        return [], [{"line": 0, "message": "文件须为有效的 UTF-8 CSV"}]
    if not accepted and not errors:
        errors.append({"line": 0, "message": "文件中没有需要导入的填报数据"})
    return accepted, errors
