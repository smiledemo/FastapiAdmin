"""Project immutable rows into authorised aggregate and masked drill-down views."""

from collections import defaultdict
from typing import Literal

from ..archive.service import digest
from .batch_input import result_value
from .run_compute import MAX_ROWS, valid_integer
from .run_rules import evaluation_rule

Dimension = Literal["overall", "campus", "department", "campus_department"]
MIN_SAMPLE = 5


def snapshot_rows(snapshot):
    payload = snapshot.payload
    rows = payload.get("rows")
    if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ROWS or digest(payload) != snapshot.content_digest:
        return []
    return rows


def visible_row(row, resource, grants):
    organisation = row["organisation"]
    allowed = False
    for grant in grants:
        matches = (
            (grant.scope == "hospital" and grant.scope_id is None)
            or (grant.scope == "resource" and grant.scope_id == resource.id)
            or (grant.scope in {"campus", "department"} and grant.scope_id is not None and grant.scope_id == organisation.get(grant.scope + "_id"))
        )
        if matches:
            if grant.effect == "deny":
                return False
            allowed = allowed or grant.max_classification >= resource.classification
    return allowed


def protected(row, ratio):
    numerator, denominator = row["numerator"], row["denominator"]
    if not valid_integer(numerator):
        return True
    if not ratio:
        return numerator < MIN_SAMPLE
    if not valid_integer(denominator):
        return True
    return denominator < MIN_SAMPLE or 0 < numerator < MIN_SAMPLE or 0 < denominator - numerator < MIN_SAMPLE


def aggregate(formula, rows):
    ratio = formula["kind"] == "ratio"
    if not rows or any(protected(row, ratio) for row in rows):
        return {"numerator": None, "denominator": None, "value": None, "unit": formula["unit"], "suppressed": True}
    numerator = sum(row["numerator"] for row in rows)
    denominator = sum(row["denominator"] for row in rows) if ratio else None
    return dict(result_value(formula, numerator, denominator), suppressed=False)


def run_result(run, snapshot, resource, summary_grants, run_grants):
    stored = run.result
    if stored is None:
        return None
    rows = snapshot_rows(snapshot)
    if not rows or any(not visible_row(row, resource, summary_grants) or not visible_row(row, resource, run_grants) for row in rows):
        return {"numerator": None, "denominator": None, "value": None, "unit": stored["unit"], "suppressed": True}
    if any(protected(row, evaluation_rule(run, snapshot)["formula"]["kind"] == "ratio") for row in rows):
        return {"numerator": None, "denominator": None, "value": None, "unit": stored["unit"], "suppressed": True}
    return stored


def enabled_dimensions(formula):
    configured = set(formula["dimensions"])
    result = ["overall"]
    result.extend(field for field in ("campus", "department") if field in configured)
    if configured == {"campus", "department"}:
        result.append("campus_department")
    return result


def group_rows(rows, dimension):
    has_campus = dimension in {"campus", "campus_department"}
    has_department = dimension in {"department", "campus_department"}
    groups = defaultdict(list)
    names = {}
    for index, row in rows:
        org = row["organisation"]
        campus = org["campus_id"] if has_campus else None
        dept = org["department_id"] if has_department else None
        key = f"{campus or 0}:{dept or 0}"
        groups[key].append((index, row))
        names.setdefault(key, {"campus": org["campus"] if has_campus else None, "department": org["department"] if has_department else None})
    return groups, names
