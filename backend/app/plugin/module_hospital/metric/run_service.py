"""Freeze approved aggregate inputs and manage scoped calculation runs."""

from decimal import Decimal

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import and_, func, select

from ..access import METRIC_RUN, utcnow
from ..archive.service import digest
from ..service import public
from .analysis_result import run_result
from .batch_model import MetricBatch, MetricBatchRow
from .model import MetricVersion
from .run_compute import ENGINE, MAX_ROWS
from .run_model import MetricRun, MetricSnapshot
from .run_rules import changes, evaluation_rule, input_changes
from .schema import Formula
from .service import PAGE_SIZE, SUMMARY, MetricService

RUN_FIELDS = (
    "id",
    "status",
    "replay_of",
    "requested_by",
    "reason",
    "rule_engine",
    "attempts",
    "queued_at",
    "started_at",
    "finished_at",
    "environment",
    "error_code",
)
MAX_PENDING = 10


class RunService(MetricService):
    def source_batches(self, definition_id):
        return select(MetricBatch).where(MetricBatch.tenant_id == self.tenant_id, MetricBatch.definition_id == definition_id)

    def runs(self, definition_id):
        return (
            select(MetricRun, MetricSnapshot)
            .join(MetricSnapshot, and_(MetricSnapshot.tenant_id == MetricRun.tenant_id, MetricSnapshot.id == MetricRun.snapshot_id))
            .join(MetricBatch, and_(MetricBatch.tenant_id == MetricSnapshot.tenant_id, MetricBatch.id == MetricSnapshot.batch_id))
            .where(MetricRun.tenant_id == self.tenant_id, MetricBatch.definition_id == definition_id)
        )

    async def run_pair(self, definition_id, run_id):
        row = (await self.db.execute(self.runs(definition_id).where(MetricRun.id == run_id))).one_or_none()
        if row is None:
            raise HTTPException(404, "未找到可查看的运行")
        return row

    async def sources(self, definition_id, offset):
        await self.definition(definition_id, METRIC_RUN)
        rows = (await self.db.scalars(self.source_batches(definition_id).where(MetricBatch.status == "approved").order_by(MetricBatch.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return {
            "items": [public(batch, "id", "previous_id", "version_id", "period", "starts_on", "ends_on", "cutoff", "reviewed_at") for batch in rows[:PAGE_SIZE]],
            "has_more": len(rows) > PAGE_SIZE,
        }

    async def result_scope(self, resource):
        return resource, await self.grants(SUMMARY), await self.grants(METRIC_RUN)

    @staticmethod
    def describe_run(run, snapshot, scope):
        rule = evaluation_rule(run, snapshot)
        return dict(
            public(run, *RUN_FIELDS),
            result=run_result(run, snapshot, *scope),
            snapshot_id=snapshot.id,
            batch_id=snapshot.batch_id,
            snapshot_sha256=snapshot.content_digest,
            mapping_sha256=snapshot.mapping_digest,
            captured_at=public(snapshot, "captured_at")["captured_at"],
            parameters=snapshot.payload["parameters"],
            version_id=rule["id"],
            version_number=rule["number"],
            source_version_id=snapshot.payload["rule"]["id"],
            source_version_number=snapshot.payload["rule"]["number"],
            is_backcast=run.evaluation is not None,
        )

    async def history(self, definition_id, offset):
        _, resource, *_ = await self.definition(definition_id, METRIC_RUN)
        scope = await self.result_scope(resource)
        rows = (await self.db.execute(self.runs(definition_id).order_by(MetricRun.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return {"items": [self.describe_run(*row, scope) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}

    async def detail_run(self, definition_id, run_id):
        _, resource, *_ = await self.definition(definition_id, METRIC_RUN)
        run, snapshot = await self.run_pair(definition_id, run_id)
        result = self.describe_run(run, snapshot, await self.result_scope(resource))
        reproducible = None
        if run.replay_of and run.status == "succeeded" and result["result"] and not result["result"].get("suppressed"):
            prior, old_snapshot = await self.run_pair(definition_id, run.replay_of)
            if prior.status == "succeeded" and evaluation_rule(prior, old_snapshot)["id"] == result["version_id"]:
                reproducible = prior.result == run.result
        return dict(
            result,
            reproducible=reproducible,
            rule=evaluation_rule(run, snapshot),
            mapping_note=snapshot.payload["mapping_note"],
            row_count=len(snapshot.payload["rows"]),
            source_revision=snapshot.payload["source_revision"],
            source_reviewed_at=snapshot.payload["source_reviewed_at"],
        )

    async def freeze(self, definition_id, batch_id):
        batch = await self.db.scalar(self.source_batches(definition_id).where(MetricBatch.id == batch_id))
        if batch is None:
            raise HTTPException(404, "未找到本指标的来源批次")
        if batch.status != "approved":
            raise HTTPException(409, "只可使用已审核批次建立受控快照")
        old = await self.db.scalar(select(MetricSnapshot).where(MetricSnapshot.tenant_id == self.tenant_id, MetricSnapshot.batch_id == batch.id))
        if old:
            return old
        version = await self.version(definition_id, batch.version_id)
        try:
            formula = Formula.model_validate(version.formula).model_dump(mode="json")
        except ValidationError as exc:
            raise HTTPException(409, "来源口径无法形成有效的计算规则") from exc
        rows = (
            await self.db.scalars(select(MetricBatchRow).where(MetricBatchRow.tenant_id == self.tenant_id, MetricBatchRow.batch_id == batch.id).order_by(MetricBatchRow.id).limit(MAX_ROWS + 1))
        ).all()
        if not 0 < len(rows) <= MAX_ROWS or any(row.provenance is None for row in rows):
            raise HTTPException(409, f"快照须含 1 至 {MAX_ROWS} 条已确认的汇总分工")
        scope_fields = ("campus_id", "campus", "department_id", "department")
        inputs = [
            dict(
                public(row, "id", "revision", "numerator", "denominator"),
                organisation={key: row.organisation.get(key) for key in scope_fields},
                source_mode=row.provenance.get("mode"),
                file_sha256=row.provenance.get("sha256"),
            )
            for row in rows
        ]
        mapping = {"note": formula["mapping_note"], "organisations": [row["organisation"] for row in inputs]}
        payload = {
            "parameters": {
                "period": batch.period,
                "starts_on": batch.starts_on.isoformat(),
                "ends_on": batch.ends_on.isoformat(),
                "cutoff": batch.cutoff.isoformat(),
                "timezone": formula["timezone"],
            },
            "source_revision": batch.revision,
            "source_reviewed_at": public(batch, "reviewed_at")["reviewed_at"],
            "rule": dict(public(version, "id", "number", "published_at"), formula=formula),
            "mapping_note": mapping["note"],
            "rows": inputs,
        }
        snapshot = MetricSnapshot(
            tenant_id=self.tenant_id,
            batch_id=batch.id,
            captured_at=utcnow(),
            content_digest=digest(payload),
            mapping_digest=digest(mapping),
            payload=payload,
        )
        self.db.add(snapshot)
        await self.flush()
        self.audit("metric.snapshot.freeze", definition_id, snapshot_id=snapshot.id, batch_id=batch.id, sha256=snapshot.content_digest)
        return snapshot

    async def enqueue(self, definition_id, data, key, *, replay_of=None, backcast=False):
        _, resource, *_ = await self.definition(definition_id, METRIC_RUN, lock=True)
        evaluation = None
        if replay_of is not None:
            prior, snapshot = await self.run_pair(definition_id, replay_of)
            if prior.status in ("queued", "running"):
                raise HTTPException(409, "原运行尚未结束")
            engine = prior.rule_engine
            evaluation = prior.evaluation
        else:
            snapshot = await self.freeze(definition_id, data.batch_id)
            engine = ENGINE
        identity = {"replay_of": replay_of, "reason": data.reason}
        if backcast:
            identity["backcast"] = data.version_id
        fingerprint = digest(identity)
        existing = await self.db.scalar(
            select(MetricRun).where(
                MetricRun.tenant_id == self.tenant_id,
                MetricRun.snapshot_id == snapshot.id,
                MetricRun.requested_by == self.user_id,
                MetricRun.request_key == key,
            )
        )
        if existing:
            if existing.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他运行")
            return self.describe_run(existing, snapshot, await self.result_scope(resource))
        if backcast:
            if prior.status != "succeeded":
                raise HTTPException(409, "请从成功运行发起新口径回算")
            evaluation = await self.backcast_rule(definition_id, snapshot, data.version_id)
            engine = ENGINE
        waiting = await self.db.scalar(self.runs(definition_id).where(MetricRun.status.in_(("queued", "running"))).with_only_columns(func.count(MetricRun.id)))
        if waiting >= MAX_PENDING:
            raise HTTPException(409, "本指标待运行任务已满，请稍后重试")
        now = utcnow()
        run = MetricRun(
            tenant_id=self.tenant_id,
            snapshot_id=snapshot.id,
            replay_of=replay_of,
            status="queued",
            requested_by=self.user_id,
            reason=data.reason,
            request_key=key,
            request_digest=fingerprint,
            rule_engine=engine,
            evaluation=evaluation,
            attempts=0,
            queued_at=now,
            updated_at=now,
        )
        self.db.add(run)
        await self.flush()
        self.audit("metric.run.queue", definition_id, run_id=run.id, snapshot_id=snapshot.id, replay_of=replay_of, backcast=backcast)
        return self.describe_run(run, snapshot, await self.result_scope(resource))

    async def backcast_rule(self, definition_id, snapshot, version_id):
        version = await self.version(definition_id, version_id) if version_id is not None else await self.db.scalar(self.versions(definition_id).where(MetricVersion.active.is_(True)))
        original = snapshot.payload["rule"]
        if version is None or version.id == original["id"]:
            raise HTTPException(409, "请选择与来源不同的已发布口径")
        formula = Formula.model_validate(version.formula).model_dump(mode="json")
        if input_changes(original["formula"], formula):
            raise HTTPException(422, "新口径改变了汇总输入定义，须准备并审核按新口径统计的来源批次")
        rule = dict(public(version, "id", "number", "published_at"), formula=formula)
        return dict(rule, sha256=digest(rule))

    async def compare_runs(self, definition_id, left_id, right_id):
        _, resource, *_ = await self.definition(definition_id, METRIC_RUN)
        left, left_snapshot = await self.run_pair(definition_id, left_id)
        right, right_snapshot = await self.run_pair(definition_id, right_id)
        if left.id == right.id or {left.status, right.status} != {"succeeded"}:
            raise HTTPException(422, "请选择两次不同的成功运行")
        scope = await self.result_scope(resource)
        before = self.describe_run(left, left_snapshot, scope)
        after = self.describe_run(right, right_snapshot, scope)
        old = evaluation_rule(left, left_snapshot)["formula"]
        new = evaluation_rule(right, right_snapshot)["formula"]
        old_params, new_params = before["parameters"], after["parameters"]
        reasons = []
        if any(old_params[key] != new_params[key] for key in ("period", "starts_on", "ends_on")):
            reasons.append("different_period")
        if left_snapshot.mapping_digest != right_snapshot.mapping_digest:
            reasons.append("different_mapping")
        if input_changes(old, new) or old["unit"] != new["unit"] or old["ratio_scale"] != new["ratio_scale"]:
            reasons.append("different_basis")
        base, target = before["result"], after["result"]
        if not base or not target or base.get("suppressed") or target.get("suppressed"):
            reasons.append("protected")
        delta = None
        if not reasons:
            delta = {
                "numerator": target["numerator"] - base["numerator"],
                "denominator": target["denominator"] - base["denominator"] if target["denominator"] is not None else None,
                "value": format(Decimal(target["value"]) - Decimal(base["value"]), "f") if target["value"] is not None and base["value"] is not None else None,
            }
        self.audit("metric.run.compare", definition_id, left_id=left.id, right_id=right.id)
        return {
            "before": before,
            "after": after,
            "delta": delta,
            "reasons": reasons,
            "same_snapshot": left_snapshot.id == right_snapshot.id,
            "rule_changes": [{"field": field, "before": old.get(field), "after": new.get(field)} for field in changes(old, new)],
        }
