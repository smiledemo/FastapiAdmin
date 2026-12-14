"""Match frozen hospital and provincial details without publishing identifier values."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from itertools import islice
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import ConfigDict, Field, NonNegativeInt, PositiveInt, RootModel
from sqlalchemy import select
from sqlalchemy.orm import undefer

from ..access import SUBMISSION_REVIEW, utcnow
from ..service import public
from .model import StandardMatchRun as Run
from .model import StandardReleaseBundle, StandardWarehouseBatch
from .model import StandardSubmissionEvent as Event
from .schema import AccessReference, Checksum, Input, Text
from .standard_codesets import code_reason
from .standard_datasets import snapshot_hash
from .standard_impact import StandardImpact
from .standard_mapping import CODE_ERRORS, Scalar, blank, condition_status, typed_value
from .standard_submission import StandardSubmissions, warehouse_snapshot

MAX_ROWS = 1000
MAX_DETAILS = 4 * 1024 * 1024
ENGINE = "hospital-province-detail-v1"
FIELDS = ("id", "submission_id", "receipt_id", "mode", "parameters", "summary", "sha256", "created_at")
MatchKind = Literal["matched", "field_difference", "key_conflict", "split_candidate", "merge_candidate", "unmatchable", "hospital_only", "province_only"]


class WarehouseOnly(Input):
    mode: Literal["warehouse_only"]
    reason: Text


class ProvinceDetail(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False, allow_inf_nan=False)

    mode: Literal["province_detail"]
    reason: Text
    receipt_id: PositiveInt
    receipt_sha256: Checksum
    source_ref: AccessReference
    organisation_ref: AccessReference
    business_on: date
    table_key: AccessReference
    grain: Text
    dispatch_ref: AccessReference
    package_sha256: Checksum
    bundle_sha256: Checksum
    row_count: NonNegativeInt = Field(le=MAX_ROWS)
    group_fields: list[AccessReference] = Field(default_factory=list, max_length=4)
    rows: list[Annotated[dict[AccessReference, Scalar | None], Field(max_length=300)]] = Field(max_length=MAX_ROWS)


class MatchInput(RootModel[Annotated[WarehouseOnly | ProvinceDetail, Field(discriminator="mode")]]):
    pass


@dataclass(frozen=True)
class Record:
    ordinal: int
    values: dict
    errors: dict


def normalized_records(records, fields, code_sets, day):
    # Historical match runs used field-level validation. Grouped definitions are new versions.
    conditions = {
        field["key"]: [[(clause["field"], clause.get("operator", "in"), set(clause["values"]))
                        for clause in group] for group in condition["any_of"]]
        for field in fields if (condition := field.get("required_when")) and "any_of" in condition
    }
    for ordinal, row in records:
        values, errors = {}, {}
        for field in fields:
            key = field["key"]
            try:
                value = typed_value(row.get(key), field)
                codes = code_sets.get(field.get("code_set_version_id"))
                if codes and value is not None:
                    definition, entries = codes
                    state = code_reason(definition, entries.get(str(value)), day)
                    if state != "valid":
                        raise ValueError(CODE_ERRORS[state])
                if field["data_type"] == "decimal" and value is not None:
                    value = Decimal(value)
                values[key] = value
            except ValueError as exc:
                errors[key] = str(exc)
        for key, groups in conditions.items():
            if key in errors:
                continue
            status = condition_status(groups, values)
            if status is None:
                errors[key] = "condition_input_missing"
            elif status and blank(values.get(key)):
                errors[key] = "conditional_required"
        yield Record(ordinal, values, errors)


def identity(record, fields):
    values = tuple(record.values.get(key) for key in fields)
    return values if all(value is not None and value != "" for value in values) else None


def index_records(records, fields):
    indexed, invalid = defaultdict(list), []
    for record in records:
        key = identity(record, fields)
        if key is None:
            invalid.append(record)
        else:
            indexed[key].append(record)
    return indexed, invalid


class MatchResult:
    def __init__(self):
        self.findings = []
        self.groups = Counter()
        self.hospital = Counter()
        self.province = Counter()

    def add(self, kind, left, right, *, fields=(), diagnostic=None):
        self.groups[kind] += 1
        self.hospital[kind] += len(left)
        self.province[kind] += len(right)
        field_errors = (
            {"side": side, "row": row.ordinal, "field": field, "code": code} for side, rows in (("hospital", left), ("province", right)) for row in rows for field, code in row.errors.items()
        )
        self.findings.append(
            {
                "kind": kind,
                "hospital_rows": [row.ordinal for row in left],
                "province_rows": [row.ordinal for row in right],
                "hospital_count": len(left),
                "province_count": len(right),
                "fields": list(fields[:32]),
                "field_count": len(fields),
                "diagnostic": diagnostic,
                "field_errors": list(islice(field_errors, 32)),
                "field_error_count": sum(len(row.errors) for row in (*left, *right)),
            }
        )

    def totals(self):
        return {
            "groups": dict(self.groups),
            "hospital_by_kind": dict(self.hospital),
            "province_by_kind": dict(self.province),
            "finding_count": len(self.findings) - self.groups["matched"],
        }


def match_records(hospital, province, primary, group_fields):
    result = MatchResult()
    left, invalid_left = index_records(hospital, primary)
    right, invalid_right = index_records(province, primary)
    for side, invalid in (("hospital", invalid_left), ("province", invalid_right)):
        for row in invalid:
            result.add("unmatchable", [row] if side == "hospital" else [], [row] if side == "province" else [], diagnostic="invalid_primary_key")
    only_left, only_right = [], []
    for key in dict.fromkeys((*left, *right)):
        before, after = left.get(key, []), right.get(key, [])
        if len(before) > 1 or len(after) > 1:
            result.add("key_conflict", before, after)
        elif before and after:
            earlier, later = before[0], after[0]
            changed = sorted({name for name in earlier.values.keys() | later.values.keys() if earlier.values.get(name) != later.values.get(name)} | earlier.errors.keys() | later.errors.keys())
            result.add("field_difference" if changed else "matched", before, after, fields=changed)
        else:
            only_left.extend(before)
            only_right.extend(after)

    if group_fields:
        left_groups, invalid_left = index_records(only_left, group_fields)
        right_groups, invalid_right = index_records(only_right, group_fields)
        only_left, only_right = invalid_left, invalid_right
        for key in dict.fromkeys((*left_groups, *right_groups)):
            before, after = left_groups.get(key, []), right_groups.get(key, [])
            if not before or not after:
                only_left.extend(before)
                only_right.extend(after)
                continue
            kind = "unmatchable"
            if len(before) == 1 and len(after) > 1:
                kind = "split_candidate"
            elif len(after) == 1 and len(before) > 1:
                kind = "merge_candidate"
            result.add(kind, before, after, diagnostic="group_candidate")
    for row in only_left:
        result.add("hospital_only", [row], [])
    for row in only_right:
        result.add("province_only", [], [row])
    return result


class StandardMatching(StandardSubmissions):
    def matches(self, submission_id):
        return select(Run).where(Run.tenant_id == self.tenant_id, Run.submission_id == submission_id)

    async def comparison_source(self, submission):
        source = await self.scoped(StandardWarehouseBatch, submission.warehouse_id)
        if source.status != "ready" or warehouse_snapshot(source) != submission.warehouse_snapshot:
            raise HTTPException(409, "原报送关联的中间库快照无法核验")
        bundle = await self.db.scalar((await self.visible()).where(StandardReleaseBundle.id == source.bundle_id))
        if bundle is None or bundle.sha256 != source.bundle_sha256 or snapshot_hash(bundle.snapshot) != source.bundle_sha256:
            raise HTTPException(409, "原报送组合摘要无法核验")
        service = StandardImpact(self.db, self.tenant_id, self.user_id)
        components, missing = await service.components(bundle)
        if missing:
            raise HTTPException(409, "原报送组合的冻结组件不可用")
        mapping = next((item for item in components["mappings"] if item.id == source.mapping_id and item.sha256 == source.mapping_sha256), None)
        if mapping is None or mapping.table_key != source.table_key:
            raise HTTPException(409, "原报送映射无法核验")
        codes = {item.id: (item.snapshot["definition"], {entry["code"]: entry for entry in item.snapshot["definition"]["entries"]}) for item in components["code_sets"]}
        return source, mapping.snapshot["target_table"], codes

    @staticmethod
    def alignment(submission, source, table):
        return {
            "organisation_ref": submission.organisation_ref,
            "business_on": source.business_on.isoformat(),
            "table_key": source.table_key,
            "grain": table["grain"],
            "dispatch_ref": submission.dispatch_ref,
            "package_sha256": submission.package_sha256,
            "bundle_sha256": source.bundle_sha256,
        }

    async def final_receipt(self, submission, *, verify=False):
        query = self.events(submission.id).where(Event.kind == "final", Event.to_status == "completed")
        if verify:
            query = query.options(undefer(Event.artifact))
        row = await self.db.scalar(query)
        if verify and row and (not row.artifact or sha256(row.artifact).hexdigest() != row.artifact_sha256):
            raise HTTPException(409, "省端最终反馈原件无法核验")
        return row

    async def matching_list(self, submission_id, offset):
        await self.require(SUBMISSION_REVIEW)
        submission = await self.submission(submission_id)
        rows = list(await self.db.scalars(self.matches(submission.id).order_by(Run.id.desc()).offset(offset).limit(51)))
        return {"items": [public(row, *FIELDS) for row in rows[:50]], "has_more": len(rows) > 50}

    async def requirements(self, submission_id):
        await self.require(SUBMISSION_REVIEW)
        submission = await self.submission(submission_id)
        source, table, _ = await self.comparison_source(submission)
        receipt = await self.final_receipt(submission)
        return {
            "alignment": self.alignment(submission, source, table),
            "primary_key": table["primary_key"],
            "fields": [field["key"] for field in table["fields"]],
            "warehouse_rows": source.row_count,
            "receipt": public(receipt, "id", "artifact_sha256") if receipt else None,
        }

    async def compare_details(self, submission, data, source, table, codes, source_rows, parameters):
        receipt = await self.final_receipt(submission, verify=True)
        if receipt is None or (receipt.id, receipt.artifact_sha256) != (data.receipt_id, data.receipt_sha256):
            raise HTTPException(409, "须关联本报送批次已完成的省端最终反馈")
        expected = parameters["alignment"]
        actual = data.model_dump(mode="json", include=set(expected))
        if actual != expected or data.row_count != len(data.rows):
            raise HTTPException(422, "省端明细与原报送范围、版本、批次或声明行数不一致")
        fields = table["fields"]
        keys = {field["key"] for field in fields}
        primary = table["primary_key"]
        groupable = {field["key"] for field in fields if field["data_type"] in ("string", "integer")} - set(primary)
        if len(set(data.group_fields)) != len(data.group_fields) or set(data.group_fields) - groupable:
            raise HTTPException(422, "候选分组须使用不重复的非主键标识字段")
        if not primary or any(set(row) - keys for row in data.rows):
            raise HTTPException(422, "省端明细须使用固定数据集的字段标识及稳定主键定义")
        hospital = ((row.ordinal, {field["key"]: row.values[field["name"]] for field in fields}) for row in source_rows)
        result = match_records(
            normalized_records(hospital, fields, codes, expected["business_on"]),
            normalized_records(enumerate(data.rows, 1), fields, codes, expected["business_on"]),
            primary,
            data.group_fields,
        )
        parameters.update(
            province_detail_sha256=snapshot_hash(data.rows),
            province_source_ref=data.source_ref,
            receipt_sha256=receipt.artifact_sha256,
            group_fields=data.group_fields,
        )
        summary = result.totals()
        summary.update(hospital_rows=source.row_count, province_rows=data.row_count, receipt_reported_rows=receipt.evidence.get("reported_rows"))
        return receipt.id, summary, result.findings

    async def create_match(self, submission_id, data, key, *, replay_of=None):
        await self.require(SUBMISSION_REVIEW)
        submission = await self.submission(submission_id, lock=True)
        request = data.model_dump(mode="json")
        fingerprint = snapshot_hash(request if replay_of is None else {"replay_of": replay_of, **request})
        existing = await self.db.scalar(self.matches(submission.id).where(Run.created_by == self.user_id, Run.request_key == key))
        if existing:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他明细匹配")
            return public(existing, *FIELDS)
        prior = None
        if replay_of is not None:
            _, prior = await self.matching_run(submission.id, replay_of)
            if prior.mode != "province_detail" or not isinstance(data, ProvinceDetail):
                raise HTTPException(422, "复现省端核对须重新导入原省端明细")
            if prior.parameters.get("engine") != ENGINE:
                raise HTTPException(409, "原核对执行版本不可用")
            if (
                prior.receipt_id != data.receipt_id
                or prior.parameters["receipt_sha256"] != data.receipt_sha256
                or prior.parameters["province_detail_sha256"] != snapshot_hash(data.rows)
                or prior.parameters["group_fields"] != data.group_fields
                or prior.parameters["province_source_ref"] != data.source_ref
            ):
                raise HTTPException(422, "明细摘要、分组、来源或回执与原核对不一致")
        source, table, codes = await self.comparison_source(submission)
        source_rows = await self.verify_warehouse(source)
        parameters = {
            "reason": data.reason,
            "alignment": self.alignment(submission, source, table),
            "primary_key": table["primary_key"],
            "warehouse_id": source.id,
            "warehouse_sha256": source.output_sha256,
            "mapping_sha256": source.mapping_sha256,
            "engine": ENGINE,
        }
        if data.mode == "province_detail":
            receipt_id, summary, findings = await self.compare_details(submission, data, source, table, codes, source_rows, parameters)
        else:
            receipt_id, findings = None, []
            summary = {"hospital_rows": source.row_count, "province_rows": None, "finding_count": 0, "limitation": "province_detail_unavailable"}
        if prior is not None:
            inputs = {key: value for key, value in parameters.items() if key != "reason"}
            if any(prior.parameters.get(key) != value for key, value in inputs.items()):
                raise HTTPException(409, "原核对范围、映射或中间库摘要无法核验")
            parameters.update(
                replay_of=prior.id, original_sha256=prior.sha256,
                replay_result="matched" if summary == prior.summary and findings == prior.findings else "different",
            )
        row = Run(
            tenant_id=self.tenant_id,
            submission_id=submission.id,
            receipt_id=receipt_id,
            mode=data.mode,
            parameters=parameters,
            summary=summary,
            findings=findings,
            sha256=snapshot_hash([parameters, summary, findings]),
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_hash=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.standard.detail_match", row.id, submission_id=submission.id, sha256=row.sha256, mode=row.mode)
        return public(row, *FIELDS)

    async def matching_run(self, submission_id, run_id, *, lock=False):
        await self.require(SUBMISSION_REVIEW)
        submission = await self.submission(submission_id)
        query = self.matches(submission.id).options(undefer(Run.findings)).where(Run.id == run_id)
        if lock:
            query = query.with_for_update()
        row = await self.db.scalar(query)
        if row is None:
            raise HTTPException(404, "没有可查询的明细匹配")
        if snapshot_hash([row.parameters, row.summary, row.findings]) != row.sha256:
            raise HTTPException(409, "明细匹配记录摘要无法核验")
        return submission, row

    async def match_findings(self, submission_id, run_id, offset, kind=None):
        _, row = await self.matching_run(submission_id, run_id)
        items = [dict(item, finding_no=index) for index, item in enumerate(row.findings, 1) if item["kind"] == kind or (kind is None and item["kind"] != "matched")]
        return {"items": items[offset : offset + 50], "has_more": len(items) > offset + 50, "summary": row.summary}
