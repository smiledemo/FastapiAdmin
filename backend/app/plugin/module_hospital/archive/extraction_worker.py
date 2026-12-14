"""Execute durable archive jobs inside the existing worker process."""

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import ProgrammingError

from app.core.database import async_db_session
from app.core.logger import logger

from ..access import utcnow
from .extraction import ArchiveExtractionService
from .model import ArchiveExtraction, ArchiveVersion
from .storage import S3Storage

LEASE = timedelta(minutes=12)
HEARTBEAT_SECONDS = 60
MAX_CLAIMS = 3


@dataclass(frozen=True)
class Claim:
    job_id: int
    tenant_id: int
    user_id: int
    resource_id: int
    original_id: int
    expected_pages: int | None
    lease_token: str


async def claim_extraction(sessions):
    now = utcnow()
    async with sessions.begin() as db:
        row = (
            await db.execute(
                select(ArchiveExtraction, ArchiveVersion.resource_id)
                .join(ArchiveVersion, and_(ArchiveVersion.id == ArchiveExtraction.version_id, ArchiveVersion.tenant_id == ArchiveExtraction.tenant_id))
                .where(or_(ArchiveExtraction.status == "queued", and_(ArchiveExtraction.status == "running", ArchiveExtraction.lease_until <= now)))
                .order_by(ArchiveExtraction.updated_at, ArchiveExtraction.id)
                .limit(1)
                .with_for_update(of=ArchiveExtraction, skip_locked=True)
            )
        ).one_or_none()
        if row is None:
            return None
        job, resource_id = row
        job.updated_at = now
        if job.claims >= MAX_CLAIMS:
            job.status = "failed"
            job.error_code = "worker_interrupted"
            job.lease_token = None
            job.lease_until = None
            return None
        job.status = "running"
        job.claims += 1
        job.lease_token = uuid4().hex
        job.lease_until = now + LEASE
        return Claim(job.id, job.tenant_id, job.requested_by, resource_id, job.original_id, job.expected_pages, job.lease_token)


def claimed_row(claim):
    return (
        select(ArchiveExtraction)
        .where(
            ArchiveExtraction.id == claim.job_id,
            ArchiveExtraction.tenant_id == claim.tenant_id,
            ArchiveExtraction.status == "running",
            ArchiveExtraction.lease_token == claim.lease_token,
            ArchiveExtraction.lease_until > utcnow(),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def heartbeat(sessions, claim):
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            async with sessions.begin() as db:
                job = await db.scalar(claimed_row(claim))
                if job is None:
                    return
                job.lease_until = utcnow() + LEASE
        except Exception:
            logger.warning("医院档案识别任务 {} 暂未续租", claim.job_id)


async def finish(sessions, storage, claim, result, error):
    async with sessions.begin() as db:
        service = ArchiveExtractionService(db, claim.tenant_id, claim.user_id, storage)
        if result is not None:
            try:
                _, state, original, _ = await service.context(claim.resource_id, locked=True)
                if state != "draft" or original is None or original.id != claim.original_id:
                    raise HTTPException(409, "档案原件或状态已变化")
            except HTTPException:
                result, error = None, "access_changed"
        job = await db.scalar(claimed_row(claim))
        if job is None:
            return
        job.result = result
        job.error_code = error
        job.status = "ready" if result is not None else "failed"
        job.lease_token = None
        job.lease_until = None
        job.updated_at = utcnow()
        service.audit("archive.extraction.finish", claim.resource_id, extraction_id=job.id, status=job.status, error_code=error)


async def process_extraction(sessions, storage, claim, *, parser=None):
    result = error = None
    try:
        async with sessions.begin() as db:
            service = ArchiveExtractionService(db, claim.tenant_id, claim.user_id, storage)
            _, state, original, _ = await service.context(claim.resource_id)
            if state != "draft" or not original or original.id != claim.original_id:
                raise HTTPException(404, "档案原件或状态已变化")
            content, media_type = await service.read_original_for_processing(claim.resource_id)
            if not await service.authorize("archive:view", claim.resource_id):
                raise HTTPException(404, "档案授权已变化")
    except HTTPException as exc:
        error = "access_changed" if exc.status_code == 404 else "storage"
    else:
        # Keep OCR imports out of the API process and out of worker startup.
        from .extraction_parser import ExtractionError, parse_archive

        try:
            result = await asyncio.to_thread(parser or parse_archive, content, media_type, claim.expected_pages)
        except ExtractionError as exc:
            error = str(exc)
        except Exception as exc:
            logger.warning("医院档案识别任务 {} 失败 ({})", claim.job_id, type(exc).__name__)
            error = "parse_failed"
    await finish(sessions, storage, claim, result, error)


async def archive_extraction_loop():
    storage = S3Storage()
    while True:
        try:
            claim = await claim_extraction(async_db_session)
            if claim is not None:
                renewal = asyncio.create_task(heartbeat(async_db_session, claim))
                try:
                    await process_extraction(async_db_session, storage, claim)
                finally:
                    renewal.cancel()
                    await asyncio.gather(renewal, return_exceptions=True)
                continue
        except ProgrammingError as exc:
            # An older deployment can still serve the rest of the worker during migration.
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                logger.warning("医院档案识别队列数据库错误 ({})", type(exc.orig).__name__)
        except Exception as exc:
            logger.warning("医院档案识别队列执行失败 ({})", type(exc).__name__)
        await asyncio.sleep(5)
