"""Capture a recovery fingerprint or compare the restored target to the source."""

import argparse
import asyncio
import json
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.api.v1.module_platform.tenant.model import TenantModel
from app.config.setting import settings
from app.core.database import async_db_session, async_engine

from ..access import HospitalAccessService, active_hospital, utcnow
from ..archive.files import ArchiveFileService
from ..archive.index_model import ArchiveIndex, ArchiveKnowledgeChunk
from ..archive.indexing import snapshot_chunks, version_index
from ..archive.migration.model import ArchiveMigrationEntry
from ..archive.migration.runner import verify_index
from ..archive.model import ArchiveApproval, ArchiveObject, ArchiveVersion
from ..archive.schema import ArchiveVersionInput
from ..archive.service import digest
from ..archive.storage import S3Storage
from ..assessment.model import AssessmentProject, AssessmentRound
from ..assessment.review_model import AssessmentEvent
from ..meeting.model import Meeting
from ..metric.run_model import MetricRun, MetricSnapshot
from ..model import Grant, Resource, ResourceCampus
from .integration_recovery import reconciliation_fingerprint, submission_fingerprint

COUNT_MODELS = (
    Resource, Grant, ArchiveVersion, ArchiveObject, ArchiveApproval, ArchiveIndex, ArchiveKnowledgeChunk,
    ArchiveMigrationEntry, AssessmentProject, AssessmentRound, AssessmentEvent, Meeting, MetricSnapshot, MetricRun,
)


