"""Evaluate the fixed aggregate rule against an isolated, bounded snapshot."""

import platform
import sqlite3
from contextlib import closing
from datetime import date
from time import monotonic

import sqlglot
from sqlglot import exp

from ..archive.service import digest
from .batch_input import result_value
from .batch_schema import MAX_COUNT
from .run_rules import input_changes
from .schema import Formula

ENGINE = "hospital-metric-sum-v1"
MAX_ROWS = 100
QUERY_SECONDS = 2.0

# Build the only permitted query from a fixed AST. The calculation connection is
# private, in-memory, and switched to read-only after loading the bounded rows.
QUERY = (
    exp.select(
        exp.func("COUNT", exp.Star()),
        exp.func("SUM", exp.column("numerator")),
        exp.func("SUM", exp.column("denominator")),
    )
    .from_("snapshot_rows")
    .where(exp.LTE(this=exp.column("business_end"), expression=exp.Placeholder()))
    .sql(dialect="sqlite")
)


class RunRejected(ValueError):
    pass


def environment():
    return {
        "engine": ENGINE,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "sqlglot": sqlglot.__version__,
        "row_limit": MAX_ROWS,
        "timeout_seconds": QUERY_SECONDS,
        "query_sha256": digest(QUERY),
    }


def calculate(payload, content_digest, engine, *, evaluation=None, seconds=QUERY_SECONDS):
    if engine != ENGINE:
        raise RunRejected("engine_unavailable")
    deadline = monotonic() + seconds
    rows = payload["rows"]
    if not isinstance(rows, list):
        raise RunRejected("snapshot_invalid")
    if not 0 < len(rows) <= MAX_ROWS:
        raise RunRejected("row_limit")
    if digest(payload) != content_digest:
        raise RunRejected("snapshot_mismatch")
    rule = evaluation or payload["rule"]
    if evaluation is not None:
        identity = {key: value for key, value in evaluation.items() if key != "sha256"}
        if digest(identity) != evaluation.get("sha256") or input_changes(payload["rule"]["formula"], evaluation["formula"]):
            raise RunRejected("rule_mismatch")
    formula = Formula.model_validate(rule["formula"]).model_dump(mode="json")
    cutoff = date.fromisoformat(payload["parameters"]["cutoff"])
    ends_on = date.fromisoformat(payload["parameters"]["ends_on"])
    ratio = formula["kind"] == "ratio"
    values = []
    for row in rows:
        numerator, denominator = row["numerator"], row["denominator"]
        if not valid_integer(numerator) or (ratio and not valid_integer(denominator)) or (not ratio and denominator is not None):
            raise RunRejected("snapshot_invalid")
        if ratio and not denominator and formula["zero_denominator"] == "error":
            raise RunRejected("zero_denominator")
        values.append((numerator, denominator, ends_on.isoformat()))

    try:
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.set_progress_handler(lambda: int(monotonic() >= deadline), 20)
            connection.execute("CREATE TABLE snapshot_rows (numerator INTEGER NOT NULL, denominator INTEGER, business_end TEXT NOT NULL)")
            connection.executemany("INSERT INTO snapshot_rows VALUES (?, ?, ?)", values)
            connection.commit()
            connection.execute("PRAGMA query_only = ON")
            evaluated, numerator, denominator = connection.execute(QUERY, (cutoff.isoformat(),)).fetchone()
    except sqlite3.OperationalError as exc:
        if monotonic() >= deadline:
            raise RunRejected("timeout") from exc
        raise
    if monotonic() >= deadline:
        raise RunRejected("timeout")
    if evaluated != len(rows):
        raise RunRejected("snapshot_invalid")
    return dict(result_value(formula, numerator, denominator), row_count=evaluated)


def valid_integer(value):
    return type(value) is int and 0 <= value <= MAX_COUNT
