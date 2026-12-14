"""Persist quality execution evidence and conditionally release a staged batch."""

import base64
import binascii
import hashlib
import json
from itertools import islice

from fastapi import HTTPException
from sqlalchemy import String, cast, select
from sqlalchemy.orm import defer

from ..access import QUALITY_FINDINGS, QUALITY_RULES, QUALITY_RUN, utcnow
from ..service import FoundationService, public
from .collector_service import CollectionExecution
from .model import IntegrationCollectionBatch as Batch
from .model import IntegrationCollectionStream as Stream
from .model import IntegrationCollectorRun as Run
from .model import IntegrationQualityRun as QualityRun
from .quality_adapter import ENGINE_VERSION, QualityAdapter, QualityError, QualityProfile, quality_snapshot
from .quality_rules import QualityRuleRegistry


def describe(row, findings_available=None):
    data = public(
        row,
        "id",
        "batch_id",
        "request_key",
        "rules_version",
        "rules_hash",
        "snapshot_hash",
        "engine_version",
        "status",
        "diagnostic",
        "results",
        "created_by",
        "created_at",
    )
    data["findings_available"] = row.findings is not None if findings_available is None else findings_available
    return data


def positions(mask):
    for index, value in enumerate(mask):
        while value:
            bit = value & -value
            yield index * 8 + bit.bit_length() - 1
            value ^= bit


async def require_quality_release(db, tenant_id, batch_id, quality_run_id, *, rules_hash, snapshot_hash):
    """Require a pass for the exact selected batch, approved rules and current snapshot."""
    result = await db.scalar(
        select(QualityRun.id)
        .join(
            Batch,
            (Batch.id == QualityRun.batch_id) & (Batch.tenant_id == QualityRun.tenant_id),
        )
        .where(
            QualityRun.tenant_id == tenant_id,
            QualityRun.batch_id == batch_id,
            QualityRun.id == quality_run_id,
            Batch.disposition == "committed",
            QualityRun.status == "passed",
            QualityRun.engine_version == ENGINE_VERSION,
            QualityRun.rules_hash == rules_hash,
            QualityRun.snapshot_hash == snapshot_hash,
        )
    )
    if result is None:
        raise HTTPException(409, "当前批次快照与现行规则未满足质控放行条件")


class QualityRuns(FoundationService):
    async def streams(self, offset):
        if not await self.can_manage(QUALITY_RULES):
            await self.require(QUALITY_RUN)
        query = select(Stream).where(Stream.tenant_id == self.tenant_id).order_by(Stream.id.desc())
        rows = list(await self.db.scalars(query.offset(offset).limit(51)))
        return {"items": [public(row, "id", "template", "template_version", "fields") for row in rows[:50]], "has_more": len(rows) > 50}

    async def committed(self, stream_id, offset):
        await self.require(QUALITY_RUN)
        await QualityRuleRegistry(self.db, self.tenant_id, self.user_id).stream(stream_id)
        query = select(Batch).where(
            Batch.tenant_id == self.tenant_id, Batch.stream_id == stream_id, Batch.disposition == "committed",
        ).order_by(Batch.id.desc())
        rows = list(await self.db.scalars(query.offset(offset).limit(51)))
        return {"items": [public(row, "id", "source_count", "finalized_at") for row in rows[:50]], "has_more": len(rows) > 50}

    def rows(self, batch_id):
        return select(QualityRun).where(QualityRun.tenant_id == self.tenant_id, QualityRun.batch_id == batch_id)

    async def batch(self, batch_id, *, lock=False):
        query = (
            select(Batch, Run, Stream)
            .join(Run, (Run.id == Batch.run_id) & (Run.tenant_id == Batch.tenant_id))
            .join(Stream, (Stream.id == Batch.stream_id) & (Stream.tenant_id == Batch.tenant_id))
            .where(Batch.tenant_id == self.tenant_id, Batch.id == batch_id)
        )
        if lock:
            # The stream also serializes rule-version checks across its batches.
            query = query.with_for_update(of=Stream)
        result = (await self.db.execute(query)).one_or_none()
        if result is None:
            raise HTTPException(404, "本医院没有该采集批次")
        return result

    async def list(self, batch_id, offset):
        await self.require(QUALITY_RUN)
        await self.batch(batch_id)
        query = self.rows(batch_id).options(defer(QualityRun.findings)).add_columns(cast(QualityRun.findings, String) != "null")
        items = (await self.db.execute(query.order_by(QualityRun.id.desc()).offset(offset).limit(51))).all()
        return {"items": [describe(row, bool(available)) for row, available in items[:50]], "has_more": len(items) > 50}

    async def record(self, batch_id, quality_id):
        await self.require(QUALITY_RUN)
        row = await self.db.scalar(self.rows(batch_id).where(QualityRun.id == quality_id))
        if row is None:
            raise HTTPException(404, "本医院没有该质控运行")
        return row

    async def findings(self, batch_id, quality_id, rule_id, offset):
        await self.require(QUALITY_FINDINGS)
        row = await self.record(batch_id, quality_id)
        result = next((result for result in row.results if result["id"] == rule_id), None)
        if result is None:
            raise HTTPException(404, "该质控运行没有对应规则结果")
        if row.findings is None:
            raise HTTPException(409, "本次质控未生成逐行异常，可重新执行质控")
        mask = base64.b64decode(row.findings["masks"][rule_id])
        items = []
        for index in islice(positions(mask), offset, offset + 51):
            changed_at, event_id = row.findings["locators"][str(index)]
            identity = [self.tenant_id, batch_id, row.rules_hash, rule_id, changed_at, event_id]
            items.append(
                {
                    "finding_ref": hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest(),
                    "batch_id": batch_id,
                    "quality_id": quality_id,
                    "rule_id": rule_id,
                    "rules_version": row.rules_version,
                    "changed_at": changed_at,
                    "event_id": event_id,
                }
            )
        self.audit("integration.quality.findings_view", row.id, batch_id=batch_id, rule_id=rule_id, offset=offset)
        return {"items": items[:50], "has_more": len(items) > 50, "total": result["unexpected_count"]}