async def capture(db, storage, args):
    submission_id = getattr(args, "submission_id", None)
    integration_reader = getattr(args, "integration_reader_id", None)
    match_id = getattr(args, "match_id", None)
    replay_id = getattr(args, "replay_id", None)
    reconciliation_id = getattr(args, "reconciliation_report_id", None)
    if (submission_id is None) != (integration_reader is None) or (submission_id is None and (match_id or replay_id)):
        raise ValueError("报送恢复样本须同时填写批次编号和报送复核员编号")
    tenant_id = await db.scalar(select(TenantModel.id).where(TenantModel.code == args.tenant, active_hospital(utcnow())))
    if tenant_id is None:
        raise ValueError("未找到指定医院租户")
    service = ArchiveFileService(db, tenant_id, args.reader_id, storage)
    if args.reader_id == args.denied_id:
        raise ValueError("恢复样本须使用不同权限的两个院内账号")
    await service.user(args.reader_id)
    await service.user(args.denied_id)
    state = await service.version(args.version_id)
    version = await service.scoped(ArchiveVersion, args.version_id)
    original = await service.original(version.id)
    if not original or not state["is_current"] or state["state"] not in {"published", "frozen"}:
        raise ValueError("恢复样本须为已发布且已登记原件的当前版本")
    await service.verified_file(original)
    access = {}
    for key, user in (("reader", args.reader_id), ("denied", args.denied_id)):
        policy = HospitalAccessService(db, tenant_id, user)
        access[key] = [action for action in ("view", "preview", "search", "download", "print")
                       if await policy.authorize(f"archive:{action}", version.resource_id)]
    if not {"view", "search", "preview"} <= set(access["reader"]) or access["denied"]:
        raise ValueError("恢复样本允许者或拒绝者的权限与预期不符")

    index = await version_index(db, version)
    if not index:
        raise ValueError("恢复样本缺少正文索引")
    problem, projection_lag = await verify_index(db, index, original, expect_text=True)
    if problem or projection_lag:
        raise ValueError("恢复样本的正文索引或投影核对未通过")
    chunks = await snapshot_chunks(db, index)
    counts = {
        model.__tablename__: await db.scalar(select(func.count(model.id)).where(model.tenant_id == tenant_id))
        for model in COUNT_MODELS
    }
    metadata = ArchiveVersionInput.model_validate({name: state[name] for name in ArchiveVersionInput.model_fields}).model_dump(mode="json")
    campuses = list(await db.scalars(select(ResourceCampus.campus_id).where(
        ResourceCampus.tenant_id == tenant_id, ResourceCampus.resource_id == version.resource_id,
    ).order_by(ResourceCampus.campus_id)))
    metadata_fingerprint = digest([metadata, version.version_no, version.base_version_id, version.organisation_snapshot, campuses])
    result = {
        "tenant": args.tenant, "tenant_id": tenant_id, "reader_id": args.reader_id, "denied_id": args.denied_id,
        "schema_heads": sorted(await db.scalars(text("select version_num from alembic_version"))),
        "counts": counts, "archive_version_id": version.id, "archive_metadata_sha256": metadata_fingerprint,
        "original": {"sha256": original.sha256, "byte_size": original.byte_size}, "archive_access": access,
        "index": {"approval_id": index.approval_id, "count": len(chunks), "keys_sha256": digest([chunk.chunk_key for chunk in chunks])},
    }
    if args.round_id:
        round_row = await service.scoped(AssessmentRound, args.round_id)
        events = (await db.scalars(select(AssessmentEvent).where(
            AssessmentEvent.tenant_id == tenant_id, AssessmentEvent.target_kind == "round",
            AssessmentEvent.target_id == round_row.id,
        ).order_by(AssessmentEvent.revision))).all()
        if round_row.status != "reviewed" or not events:
            raise ValueError("恢复样本评审轮次须已定稿并有历史事件")
        result["assessment"] = {
            "round_id": round_row.id, "status": round_row.status,
            "events_sha256": digest([[event.revision, event.action, event.snapshot] for event in events]),
        }
    if args.run_id:
        run = await service.scoped(MetricRun, args.run_id)
        snapshot = await service.scoped(MetricSnapshot, run.snapshot_id)
        if run.status != "succeeded" or snapshot.content_digest != digest(snapshot.payload):
            raise ValueError("恢复样本指标运行或快照校验失败")
        result["metric"] = {"run_id": run.id, "snapshot_sha256": snapshot.content_digest, "result_sha256": digest(run.result)}
    if submission_id is not None:
        result["integration"] = await submission_fingerprint(db, tenant_id, integration_reader, submission_id, match_id, replay_id)
    if reconciliation_id is not None:
        report_reader = ArchiveFileService(db, tenant_id, integration_reader, storage) if integration_reader else service
        result["reconciliation_report"] = await reconciliation_fingerprint(report_reader, reconciliation_id)
    return result


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot")
    snapshot.add_argument("--tenant", required=True)
    snapshot.add_argument("--version-id", required=True, type=int)
    snapshot.add_argument("--reader-id", required=True, type=int)
    snapshot.add_argument("--denied-id", required=True, type=int)
    snapshot.add_argument("--round-id", type=int)
    snapshot.add_argument("--run-id", type=int)
    snapshot.add_argument("--submission-id", type=int)
    snapshot.add_argument("--integration-reader-id", type=int)
    snapshot.add_argument("--match-id", type=int)
    snapshot.add_argument("--replay-id", type=int)
    snapshot.add_argument("--reconciliation-report-id", type=int)
    compare = commands.add_parser("compare")
    compare.add_argument("source", type=Path)
    compare.add_argument("restored", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "snapshot":
            if settings.DATABASE_TYPE != "postgres":
                raise ValueError("恢复核对使用 PostgreSQL 快照")
            async with async_db_session() as db:
                result = await capture(db, S3Storage(), args)
        else:
            source, target = (json.loads(path.read_text()) for path in (args.source, args.restored))
            required = {"tenant", "schema_heads", "counts", "archive_version_id", "original", "archive_access", "index"}
            if any(not isinstance(value, dict) or not required <= value.keys() for value in (source, target)):
                raise ValueError("恢复对照文件须为有效的快照报告")
            changed = sorted(key for key in source.keys() | target.keys() if source.get(key) != target.get(key))
            result = {"ok": not changed, "differences": changed}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("ok") is False else 0
    except (HTTPException, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": exc.detail if isinstance(exc, HTTPException) else str(exc)}, ensure_ascii=False))
        return 1
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
