"""Classify rule changes that can be evaluated on existing aggregate inputs."""

from .schema import Formula

# These fields determine which business data contributed to the recorded totals.
INPUT_FIELDS = (
    "kind",
    "numerator",
    "denominator",
    "inclusion",
    "exclusion",
    "dedupe_keys",
    "nulls",
    "anomalies",
    "business_date",
    "timezone",
    "periods",
    "dimensions",
    "cutoff_rule",
    "late_rule",
    "source_note",
    "mapping_note",
)


def evaluation_rule(run, snapshot):
    return run.evaluation or snapshot.payload["rule"]


def changes(left, right):
    return [field for field in Formula.model_fields if left.get(field) != right.get(field)]


def input_changes(left, right):
    altered = []
    for field in INPUT_FIELDS:
        a, b = left[field], right[field]
        if field in {"periods", "dimensions"}:
            a, b = sorted(a), sorted(b)
        if a != b:
            altered.append(field)
    if left["kind"] == right["kind"] == "count" and left["unit"] != right["unit"]:
        altered.append("unit")
    return altered
