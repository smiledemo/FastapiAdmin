"""Claim metric jobs with expiring leases and record failures without exposing values."""

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import ProgrammingError

from app.core.database import async_db_session
from app.core.logger import logger

from ..access import METRIC_RUN, utcnow
from .batch_model import MetricBatch
from .run_compute import QUERY_SECONDS, RunRejected, calculate, environment
from .run_model import MetricRun, MetricSnapshot
from .run_service import RunService

LEASE = timedelta(seconds=45)
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Claim:
    id: int
    tenant_id: int
    definition_id: int
    snapshot_id: int
    user_id: int
    engine: str
    token: str


async def claim_run(sessions):
    async with sessions.begin() as db:
        now = utcnow()
        pair = (
            await db.execute(
                select(MetricRun, MetricBatch.definition_id)
                .join(MetricSnapshot, and_(MetricSnapshot.tenant_id == MetricRun.tenant_id, MetricSnapshot.id == MetricRun.snapshot_id))
                .join(MetricBatch, and_(MetricBatch.tenant_id == MetricSnapshot.tenant_id, MetricBatch.id == MetricSnapshot.batch_id))
                .where(or_(MetricRun.status == "queued", and_(MetricRun.status == "running", MetricRun.lease_until <= now)))
                .order_by(MetricRun.updated_at, MetricRun.id)
                .limit(1)
                .with_for_update(of=MetricRun, skip_locked=True)
            )
        ).one_or_none()
        if pair is None:
            return None
        row, definition_id = pair
        row.updated_at = now
        if row.attempts >= MAX_ATTEMPTS:
            row.status, row.error_code, row.finished_at = "failed", "worker_interrupted", now
            row.lease_until = row.lease_token = None
            RunService(db, row.tenant_id, row.requested_by).audit("metric.run.finish", definition_id, run_id=row.id, status="failed", error_code=row.error_code)
            return None
        row.status = "running"
        row.attempts += 1
        row.started_at = row.started_at or now
        row.lease_until, row.lease_token = now + LEASE, uuid4().hex
        return Claim(row.id, row.tenant_id, definition_id, row.snapshot_id, row.requested_by, row.rule_engine, row.lease_token)


def owned(claim):
    return select(MetricRun).where(
        MetricRun.id == claim.id,
        MetricRun.tenant_id == claim.tenant_id,
        MetricRun.status == "running",
        MetricRun.lease_token == claim.token,
        MetricRun.lease_until > utcnow(),
    )


async def finish(sessions, claim, result, error, execution_environment):
    async with sessions.begin() as db:
        row = await db.scalar(owned(claim).with_for_update().execution_options(populate_existing=True))
        if row is None:
            return
        service = RunService(db, claim.tenant_id, claim.user_id)
        if result is not None:
            try:
                await service.definition(claim.definition_id, METRIC_RUN)
            except HTTPException:
                result, error = None, "access_changed"
        row.status = "succeeded" if result is not None else "failed"
        row.result, row.error_code, row.environment = result, error, execution_environment
        row.finished_at = row.updated_at = utcnow()
        row.lease_token = row.lease_until = None
        service.audit("metric.run.finish", claim.definition_id, run_id=row.id, status=row.status, error_code=error)


async def process_run(sessions, claim):
    result = error = execution_environment = None
    try:
        async with sessions.begin() as db:
            service = RunService(db, claim.tenant_id, claim.user_id)
            await service.definition(claim.definition_id, METRIC_RUN)
            job = await db.scalar(owned(claim))
            if job is None:
                return
            snapshot = await db.scalar(select(MetricSnapshot).where(MetricSnapshot.tenant_id == claim.tenant_id, MetricSnapshot.id == claim.snapshot_id))
            if snapshot is None:
                raise RunRejected("snapshot_missing")
            payload, identity = snapshot.payload, snapshot.content_digest
            evaluation = job.evaluation
        execution_environment = environment()
        result = await asyncio.wait_for(asyncio.to_thread(calculate, payload, identity, claim.engine, evaluation=evaluation), QUERY_SECONDS + 1)
    except HTTPException:
        error = "access_changed"
    except TimeoutError:
        error = "timeout"
    except RunRejected as exc:
        error = str(exc)
    except Exception as exc:
        logger.warning("指标运行 {} 失败 ({})", claim.id, type(exc).__name__)
        error = "calculation_failed"
    await finish(sessions, claim, result, error, execution_environment)


async def metric_run_loop():
    while True:
        delay = 3
        try:
            claim = await claim_run(async_db_session)
            if claim is not None:
                await process_run(async_db_session, claim)
                delay = 0
        except asyncio.CancelledError:
            raise
        except ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                logger.warning("指标运行队列暂不可用 ({})", type(exc).__name__)
            delay = 30
        except Exception as exc:
            logger.warning("指标运行队列暂不可用 ({})", type(exc).__name__)
            delay = 10
        await asyncio.sleep(delay)
