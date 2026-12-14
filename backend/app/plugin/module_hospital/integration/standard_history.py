"""Re-execute the frozen hospital conversion without changing the historical submission."""

from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import undefer

from ..access import QUALITY_RUN, SUBMISSION_REVIEW, utcnow
from ..service import public
from .model import StandardExecutionPin, StandardHistoricalRun, StandardReleaseBundle
from .model import StandardSubmissionEvent as Event
from .schema import Input, Text
from .standard_datasets import snapshot_hash
from .standard_matching import StandardMatching
from .standard_submission import warehouse_snapshot
from .standard_warehouse import ENGINE, SourceInput, StandardWarehouse, source_reference


class ReplayInput(Input):
    reason: Text


def replay_evidence(row):
    if snapshot_hash(row.evidence) != row.sha256:
        raise HTTPException(409, "历史复现记录摘要无法核验")
    return public(row, "id", "submission_id", "created_at", "created_by", "sha256", "evidence")


class StandardHistory(StandardMatching):
    def history_runs(self, submission_id):
        return select(StandardHistoricalRun).where(
            StandardHistoricalRun.tenant_id == self.tenant_id, StandardHistoricalRun.submission_id == submission_id,
        )

    async def history_list(self, submission_id, offset):
        await self.require(SUBMISSION_REVIEW)
        submission = await self.submission(submission_id)
        rows = list(await self.db.scalars(self.history_runs(submission.id).order_by(StandardHistoricalRun.id.desc()).offset(offset).limit(51)))
        return {
            "items": [replay_evidence(row) for row in rows[:50]],
            "has_more": len(rows) > 50,
            "can_replay": bool(submission.dispatch_ref) and await self.can_manage(QUALITY_RUN),
        }

    async def receipts(self, submission_id):
        events = await self.db.scalars(self.events(submission_id).where(
            Event.kind.in_(("acceptance", "final")),
        ).options(undefer(Event.artifact)).order_by(Event.revision))
        return [
            dict(
                public(event, "id", "kind", "to_status", "artifact_sha256"),
                verified=event.artifact is not None and len(event.artifact) == event.artifact_size
                and sha256(event.artifact).hexdigest() == event.artifact_sha256,
            )
            for event in events
        ]

    async def replay_conversion(self, submission):
        warehouse = StandardWarehouse(self.db, self.tenant_id, self.user_id)
        try:
            source = await self.warehouse_source(submission.warehouse_id)
            if source.status != "ready" or warehouse_snapshot(source) != submission.warehouse_snapshot:
                raise HTTPException(409, "原报送关联的中间库快照无法核验")
            await self.warehouse_scope(source)
            await self.verify_warehouse(source)
            pin = await self.scoped(StandardExecutionPin, source.pin_id)
            bundle = await self.scoped(StandardReleaseBundle, source.bundle_id)
            components, missing = await warehouse.components(bundle)
            mapping = next((row for row in components["mappings"] if row.id == source.mapping_id), None)
            if missing or mapping is None:
                raise HTTPException(409, "原发布组合的冻结组件不可用")
            if source.evidence.get("engine") != ENGINE:
                raise HTTPException(409, "原转换执行版本不可用")
            if pin.input_ref != source_reference(source.collection_batch_id):
                raise HTTPException(409, "原执行绑定不再匹配采集批次")
            quality, run, stream = await warehouse.source(SourceInput(
                collection_batch_id=source.collection_batch_id, quality_id=source.source_quality_id,
            ))
            if (
                quality.snapshot_hash != source.source_sha256
                or source.evidence.get("source_rules_sha256") != quality.rules_hash
                or source.evidence.get("source_run_id") != run.id
                or source.evidence.get("source_engine") != run.engine_ref
                or (mapping.source_id, mapping.source_revision) != (stream.interface_id, stream.source_revision)
            ):
                raise HTTPException(409, "原采集运行、接口或质控摘要无法核验")
            output, evidence, _, source_count = await warehouse.calculate(pin, mapping, quality, run, stream, components)
        except HTTPException as exc:
            if exc.status_code not in (404, 409, 503):
                raise
            return {"status": "limited", "reason": exc.detail}
        ready = bool(evidence["target_quality"]) and all(item["passed"] for item in evidence["target_quality"])
        output_sha256 = snapshot_hash(output) if ready else None
        same = (
            source_count == source.source_count and output_sha256 == source.output_sha256
            and evidence["target_quality"] == source.evidence.get("target_quality")
        )
        return {
            "status": "matched" if same else "different",
            "row_count": len(output),
            "output_sha256": output_sha256,
            "quality_sha256": snapshot_hash(evidence["target_quality"]),
            "original_quality_sha256": snapshot_hash(source.evidence.get("target_quality")),
            "effective_id": pin.effective_id,
            "execution_at": pin.execution_at.isoformat() + "Z",
            "source_run_id": run.id,
            "environment": {key: evidence[key] for key in ("engine", "python", "source_engine", "target_quality_engine")},
            "original_environment": {key: source.evidence.get(key) for key in ("engine", "python", "source_engine", "target_quality_engine")},
        }

    async def replay(self, submission_id, data, key):
        await self.require(SUBMISSION_REVIEW)
        await self.require(QUALITY_RUN)
        submission = await self.submission(submission_id, package=True, lock=True)
        if not submission.dispatch_ref:
            raise HTTPException(409, "仅可复现已登记实际提交的报送批次")
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        row = await self.db.scalar(self.history_runs(submission.id).where(
            StandardHistoricalRun.created_by == self.user_id, StandardHistoricalRun.request_key == key,
        ))
        if row is not None:
            if row.request_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他历史复现请求")
            return replay_evidence(row)
        receipts = await self.receipts(submission.id)
        evidence = {
            "reason": data.reason,
            "package_sha256": submission.package_sha256,
            "package_verified": submission.package is not None and len(submission.package) == submission.package_size
            and sha256(submission.package).hexdigest() == submission.package_sha256,
            "warehouse": submission.warehouse_snapshot,
            "receipts": receipts,
            "conversion": await self.replay_conversion(submission),
            "province_limit": "reimport_details" if any(row["kind"] == "final" and row["to_status"] == "completed" and row["verified"] for row in receipts) else "no_verified_final_receipt",
        }
        row = StandardHistoricalRun(
            tenant_id=self.tenant_id, submission_id=submission.id, evidence=evidence, sha256=snapshot_hash(evidence),
            created_by=self.user_id, created_at=utcnow(), request_key=key, request_hash=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.standard.historical_replay", row.id, submission_id=submission.id, sha256=row.sha256)
        return replay_evidence(row)
