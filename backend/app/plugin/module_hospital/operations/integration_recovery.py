"""Check cited integration evidence in a restored database without re-executing jobs."""

from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import undefer

from ..access import SUBMISSION_REVIEW
from ..integration.model import (
    IntegrationCollectionBatch,
    IntegrationCollectionStream,
    IntegrationCollectorRun,
    IntegrationQualityRun,
    StandardEffectiveEvent,
    StandardExecutionPin,
    StandardHistoricalRun,
    StandardReleaseBundle,
)
from ..integration.standard_datasets import snapshot_hash
from ..integration.standard_history import StandardHistory, replay_evidence
from ..integration.standard_impact import StandardImpact
from ..integration.standard_submission import warehouse_snapshot
from ..integration.standard_warehouse import source_reference
from ..report.model import HospitalReport
from ..service import public


async def submission_fingerprint(db, tenant_id, reader_id, submission_id, match_id=None, replay_id=None):
    service = StandardHistory(db, tenant_id, reader_id)
    await service.require(SUBMISSION_REVIEW)
    row = await service.submission(submission_id, package=True)
    source = await service.warehouse_source(row.warehouse_id)
    if (
        not row.dispatch_ref or source.status != "ready" or row.warehouse_snapshot != warehouse_snapshot(source)
        or row.package is None or len(row.package) != row.package_size
        or sha256(row.package).hexdigest() != row.package_sha256
    ):
        raise ValueError("报送原件或冻结中间库快照校验失败")
    await service.warehouse_scope(source)
    await service.verify_warehouse(source)
    pin = await service.scoped(StandardExecutionPin, source.pin_id)
    decision = await service.scoped(StandardEffectiveEvent, pin.effective_id)
    bundle = await service.scoped(StandardReleaseBundle, source.bundle_id)
    _, missing = await StandardImpact(db, tenant_id, reader_id).components(bundle)
    batch = await service.scoped(IntegrationCollectionBatch, source.collection_batch_id)
    stream = await service.scoped(IntegrationCollectionStream, batch.stream_id)
    run = await service.scoped(IntegrationCollectorRun, batch.run_id)
    quality = await service.scoped(IntegrationQualityRun, source.source_quality_id)
    if (
        missing or pin.input_ref != source_reference(batch.id) or batch.disposition != "committed" or run.status != "succeeded"
        or quality.status != "passed" or quality.batch_id != batch.id or quality.snapshot_hash != source.source_sha256
        or quality.rules_hash != source.evidence.get("source_rules_sha256") or run.id != source.evidence.get("source_run_id")
    ):
        raise ValueError("冻结组件、源采集批次或质控证据校验失败")

    receipts = await service.receipts(row.id)
    if any(not receipt["verified"] for receipt in receipts):
        raise ValueError("省端回执校验失败")
    detail = await service.submission_detail(row.id)
    dispatch = [event for event in detail["history"] if event["kind"] == "dispatch"]
    if len(dispatch) != 1 or dispatch[0]["external_ref"] != row.dispatch_ref:
        raise ValueError("实际提交的事件与报送批次不一致")
    lineage = None
    if row.predecessor_id is not None:
        parent = await service.submission(row.predecessor_id)
        if not parent.dispatch_ref or row.root_submission_id != (parent.root_submission_id or parent.id):
            raise ValueError("补报更正批次关系无法核验")
        lineage = public(parent, "id", "dispatch_ref", "package_sha256")
    binding = public(pin, "effective_id", "purpose", "execution_at", "input_ref", "input_sha256")
    effective = public(decision, "id", "action", "revision", "execution_at", "approval_id", "trial_id", "trial_sha256")
    result = {
        "submission_id": row.id,
        "package_sha256": row.package_sha256,
        "warehouse": row.warehouse_snapshot,
        "submission_history_sha256": snapshot_hash(detail["history"]),
        "predecessor_id": row.predecessor_id,
        "root_submission_id": row.root_submission_id,
        "predecessor": lineage,
        "receipts": receipts,
        "execution_binding_sha256": snapshot_hash([
            binding, effective, decision.data_from.isoformat(), decision.data_until.isoformat() if decision.data_until else None,
        ]),
        "source_run_id": run.id,
        "source_binding_sha256": run.binding_hash,
        "source_window_sha256": snapshot_hash([run.request, run.row_count, batch.source_count, batch.upper_evidence]),
        "stream_watermark_sha256": snapshot_hash(stream.watermark),
        "quality_sha256": snapshot_hash([quality.rules_hash, quality.rules_snapshot, quality.snapshot_hash, quality.results, source.evidence]),
    }
    if match_id is not None:
        _, match = await service.matching_run(row.id, match_id)
        if match.receipt_id is not None and match.receipt_id not in {receipt["id"] for receipt in receipts}:
            raise ValueError("院省明细核对引用的回执未通过核验")
        result["match"] = public(match, "id", "sha256")
    if replay_id is not None:
        replay = await db.scalar(service.history_runs(row.id).where(StandardHistoricalRun.id == replay_id))
        if replay is None:
            raise ValueError("指定复现运行与报送批次不匹配")
        evidence = replay_evidence(replay)
        result["replay"] = {"id": evidence["id"], "sha256": evidence["sha256"]}
    return result


async def reconciliation_fingerprint(service, version_id):
    state = await service.version(version_id)
    if state["state"] not in {"published", "frozen"}:
        raise ValueError("恢复样本须为已发布的院省报告")
    report = await service.db.scalar(select(HospitalReport).options(undefer(HospitalReport.reconciliation_snapshot)).where(
        HospitalReport.tenant_id == service.tenant_id, HospitalReport.version_id == version_id,
    ))
    original = await service.original(version_id)
    if report is None or report.reconciliation_snapshot is None or original is None:
        raise ValueError("恢复样本缺少院省报告来源快照或原件")
    checksum = snapshot_hash(report.reconciliation_snapshot)
    if (
        report.sha256 != sha256(report.body.encode()).hexdigest() or original.sha256 != report.sha256
        or f"来源快照 SHA-256 {checksum}" not in report.body.splitlines()
    ):
        raise ValueError("院省报告原件或来源快照校验失败")
    await service.verified_file(original)
    return {"version_id": version_id, "sha256": report.sha256, "sources_sha256": checksum}
