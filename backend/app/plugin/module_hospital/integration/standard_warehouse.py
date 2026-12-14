"""Materialize a standard batch from an independently verified source snapshot."""

import asyncio
import base64
import json
import platform
from collections import Counter
from datetime import date
from itertools import islice

from fastapi import HTTPException
from pydantic import PositiveInt
from sqlalchemy import select
from sqlalchemy.orm import defer

from app.config.setting import settings

from ..access import COLLECTOR_RUN, INVENTORY_EDIT, QUALITY_FINDINGS, QUALITY_RUN, utcnow
from ..service import public
from .collector_adapter import CollectorError, load_config
from .model import StandardExecutionPin, StandardReleaseBundle
from .model import StandardWarehouseBatch as Batch
from .model import StandardWarehouseRow as Row
from .quality_adapter import ENGINE_VERSION, GXCoreAdapter, QualityError, Rule
from .quality_service import QualityExecution, QualityRuns, positions, read_bound_snapshot
from .schema import AccessReference, Input
from .standard_datasets import snapshot_hash
from .standard_effective import PinInput, StandardEffective
from .standard_mapping import convert_rows

MAX_ROWS = 1000
MAX_FINDINGS = 200
ENGINE = "hospital-standard-warehouse-v1"
FIELDS = (
    "id",
    "pin_id",
    "bundle_id",
    "bundle_sha256",
    "mapping_id",
    "mapping_sha256",
    "collection_batch_id",
    "source_quality_id",
    "source_sha256",
    "table_key",
    "business_on",
    "status",
    "source_count",
    "row_count",
    "output_sha256",
    "evidence",
    "created_at",
)
SUMMARY_FIELDS = tuple(field for field in FIELDS if field != "evidence")


class SourceInput(Input):
    collection_batch_id: PositiveInt
    quality_id: PositiveInt


class PrepareWarehouse(SourceInput):
    dataset_id: PositiveInt
    scope_code: AccessReference
    effective_id: PositiveInt
    business_on: date


class LoadWarehouse(SourceInput):
    pin_id: PositiveInt
    mapping_id: PositiveInt


def source_reference(batch_id):
    return f"collection-batch.{batch_id}"


def target_checks(quality_versions, table_key, target_fields):
    fields = {field["key"]: field for field in target_fields}
    used_fields = {}
    checks = []
    for version in sorted(quality_versions, key=lambda item: item.id):
        snapshot = version.snapshot
        selected = [rule for rule in snapshot["definition"]["rules"] if rule["table_key"] == table_key]
        if not selected:
            continue
        if snapshot["engine"] != {"name": "great_expectations", "version": ENGINE_VERSION}:
            raise HTTPException(409, "冻结的目标质控执行版本不可用")
        for rule in selected:
            field_key = rule["field"]
            if field_key not in used_fields:
                used_fields[field_key] = f"f{len(used_fields)}"
            alias = used_fields[field_key]
            native = Rule.model_validate({key: value for key, value in rule.items() if key != "table_key"} | {"id": f"r{len(checks)}", "field": alias})
            checks.append((native, version, rule["id"], field_key))
    if not checks:
        raise HTTPException(409, "选定目标表没有冻结的质控规则")
    return checks, {alias: fields[key] for key, alias in used_fields.items()}


def json_value(value, field):
    # Mapping decimals are validated, non-exponent decimal text. GX reads the numeric literal as Decimal.
    if value is not None and field["data_type"] == "decimal":
        return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def check_payload(values, fields):
    return [("{" + ",".join(f'"{alias}":{json_value(row[field["name"]], field)}' for alias, field in fields.items()) + "}").encode() for row in values]


async def run_target_quality(checks, values, fields, locators):
    results, findings, total = [], [], 0
    adapter = GXCoreAdapter(settings.HOSPITAL_QUALITY_PYTHON)
    payload = check_payload(values, fields)
    async with asyncio.timeout(65):
        for start in range(0, len(checks), 32):
            group = checks[start : start + 32]
            rules = [rule for rule, *_ in group]
            report = await adapter.evaluate(rules, payload) if values else None
            if report:
                summaries, masks = QualityExecution.checked_results(rules, report, locators, len(values))
            for index, (rule, version, original_id, field) in enumerate(group):
                identity = {"quality_version_id": version.id, "quality_sha256": version.sha256, "rule_id": original_id, "field": field}
                if report:
                    summary = {key: value for key, value in summaries[index].items() if key != "id"}
                    total += summary["unexpected_count"]
                    remaining = MAX_FINDINGS - len(findings)
                    for position in islice(positions(base64.b64decode(masks["masks"][rule.id])), remaining):
                        findings.append(dict(identity, row=position + 1, code="target_rule_failed"))
                else:
                    allowed = version.snapshot["definition"]["allow_empty"]
                    summary = {"element_count": 0, "unexpected_count": 0, "max_unexpected": rule.max_unexpected, "passed": allowed}
                    if not allowed:
                        total += 1
                        if len(findings) < MAX_FINDINGS:
                            findings.append(dict(identity, row=None, code="empty_target"))
                results.append(dict(identity, **summary))
    return results, findings, total


