"""Index approved content and reconcile its durable Milvus projection."""

import asyncio
from datetime import timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import ProgrammingError

from app.api.v1.module_platform.tenant.model import TenantModel
from app.core.database import async_db_session
from app.core.logger import logger

from ..access import active_hospital, utcnow
from ..model import Resource
from .index_model import ArchiveIndex, ArchiveKnowledgeChunk
from .index_projection import MilvusArchiveProjection, projection_enabled
from .indexing import IndexSourceError, queue_index, remove_sql_chunks, snapshot_chunks, withdraw_index
from .model import ArchiveApproval, ArchiveVersion

PUBLISHED_STATES = ("published", "frozen")


async def backfill_indexes(sessions, *, limit=30):
    async with sessions.begin() as db:
        existing = (
            select(ArchiveIndex.id)
            .where(
                ArchiveIndex.tenant_id == ArchiveVersion.tenant_id,
                ArchiveIndex.version_id == ArchiveVersion.id,
            )
            .exists()
        )
        rows = (
            await db.execute(
                select(ArchiveVersion, ArchiveApproval.id)
                .join(ArchiveApproval, and_(ArchiveApproval.tenant_id == ArchiveVersion.tenant_id, ArchiveApproval.version_id == ArchiveVersion.id))
                .join(Resource, Resource.id == ArchiveVersion.resource_id)
                .join(TenantModel, TenantModel.id == ArchiveVersion.tenant_id)
                .where(active_hospital(utcnow()), Resource.state.in_(PUBLISHED_STATES), ArchiveApproval.status == "approved", ~existing)
                .order_by(ArchiveVersion.id)
                .limit(limit)
                .with_for_update(of=ArchiveVersion, skip_locked=True)
            )
        ).all()
        for version, approval_id in rows:
            if await db.scalar(select(Resource.state).where(Resource.id == version.resource_id)) in PUBLISHED_STATES:
                await queue_index(db, version, approval_id)
        return len(rows)


def scoped_work():
    # Publisher, rebuild handler and projection worker all serialize on the version row.
    return (
        select(ArchiveVersion, ArchiveIndex)
        .join(ArchiveIndex, and_(ArchiveIndex.tenant_id == ArchiveVersion.tenant_id, ArchiveIndex.version_id == ArchiveVersion.id))
        .order_by(ArchiveIndex.updated_at, ArchiveIndex.id)
        .limit(1)
        .with_for_update(of=(ArchiveVersion, ArchiveIndex), skip_locked=True)
    )


async def rebuild_one(sessions):
    async with sessions.begin() as db:
        work = (await db.execute(scoped_work().where(ArchiveIndex.status == "queued"))).one_or_none()
        if work is None:
            return False
        version, index = work
        state = await db.scalar(select(Resource.state).where(Resource.id == version.resource_id))
        if state not in PUBLISHED_STATES:
            await withdraw_index(db, version)
            return True
        await remove_sql_chunks(db, index)
        try:
            chunks = await snapshot_chunks(db, index)
        except (IndexSourceError, KeyError, TypeError, ValueError) as exc:
            index.status = "failed"
            index.error_code = str(exc) if isinstance(exc, IndexSourceError) else "invalid_source"
            index.projection = "remove_pending"
        else:
            db.add_all(chunks)
            index.status = "ready" if chunks else "metadata_only"
            index.chunk_count = len(chunks)
        index.updated_at = utcnow()
        return True


async def project_one(sessions, projection, *, batch_size=200):
    async with sessions.begin() as db:
        work = (
            await db.execute(
                scoped_work().where(
                    or_(
                        ArchiveIndex.projection == "remove_pending",
                        and_(ArchiveIndex.projection == "pending", ArchiveIndex.status.in_(("ready", "metadata_only"))),
                    ),
                    or_(ArchiveIndex.retry_at.is_(None), ArchiveIndex.retry_at <= utcnow()),
                )
            )
        ).one_or_none()
        if work is None:
            return False
        version, index = work
        state = await db.scalar(select(Resource.state).where(Resource.id == version.resource_id))
        if state not in PUBLISHED_STATES and index.status != "withdrawn":
            await withdraw_index(db, version)
        remove = index.projection == "remove_pending"
        chunks = []
        if not remove:
            chunks = (
                await db.execute(
                    select(ArchiveKnowledgeChunk.ordinal, ArchiveKnowledgeChunk.chunk_key, ArchiveKnowledgeChunk.normalized)
                    .where(ArchiveKnowledgeChunk.tenant_id == index.tenant_id, ArchiveKnowledgeChunk.index_id == index.id, ArchiveKnowledgeChunk.ordinal > index.projected_ordinal)
                    .order_by(ArchiveKnowledgeChunk.ordinal)
                    .limit(batch_size)
                )
            ).all()

        def synchronize():
            if remove or not index.projected_ordinal:
                projection.remove(index.tenant_id, version.id)
            if chunks:
                projection.upsert(index.tenant_id, version.id, index.approval_id, [(key, text) for _, key, text in chunks])

        task = asyncio.create_task(asyncio.to_thread(synchronize))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise
        except Exception as exc:
            logger.warning("医院档案索引投影暂不可用 ({})", type(exc).__name__)
            index.projection_error = True
            index.retry_at = utcnow() + timedelta(seconds=60)
        else:
            index.projection_error = False
            index.retry_at = None
            if remove:
                index.projection = "removed"
            else:
                if chunks:
                    index.projected_ordinal = chunks[-1][0]
                if index.projected_ordinal >= index.chunk_count:
                    index.projection = "ready"
        index.updated_at = utcnow()
        return True


async def archive_index_loop():
    projection = MilvusArchiveProjection() if projection_enabled() else None
    try:
        while True:
            try:
                changed = await rebuild_one(async_db_session)
                if not changed:
                    changed = bool(await backfill_indexes(async_db_session))
                if projection:
                    changed = await project_one(async_db_session, projection) or changed
                if changed:
                    await asyncio.sleep(0.05)
                    continue
            except ProgrammingError as exc:
                if getattr(exc.orig, "sqlstate", None) != "42P01":
                    logger.warning("医院档案索引数据库错误 ({})", type(exc.orig).__name__)
            except Exception as exc:
                logger.warning("医院档案索引执行失败 ({})", type(exc).__name__)
            await asyncio.sleep(5)
    finally:
        if projection:
            await asyncio.to_thread(projection.close)
