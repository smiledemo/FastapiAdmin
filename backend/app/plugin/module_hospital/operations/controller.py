"""Operations-only Prometheus scrape with bounded dependency probes."""

import asyncio
import secrets
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import func, or_, select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.config.setting import settings
from app.core.arq_queue_redis import get_async_redis_client
from app.core.database import async_db_session

from ..access import active_hospital, utcnow
from ..archive.index_model import ArchiveIndex
from ..archive.index_projection import projection_enabled
from ..archive.model import ArchiveExtraction
from ..archive.storage import S3Storage
from ..integration.collector_adapter import ACTIVE as COLLECTION_ACTIVE
from ..integration.model import IntegrationCollectionBatch, IntegrationCollectorRun, IntegrationQualityRun
from ..meeting.speech_model import SpeechJob
from ..metric.run_model import MetricRun
from .heartbeat import HEARTBEAT, monitored_workers
from .telemetry import monitoring_enabled, observations

OperationsRouter = APIRouter(prefix="/operations", tags=["医院运维"])
PROBE_TIMEOUT = 5
WATERMARK_BLOCKS = ("read_limit", "count_mismatch", "superseded", "invalid_snapshot")
QUALITY_OUTCOMES = ("error", "rejected")


async def integration_samples(db, active, now):
    run, batch, quality = IntegrationCollectorRun, IntegrationCollectionBatch, IntegrationQualityRun
    since = now - timedelta(minutes=15)
    running = run.status.in_(COLLECTION_ACTIVE)
    active_runs, unknown, oldest, failures = (await db.execute(select(
        func.count().filter(running),
        func.count().filter(run.status == "unknown"),
        func.min(run.created_at).filter(running),
        func.count().filter(run.status == "failed"),
    ).where(run.tenant_id.in_(active), or_(running, (run.status == "failed") & (run.updated_at >= since))))).one()
    yield f"hospital_collection_active {active_runs}"
    yield f"hospital_collection_unknown {unknown}"
    yield f"hospital_collection_oldest_active_seconds {max(0, int((now - oldest).total_seconds())) if oldest else 0}"
    yield f"hospital_collection_failures_15m {failures}"
    for model, timestamp, status, outcomes, metric in (
        (batch, batch.finalized_at, batch.disposition, WATERMARK_BLOCKS, "hospital_collection_watermark_blocks_15m"),
        (quality, quality.created_at, quality.status, QUALITY_OUTCOMES, "hospital_collection_quality_results_15m"),
    ):
        rows = (await db.execute(select(status, func.count()).where(
            model.tenant_id.in_(active), timestamp >= since, status.in_(outcomes),
        ).group_by(status))).all()
        counts = dict(rows)
        for outcome in outcomes:
            yield f'{metric}{{outcome="{outcome}"}} {counts.get(outcome, 0)}'


async def queue_samples():
    now = utcnow()
    active = select(TenantModel.id).where(active_hospital(now))
    samples = []
    async with asyncio.timeout(PROBE_TIMEOUT), async_db_session() as db:
        for label, model, created in (
            ("archive_ocr", ArchiveExtraction, ArchiveExtraction.updated_at),
            ("meeting_asr", SpeechJob, SpeechJob.requested_at),
            ("metric_run", MetricRun, MetricRun.queued_at),
            ("archive_index", ArchiveIndex, ArchiveIndex.updated_at),
        ):
            queued = model.status == "queued"
            columns = [
                func.count().filter(queued),
                func.min(created).filter(queued),
                func.count().filter(model.status == "running"),
                func.count().filter((model.status == "failed") & (model.updated_at >= now - timedelta(minutes=15))),
            ]
            if model is not ArchiveIndex:
                columns.append(func.count().filter((model.status == "running") & (model.lease_until <= now)))
            count, oldest, running, failures, *expired = (
                await db.execute(select(*columns).where(model.tenant_id.in_(active)))
            ).one()
            suffix = f'{{queue="{label}"}}'
            for metric, value in (
                ("queued", count), ("running", running), ("failures_15m", failures),
                ("expired_leases", expired[0] if expired else 0),
                ("oldest_queue_seconds", max(0, int((now - oldest).total_seconds())) if oldest else 0),
            ):
                samples.append(f"hospital_queue_{metric}{suffix} {value}")
        if projection_enabled():
            lag, failures = (await db.execute(select(
                func.count().filter(ArchiveIndex.projection.in_(("pending", "remove_pending"))),
                func.count().filter(ArchiveIndex.projection_error.is_(True)),
            ).where(ArchiveIndex.tenant_id.in_(active)))).one()
            samples.extend([f"hospital_index_projection_pending {lag}", f"hospital_index_projection_errors {failures}"])
        samples.extend([sample async for sample in integration_samples(db, active, now)])
    return samples


async def database_metrics():
    try:
        return ['hospital_dependency_up{dependency="database"} 1', *await queue_samples()]
    except Exception:
        return ['hospital_dependency_up{dependency="database"} 0']


async def redis_metrics(redis, workers):
    available, marks = False, []
    separate_worker_redis = bool(settings.REDIS_URL and settings.REDIS_URL != settings.REDIS_URI)
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            available = await redis.ping()
            if available and not separate_worker_redis:
                marks = await redis.mget(*(HEARTBEAT + worker for worker in workers))
    except Exception:
        pass
    samples = [f'hospital_dependency_up{{dependency="redis"}} {int(bool(available))}']
    if separate_worker_redis:
        try:
            async with asyncio.timeout(PROBE_TIMEOUT / 2):
                worker_redis = await get_async_redis_client()
                marks = await worker_redis.mget(*(HEARTBEAT + worker for worker in workers))
        except Exception:
            pass
        samples.append(f'hospital_dependency_up{{dependency="worker_redis"}} {int(bool(marks))}')
    samples.extend(
        f'hospital_worker_up{{worker="{name}"}} {int(bool(mark))}'
        for name, mark in zip(workers, marks or [None] * len(workers), strict=True)
    )
    return samples


async def storage_metrics():
    if not settings.HOSPITAL_ARCHIVE_S3_BUCKET:
        return ["hospital_archive_storage_configured 0"]
    try:
        store = S3Storage()
        async with asyncio.timeout(PROBE_TIMEOUT):
            available = await asyncio.to_thread(store.client.bucket_exists, store.bucket)
    except Exception:
        available = False
    return ["hospital_archive_storage_configured 1", f'hospital_dependency_up{{dependency="archive_storage"}} {int(available)}']


@OperationsRouter.get("/metrics", include_in_schema=False)
async def operations_metrics(request: Request):
    if not monitoring_enabled():
        raise HTTPException(404, "运维监控未启用")
    expected = ("Bearer " + settings.HOSPITAL_OPS_TOKEN).encode()
    supplied = request.headers.get("authorization", "").encode()
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(401, "运维监控凭据无效")
    workers = monitored_workers(bool(settings.HOSPITAL_ARCHIVE_S3_BUCKET))
    db, redis, storage = await asyncio.gather(
        database_metrics(), redis_metrics(getattr(request.app.state, "redis", None), workers), storage_metrics(),
    )
    return Response(
        "\n".join([*db, *redis, *storage, *observations(), ""]),
        media_type="text/plain; version=0.0.4",
        headers={"Cache-Control": "private, no-store"},
    )