def conversion_errors(converted):
    samples = []
    counts = Counter()
    for item in converted:
        errors = item["errors"]
        counts.update((error["field"], error["code"]) for error in errors)
        samples.extend(dict(error, row=item["row"]) for error in errors[: MAX_FINDINGS - len(samples)])
    groups = [
        {"field": field, "code": code, "count": count}
        for (field, code), count in sorted(counts.items(), key=lambda item: (-item[1], item[0][0] or "", item[0][1]))
    ]
    return samples, counts.total(), groups


def describe_batch(batch):
    data = public(batch, *FIELDS)
    data["evidence"] = {key: value for key, value in data["evidence"].items() if key != "conversion_groups"}
    return data


class StandardWarehouse(StandardEffective):
    async def require_writer(self):
        for action in (COLLECTOR_RUN, QUALITY_RUN, INVENTORY_EDIT):
            await self.require(action)

    async def source(self, data):
        service = QualityRuns(self.db, self.tenant_id, self.user_id)
        quality = await service.record(data.collection_batch_id, data.quality_id)
        batch, run, stream = await service.batch(data.collection_batch_id)
        if (
            quality.status != "passed"
            or quality.engine_version != ENGINE_VERSION
            or not quality.snapshot_hash
            or batch.disposition != "committed"
            or run.status != "succeeded"
            or run.row_count is None
        ):
            raise HTTPException(409, "须使用已提交且具有通过记录的采集快照")
        return quality, run, stream

    async def prepare(self, data, key):
        await self.require_writer()
        quality, _, _ = await self.source(data)
        request = PinInput(
            effective_id=data.effective_id,
            business_on=data.business_on,
            purpose="conversion",
            input_ref=source_reference(data.collection_batch_id),
            input_sha256=quality.snapshot_hash,
        )
        return await self.pin(data.dataset_id, data.scope_code, request, "warehouse:" + snapshot_hash(key))

    async def warehouse_query(self):
        await self.require(QUALITY_RUN)
        await self.require_release_view()
        visible = (await self.visible()).with_only_columns(StandardReleaseBundle.id)
        return select(Batch).where(Batch.tenant_id == self.tenant_id, Batch.bundle_id.in_(visible))

    async def warehouse_list(self, offset):
        query = (await self.warehouse_query()).options(defer(Batch.findings), defer(Batch.evidence))
        rows = list(await self.db.scalars(query.order_by(Batch.id.desc()).offset(offset).limit(51)))
        editable = await self.can_manage(INVENTORY_EDIT) and await self.can_manage(COLLECTOR_RUN)
        return {
            "items": [public(row, *SUMMARY_FIELDS) for row in rows[:50]],
            "has_more": len(rows) > 50,
            "can_write": editable,
            "can_findings": await self.can_manage(QUALITY_FINDINGS),
        }

    async def warehouse_record(self, batch_id, *, findings=False):
        query = await self.warehouse_query()
        if not findings:
            query = query.options(defer(Batch.findings))
        row = await self.db.scalar(query.where(Batch.id == batch_id))
        if row is None:
            raise HTTPException(404, "没有可查阅的省标中间库批次")
        return row

    async def warehouse_detail(self, batch_id):
        return describe_batch(await self.warehouse_record(batch_id))

    async def warehouse_findings(self, batch_id, offset):
        await self.require(QUALITY_FINDINGS)
        row = await self.warehouse_record(batch_id, findings=True)
        return {
            "items": row.findings[offset : offset + 50],
            "has_more": offset + 50 < len(row.findings),
            "total": row.evidence["findings_total"],
            "truncated": len(row.findings) < row.evidence["findings_total"],
            "conversion_groups": row.evidence.get("conversion_groups"),
        }

    async def submit(self, data, key):
        await self.require_writer()
        pin = await self.db.scalar(
            select(StandardExecutionPin)
            .where(StandardExecutionPin.tenant_id == self.tenant_id, StandardExecutionPin.id == data.pin_id, StandardExecutionPin.actor_id == self.user_id)
            .with_for_update()
        )
        if pin is None:
            raise HTTPException(404, "没有可用于入库的执行绑定")
        bundle = await self.record(pin.bundle_id)
        if pin.purpose != "conversion" or pin.input_ref != source_reference(data.collection_batch_id):
            raise HTTPException(409, "执行绑定用途或采集批次与入库请求不一致")
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        query = select(Batch).where(Batch.tenant_id == self.tenant_id)
        existing = await self.db.scalar(query.options(defer(Batch.findings)).where(Batch.created_by == self.user_id, Batch.request_key == key))
        if existing:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他入库请求")
            return describe_batch(existing)
        if await self.db.scalar(query.with_only_columns(Batch.id).where(Batch.pin_id == pin.id, Batch.mapping_id == data.mapping_id)):
            raise HTTPException(409, "该绑定和映射已有入库记录，请查询原批次")
        quality, run, stream = await self.source(data)
        if quality.snapshot_hash != pin.input_sha256:
            raise HTTPException(409, "源质控摘要与执行绑定不一致")
        if bundle.sha256 != pin.bundle_sha256 or snapshot_hash(bundle.snapshot) != pin.bundle_sha256:
            raise HTTPException(409, "执行组合摘要无法核验")
        components, missing = await self.components(bundle)
        if missing:
            raise HTTPException(409, "执行组合缺少可核验的冻结组件")
        mapping = next((item for item in components["mappings"] if item.id == data.mapping_id), None)
        if mapping is None or (mapping.source_id, mapping.source_revision) != (stream.interface_id, stream.source_revision):
            raise HTTPException(409, "映射版本须属于固定组合并匹配采集接口修订")
        return await self.materialize(data, key, fingerprint, pin, mapping, quality, run, stream, components)

    async def materialize(self, data, key, fingerprint, pin, mapping, quality, run, stream, components):
        output, evidence, findings, source_count = await self.calculate(pin, mapping, quality, run, stream, components)
        ready = bool(evidence["target_quality"]) and all(item["passed"] for item in evidence["target_quality"])
        batch = Batch(
            tenant_id=self.tenant_id,
            pin_id=pin.id,
            bundle_id=pin.bundle_id,
            bundle_sha256=pin.bundle_sha256,
            mapping_id=mapping.id,
            mapping_sha256=mapping.sha256,
            collection_batch_id=data.collection_batch_id,
            source_quality_id=quality.id,
            source_sha256=quality.snapshot_hash,
            table_key=mapping.snapshot["target_table"]["key"],
            business_on=pin.business_on,
            status="ready" if ready else "rejected",
            source_count=source_count,
            row_count=len(output),
            output_sha256=snapshot_hash(output) if ready else None,
            evidence=evidence,
            findings=findings,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_hash=fingerprint,
        )
        self.db.add(batch)
        await self.flush()
        self.db.add_all(Row(tenant_id=self.tenant_id, batch_id=batch.id, **item, sha256=snapshot_hash(item)) for item in output)
        await self.flush()
        self.audit("integration.standard.warehouse_load", batch.id, bundle_id=batch.bundle_id, status=batch.status, sha256=batch.output_sha256)
        return describe_batch(batch)

    @staticmethod
    async def calculate(pin, mapping, quality, run, stream, components):
        target = mapping.snapshot["target_table"]
        if not target["primary_key"]:
            raise HTTPException(409, "目标表须登记稳定主键方可入库")
        checks, fields = target_checks(components["quality"], target["key"], target["fields"])
        required = {field for rule in mapping.snapshot["definition"]["rules"] for field in rule["sources"]}
        try:
            config = load_config(settings.HOSPITAL_COLLECTOR_CONFIG_FILE)
        except CollectorError:
            raise HTTPException(503, "原采集暂存配置不可用") from None
        try:
            snapshot = await read_bound_snapshot(config, run, stream, fields=required, expected_hash=quality.snapshot_hash, max_rows=MAX_ROWS)
        except QualityError as exc:
            raise HTTPException(409, f"源快照无法核验（{exc}）") from None
        if len(snapshot.locators) != len(snapshot.rows):
            raise HTTPException(409, "源快照缺少完整行定位信息")
        codes = {row.id: (row.snapshot["definition"], {entry["code"]: entry for entry in row.snapshot["definition"]["entries"]}) for row in components["code_sets"]}
        source_rows = [json.loads(row, parse_float=str) for row in snapshot.rows]
        converted = convert_rows(mapping.snapshot, codes, source_rows, pin.business_on.isoformat())
        findings, total, groups = conversion_errors(converted)
        values = [item["data"] for item in converted]
        results = []
        if not total:
            try:
                results, findings, total = await run_target_quality(checks, values, fields, snapshot.locators)
            except (QualityError, TimeoutError):
                raise HTTPException(503, "冻结目标质控暂不可执行，请使用原请求重试") from None
        ready = bool(results) and all(item["passed"] for item in results)
        output = [{"ordinal": index + 1, "source_locator": list(locator), "values": row} for index, (row, locator) in enumerate(zip(values, snapshot.locators, strict=True))] if ready else []
        evidence = {
            "boundary": "hospital_intermediate",
            "engine": ENGINE,
            "python": platform.python_version(),
            "source_run_id": run.id,
            "source_rules_sha256": quality.rules_hash,
            "source_engine": run.engine_ref,
            "target_quality_engine": ENGINE_VERSION,
            "target_quality": results,
            "findings_total": total,
            "conversion_rejected": sum(item["data"] is None for item in converted),
        }
        if groups:
            evidence["conversion_groups"] = groups
        return output, evidence, findings, len(source_rows)
