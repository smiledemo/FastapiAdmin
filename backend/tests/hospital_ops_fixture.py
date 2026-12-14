"""Isolated rehearsal glue for the real archive and operations HTTP handlers."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy import insert, select
from sqlalchemy.orm import undefer

from app.api.v1.module_system.user.model import UserModel
from app.common.enums import RedisInitKeyConfig
from app.config.setting import settings
from app.core.arq_queue_redis import create_async_redis_client
from app.core.base_schema import JWTPayloadSchema
from app.core.database import async_db_session, async_engine, create_tables
from app.core.middlewares import TenantMiddleware
from app.core.security import create_access_token
from app.plugin.module_hospital.access import utcnow
from app.plugin.module_hospital.archive.controller import ArchiveRouter
from app.plugin.module_hospital.archive.index_model import ArchiveIndex, ArchiveKnowledgeChunk
from app.plugin.module_hospital.archive.index_worker import rebuild_one
from app.plugin.module_hospital.archive.model import Archive, ArchiveVersion
from app.plugin.module_hospital.assessment.model import AssessmentRound
from app.plugin.module_hospital.metric.run_model import MetricRun
from app.plugin.module_hospital.model import Resource
from app.plugin.module_hospital.operations.controller import OperationsRouter
from app.plugin.module_hospital.report.model import HospitalReport
from app.plugin.module_hospital.seed import DEMO_CODE


@asynccontextmanager
async def lifespan(app):
    app.state.redis = await create_async_redis_client()
    try:
        yield
    finally:
        await app.state.redis.aclose()


import_module("app.scripts.initialize")

app = FastAPI(lifespan=lifespan)
app.add_middleware(TenantMiddleware)
app.include_router(ArchiveRouter, prefix="/hospital")
app.include_router(OperationsRouter, prefix="/hospital")


async def token(redis, user, label, target):
    session_id = f"hospital-rehearsal-{label}"
    await redis.set(f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}", json.dumps({
        "session_id": session_id, "user_id": user.id, "user_name": user.username, "tenant_id": user.tenant_id,
    }), ex=7200)
    await redis.set(f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{session_id}", "online", ex=7200)
    (target / f"{label}.token").write_text(create_access_token(
        JWTPayloadSchema(sub=session_id, exp=datetime.now(UTC) + timedelta(hours=2)),
    ))


async def seed(target, archives, chunks):
    if settings.DATABASE_HOST != "127.0.0.1" or not settings.DATABASE_NAME.startswith("hospital_ops_"):
        raise ValueError("本地容量样本仅用于隔离医院运维库")
    import_module("app.ai_services.worker")
    await create_tables()
    while await rebuild_one(async_db_session):
        pass
    async with async_db_session.begin() as db:
        users = {row.username: row for row in await db.scalars(select(UserModel).where(
            UserModel.username.in_(("assessment_reviewer", "assessment_backup")),
        ))}
        reader, denied = users["assessment_reviewer"], users["assessment_backup"]
        tenant = reader.tenant_id
        version, source, real_index = (await db.execute(
            select(ArchiveVersion, Resource, ArchiveIndex)
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .join(ArchiveIndex, ArchiveIndex.version_id == ArchiveVersion.id)
            .where(
                ArchiveVersion.tenant_id == tenant, Resource.name == "十月质量报告",
                Resource.state == "published", ArchiveIndex.status == "ready",
            )
        )).one()
        round_id = await db.scalar(select(AssessmentRound.id).where(AssessmentRound.tenant_id == tenant, AssessmentRound.status == "reviewed").limit(1))
        run_id = await db.scalar(select(MetricRun.id).where(MetricRun.tenant_id == tenant, MetricRun.status == "succeeded").limit(1))
        now = utcnow()
        # Synthetic search volume mirrors the indexed catalog shape. The approved report above is the
        # actual file, approval, and index sample used for backup and authorization verification.
        for start in range(0, archives, 100):
            numbers = range(start, min(start + 100, archives))
            resource_ids = (await db.scalars(insert(Resource).returning(Resource.id, sort_by_parameter_order=True), [
                {"tenant_id": tenant, "kind": "archive", "key": f"ops-load-{i}", "name": f"容量样本 {i}", "owner_dept_id": source.owner_dept_id,
                 "classification": 0, "state": "published", "created_by": reader.id}
                for i in numbers
            ])).all()
            archive_ids = (await db.scalars(insert(Archive).returning(Archive.id, sort_by_parameter_order=True), [
                {"tenant_id": tenant} for _ in numbers
            ])).all()
            version_ids = (await db.scalars(insert(ArchiveVersion).returning(ArchiveVersion.id, sort_by_parameter_order=True), [
                {"tenant_id": tenant, "archive_id": aid, "resource_id": rid, "version_no": 1, "directory_id": version.directory_id,
                 "category_id": version.category_id, "organisation_snapshot": version.organisation_snapshot, "created_by": reader.id,
                 "created_at": now, "request_key": f"load-{num}", "request_digest": "a" * 64}
                for aid, rid, num in zip(archive_ids, resource_ids, numbers, strict=True)
            ])).all()
            await db.execute(insert(ArchiveIndex).returning(ArchiveIndex.id, sort_by_parameter_order=True), [
                {"tenant_id": tenant, "version_id": vid, "approval_id": real_index.approval_id, "status": "ready", "chunk_count": chunks,
                 "updated_at": now, "projection": "ready", "projected_ordinal": chunks, "projection_error": False}
                for vid in version_ids
            ])
            indices = (await db.scalars(select(ArchiveIndex).where(ArchiveIndex.tenant_id == tenant, ArchiveIndex.version_id.in_(version_ids)))).all()
            await db.execute(insert(ArchiveKnowledgeChunk), [
                {"tenant_id": tenant, "index_id": idx.id, "ordinal": ordinal, "chunk_key": f"{idx.id:032x}{ordinal:08x}",
                 "page_number": 1, "page_label": "容量样本", "review_revision": 1, "section": "body", "start_offset": 0, "end_offset": 240,
                 "content": "合成占位文本" * 40, "normalized": "合成占位文本" * 40}
                for idx in indices for ordinal in range(1, chunks + 1)
            ])
            for aid, vid in zip(archive_ids, version_ids, strict=True):
                archive = await db.get(Archive, aid)
                archive.current_version_id = vid
        selection = [DEMO_CODE, version.id, reader.id, denied.id, round_id, run_id]
        if os.environ.get("HOSPITAL_OPS_INCLUDE_INTEGRATION") == "1":
            report = await db.scalar(select(HospitalReport).options(undefer(HospitalReport.reconciliation_snapshot)).where(
                HospitalReport.tenant_id == tenant, HospitalReport.reconciliation_snapshot.is_not(None),
            ).order_by(HospitalReport.id).limit(1))
            report_reader = await db.scalar(select(UserModel.id).where(
                UserModel.tenant_id == tenant, UserModel.username == "bundle_reviewer",
            ))
            reference = report.reconciliation_snapshot["scope"]["reference_submission_id"]
            batch = next(row for row in report.reconciliation_snapshot["batches"] if row["id"] == reference)
            selection.extend([reference, report_reader, batch["match"]["id"], batch["replay"]["id"], report.version_id])
        db.expunge(reader)
        db.expunge(denied)
    (target / "selection").write_text("\n".join(map(str, selection)) + "\n")
    redis = await create_async_redis_client()
    try:
        await token(redis, reader, "reader", target)
        await token(redis, denied, "denied", target)
    finally:
        await redis.aclose()
        await async_engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed(Path(os.environ["HOSPITAL_OPS_REHEARSAL_DIR"]), int(os.environ["HOSPITAL_OPS_ARCHIVES"]), int(os.environ["HOSPITAL_OPS_CHUNKS"])))