async def read_bound_snapshot(config, run, stream, *, fields, expected_hash, max_rows):
    if run.status != "succeeded" or not expected_hash or run.row_count is None:
        raise QualityError("snapshot_evidence_unavailable")
    if run.row_count > max_rows:
        raise QualityError("snapshot_row_limit")
    key = (run.tenant_id, stream.interface_id, stream.template, stream.template_version, stream.source_revision)
    binding = next(
        (item for item in config.bindings if (item.tenant_id, item.interface_id, item.template, item.version, item.source_revision) == key),
        None,
    )
    if binding is None or CollectionExecution.binding_hash(binding) != run.binding_hash or config.engine_ref != run.engine_ref:
        raise QualityError("original_staging_binding_unavailable")
    if fields - set(run.request["fields"]) or set(run.request["fields"]) - set(binding.columns) or not binding.watermark:
        raise QualityError("snapshot_fields_unavailable")
    snapshot = await quality_snapshot(binding, run, fields=fields)
    if snapshot.digest != expected_hash or len(snapshot.rows) != run.row_count:
        raise QualityError("snapshot_digest_mismatch")
    return snapshot


class QualityExecution:
    def __init__(self, db, tenant_id, user_id, collector, profiles, adapter):
        self.runs = QualityRuns(db, tenant_id, user_id)
        self.collector = collector
        self.profiles = profiles
        self.adapter: QualityAdapter = adapter

    async def resolve(self, batch, run, stream):
        if batch.disposition != "committed" or run.status != "succeeded" or run.row_count is None:
            raise HTTPException(409, "采集批次尚未提交")
        key = (self.runs.tenant_id, stream.interface_id, stream.template, stream.template_version, stream.source_revision)
        registry = QualityRuleRegistry(self.runs.db, self.runs.tenant_id, self.runs.user_id)
        active = await registry.active(stream.id)
        profile = QualityProfile.model_validate(active.profile) if active else None
        if profile is None and self.profiles is not None:
            profile = next((profile for profile in self.profiles.profiles if profile.binding_key() == key), None)
        if profile is None:
            raise HTTPException(409, "采集批次未配置现行质控规则")
        binding = next((binding for binding in self.collector.bindings if (binding.tenant_id, binding.interface_id, binding.template, binding.version, binding.source_revision) == key), None)
        if binding is None or CollectionExecution.binding_hash(binding) != run.binding_hash or self.collector.engine_ref != run.engine_ref:
            raise HTTPException(409, "采集模板或暂存配置与原批次不一致")
        if {rule.field for rule in profile.rules} - set(run.request["fields"]):
            raise HTTPException(409, "质控规则引用了未采集字段")
        return binding, profile

    @staticmethod
    def checked_results(rules, report, locators, row_count):
        if [item.id for item in report.results] != [rule.id for rule in rules]:
            raise QualityError("quality_engine_invalid_result")
        if len(locators) != row_count:
            raise QualityError("quality_snapshot_invalid")
        results, masks, failing = [], {}, {}
        for rule, item in zip(rules, report.results, strict=True):
            if item.element_count != row_count or item.unexpected_count > row_count:
                raise QualityError("quality_engine_invalid_result")
            try:
                mask = base64.b64decode(item.failure_mask, validate=True)
            except (ValueError, binascii.Error):
                raise QualityError("quality_engine_invalid_result") from None
            if len(mask) != (row_count + 7) // 8 or (row_count % 8 and mask[-1] >> (row_count % 8)) or sum(value.bit_count() for value in mask) != item.unexpected_count:
                raise QualityError("quality_engine_invalid_result")
            masks[rule.id] = item.failure_mask
            failing.update((str(index), locators[index]) for index in positions(mask))
            results.append(
                dict(
                    item.model_dump(exclude={"failure_mask"}),
                    max_unexpected=rule.max_unexpected,
                    passed=item.unexpected_count <= rule.max_unexpected,
                )
            )
        return results, {"masks": masks, "locators": failing}

    async def submit(self, batch_id, data):
        service = self.runs
        await service.require(QUALITY_RUN)
        batch, run, stream = await service.batch(batch_id, lock=True)
        existing = await service.db.scalar(service.rows(batch_id).where(QualityRun.request_key == data.request_key))
        if existing is not None:
            if existing.rules_version != data.rules_version:
                raise HTTPException(409, "请求编号已用于其他规则版本")
            return describe(existing)
        binding, profile = await self.resolve(batch, run, stream)
        if data.rules_version != profile.rules_version:
            raise HTTPException(409, "请求规则版本与现行配置不一致")
        await QualityRuleRegistry(service.db, service.tenant_id, service.user_id).check_version(stream.id, profile.rules_version, profile.digest)
        row = QualityRun(
            tenant_id=service.tenant_id,
            batch_id=batch.id,
            request_key=data.request_key,
            rules_version=data.rules_version,
            rules_hash=profile.digest,
            rules_snapshot=profile.model_dump(mode="json"),
            created_by=service.user_id,
            created_at=utcnow(),
            status="error",
            results=[],
        )
        try:
            snapshot = await quality_snapshot(binding, run, profile.rules)
            row.snapshot_hash = snapshot.digest
            report = await self.adapter.evaluate(profile.rules, snapshot.rows)
            row.engine_version = report.version
            row.results, row.findings = self.checked_results(profile.rules, report, snapshot.locators, run.row_count)
            if run.row_count == 0 and not profile.allow_empty:
                row.status, row.diagnostic = "rejected", "quality_empty_snapshot"
            else:
                row.status = "passed" if all(item["passed"] for item in row.results) else "rejected"
        except QualityError as exc:
            row.diagnostic = str(exc)
        service.db.add(row)
        await service.flush()
        service.audit(f"integration.quality.{row.status}", row.id, batch_id=batch.id, rules_version=row.rules_version, rules_hash=row.rules_hash, diagnostic=row.diagnostic)
        return describe(row)

    async def release(self, batch_id, quality_id):
        service = self.runs
        checked = await service.record(batch_id, quality_id)
        if checked.status != "passed":
            raise HTTPException(409, "所选质控运行未通过")
        batch, run, stream = await service.batch(batch_id, lock=True)
        binding, profile = await self.resolve(batch, run, stream)
        if checked.rules_hash != profile.digest:
            raise HTTPException(409, "所选质控运行与现行规则不一致")
        try:
            current = await quality_snapshot(binding, run)
        except QualityError:
            raise HTTPException(409, "暂存快照当前无法确认，禁止放行") from None
        await require_quality_release(service.db, service.tenant_id, batch.id, checked.id, rules_hash=profile.digest, snapshot_hash=current.digest)
        return dict(describe(checked), eligible=True, snapshot_ref=run.snapshot_ref)
