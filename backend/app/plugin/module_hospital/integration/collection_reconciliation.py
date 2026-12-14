"""Compare collection snapshots inside a read-only PostgreSQL transaction."""

import asyncio
import ssl
from contextlib import asynccontextmanager

import asyncpg

from .collector_adapter import LOOPBACK, CollectorError, Cursor, snapshot_name


def snapshot_relation(binding, run):
    table = snapshot_name(run.tenant_id, run.external_id)
    if not run.external_id.isascii() or not run.external_id.isdecimal() or run.snapshot_ref != f"{binding.staging_schema}.{table}":
        raise CollectorError("snapshot_reference_invalid")
    return f'"{binding.staging_schema}"."{table}"'


def snapshot_rows(binding, run):
    columns = ", ".join(f'"{field}"' for field in run.request["fields"])
    changed_at, event_id = (f'"{field}"' for field in binding.watermark)

    return f"""SELECT {changed_at} AS ts, {event_id} AS eid, to_jsonb(picked) AS payload
               FROM (SELECT {columns} FROM {snapshot_relation(binding, run)} LIMIT {run.row_count + 1}) AS picked"""


async def snapshot_summary(db, binding, run):
    lower = Cursor.model_validate(run.request["lower"])
    upper = Cursor.model_validate(run.request["upper"])
    stats = await db.fetchrow(
        f"""
        WITH observed AS ({snapshot_rows(binding, run)})
        SELECT count(*) AS actual_rows,
               count(*) FILTER (WHERE ts IS NULL OR eid IS NULL) AS null_keys,
               count(*) FILTER (WHERE (ts, eid) <= ($1::timestamptz, $2::bigint)
                                    OR (ts, eid) > ($3::timestamptz, $4::bigint)) AS outside_bounds,
               count(*) FILTER (WHERE ts IS NOT NULL AND eid IS NOT NULL) -
                   count(DISTINCT (ts, eid)) FILTER (WHERE ts IS NOT NULL AND eid IS NOT NULL) AS duplicate_keys,
               encode(sha256(convert_to(coalesce(string_agg(
                   encode(sha256(convert_to(payload::text, 'UTF8')), 'hex'), ''
                   ORDER BY ts, eid, payload::text COLLATE "C"
               ), ''), 'UTF8')), 'hex') AS sha256
        FROM observed
    """,
        *lower.key(),
        *upper.key(),
    )
    return dict(stats, expected_rows=run.row_count)


@asynccontextmanager
async def staging_connection(binding):
    endpoint = binding.staging
    async with asyncio.timeout(20):
        connection = await asyncpg.connect(
            host=endpoint.host,
            port=endpoint.port,
            database=endpoint.database,
            user=endpoint.user,
            password=endpoint.password.get_secret_value(),
            ssl=False if endpoint.host in LOOPBACK else ssl.create_default_context(),
            timeout=5,
            command_timeout=12,
            server_settings={"timezone": "UTC", "statement_timeout": "12000"},
        )
        try:
            async with connection.transaction(isolation="repeatable_read", readonly=True):
                yield connection
        finally:
            connection.terminate()


async def compare_snapshots(binding, candidate, baseline):
    """Return aggregate evidence only. Row values remain in the staging database."""
    try:
        async with staging_connection(binding) as connection:
            current = await snapshot_summary(connection, binding, candidate)
            previous = await snapshot_summary(connection, binding, baseline) if baseline is not None else None
            report = {"candidate": current, "baseline": previous}
            for stats in (current, previous):
                if stats and (stats["actual_rows"] != stats["expected_rows"] or stats["null_keys"] or stats["duplicate_keys"] or stats["outside_bounds"]):
                    return dict(report, outcome="invalid_snapshot")
            if previous is None:
                return dict(report, outcome="recovered")
            counts = await connection.fetchrow(f"""
                WITH previous AS ({snapshot_rows(binding, baseline)}), current AS ({snapshot_rows(binding, candidate)})
                SELECT count(*) FILTER (WHERE previous.eid IS NULL) AS added,
                       count(*) FILTER (WHERE current.eid IS NULL) AS missing,
                       count(*) FILTER (
                           WHERE previous.eid IS NOT NULL AND current.eid IS NOT NULL
                           AND previous.payload IS DISTINCT FROM current.payload
                       ) AS changed
                FROM previous FULL JOIN current USING (ts, eid)
            """)
            outcome = "different" if any(counts.values()) or previous["sha256"] != current["sha256"] else "matched"
            return dict(report, **dict(counts), outcome=outcome)
    except (TimeoutError, OSError, asyncpg.PostgresError, asyncpg.InterfaceError):
        raise CollectorError("staging_reconciliation_unavailable") from None
