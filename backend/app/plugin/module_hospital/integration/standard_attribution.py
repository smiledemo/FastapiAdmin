"""Attach independently reviewed causes to immutable detail-match findings."""

from datetime import date
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, NonNegativeInt, PositiveInt, model_validator
from sqlalchemy import or_, select

from ..access import utcnow
from ..service import public
from .model import StandardAttribution as Attribution
from .model import StandardGovernanceVersion, StandardReleaseBundle
from .schema import AccessReference, Checksum, Input, Text
from .standard_datasets import snapshot_hash
from .standard_matching import StandardMatching

Category = Literal["source_data", "transformation", "delay", "submission_feedback", "reasonable_caliber"]
RULE_ENGINE = "hospital-detail-attribution-v1"
FIELDS = (
    "id",
    "run_id",
    "run_sha256",
    "finding_nos",
    "category",
    "evidence_ref",
    "reason",
    "assessment",
    "applies_from",
    "applies_until",
    "status",
    "revision",
    "created_by",
    "created_at",
    "reviewed_by",
    "reviewed_at",
    "review_note",
)
RULES = {
    "field_difference": ("compare_source_mapping_and_receipt", ("source_data", "transformation", "submission_feedback", "reasonable_caliber")),
    "key_conflict": ("check_original_and_mapped_keys", ("source_data", "transformation", "submission_feedback")),
    "unmatchable": ("verify_key_and_grain", ("source_data", "transformation", "submission_feedback")),
    "split_candidate": ("review_group_relationship", ("transformation", "reasonable_caliber")),
    "merge_candidate": ("review_group_relationship", ("transformation", "reasonable_caliber")),
    "hospital_only": ("check_cutoff_and_submission_scope", ("source_data", "delay", "submission_feedback", "reasonable_caliber")),
    "province_only": ("check_cutoff_and_submission_scope", ("source_data", "delay", "submission_feedback", "reasonable_caliber")),
}
EXPLAINABLE = {"field_difference", "hospital_only", "province_only", "split_candidate", "merge_candidate"}


class AttributionInput(Input):
    run_sha256: Checksum
    finding_nos: list[PositiveInt] = Field(min_length=1, max_length=50)
    category: Category
    evidence_ref: AccessReference
    reason: Text
    applies_from: date | None = None
    applies_until: date | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if len(set(self.finding_nos)) != len(self.finding_nos):
            raise ValueError("差异编号不得重复")
        if self.category == "reasonable_caliber":
            if self.applies_from is None or (self.applies_until and self.applies_until < self.applies_from):
                raise ValueError("合理口径说明须登记有效的适用期间")
        elif self.applies_from is not None or self.applies_until is not None:
            raise ValueError("适用期间用于合理口径说明")
        self.finding_nos.sort()
        return self


class AttributionDecision(Input):
    action: Literal["confirm", "return"]
    revision: NonNegativeInt
    note: Text


def suggestion(finding):
    next_step, categories = RULES[finding["kind"]]
    verified = []
    if finding["kind"] == "key_conflict":
        verified.append("duplicate_primary_key")
    if finding["diagnostic"] == "invalid_primary_key":
        verified.append("invalid_primary_key")
    if finding["field_error_count"]:
        verified.append("field_validation_failed")
    if finding["kind"] in ("hospital_only", "province_only"):
        verified.append("single_side_record")
    return {"engine": RULE_ENGINE, "verified_observations": verified, "candidate_categories": list(categories), "next_step": next_step}


def evidence_scope(submission, run):
    alignment = run.parameters["alignment"]
    scope = {key: alignment[key] for key in ("organisation_ref", "table_key", "grain", "bundle_sha256")}
    return dict(scope, channel_ref=submission.channel_ref)


def compatible_explanation(case, finding):
    coverage = case.assessment["explanation_scope"]
    kind = finding["kind"]
    if kind not in coverage["kinds"] or finding["field_error_count"]:
        return False
    if kind != "field_difference":
        return True
    return finding["field_count"] == len(finding["fields"]) and set(finding["fields"]) <= set(coverage["fields"])


class StandardAttributions(StandardMatching):
    def cases(self, run_id):
        return select(Attribution).where(Attribution.tenant_id == self.tenant_id, Attribution.run_id == run_id)

    async def list_attributions(self, submission_id, run_id, offset):
        _, run = await self.matching_run(submission_id, run_id)
        rows = list(await self.db.scalars(self.cases(run.id).order_by(Attribution.id.desc()).offset(offset).limit(51)))
        return {
            "items": [dict(public(row, *FIELDS), can_decide=row.status == "pending" and row.created_by != self.user_id) for row in rows[:50]],
            "has_more": len(rows) > 50,
        }

    async def hints(self, submission_id, run_id, offset):
        submission, run = await self.matching_run(submission_id, run_id)
        items = [(index, item) for index, item in enumerate(run.findings, 1) if item["kind"] != "matched"]
        active = await self.db.execute(self.cases(run.id).with_only_columns(Attribution.id, Attribution.finding_nos).where(Attribution.status.in_(("pending", "confirmed"))))
        assigned = {number: case_id for case_id, numbers in active for number in numbers}
        scope = evidence_scope(submission, run)
        day = date.fromisoformat(run.parameters["alignment"]["business_on"])
        explanations = list(
            await self.db.scalars(
                select(Attribution)
                .where(
                    Attribution.tenant_id == self.tenant_id,
                    Attribution.run_id != run.id,
                    Attribution.scope_sha256 == snapshot_hash(scope),
                    Attribution.category == "reasonable_caliber",
                    Attribution.status == "confirmed",
                    Attribution.applies_from <= day,
                    or_(Attribution.applies_until.is_(None), day <= Attribution.applies_until),
                )
                .order_by(Attribution.id.desc())
                .limit(50)
            )
        )
        rows = []
        for index, finding in items[offset : offset + 50]:
            notes = [public(case, "id", "evidence_ref", "reason", "applies_from", "applies_until") for case in explanations if compatible_explanation(case, finding)]
            rows.append(dict(finding, finding_no=index, rule=suggestion(finding), explanations=notes[:5], active_attribution_id=assigned.get(index)))
        return {"items": rows, "has_more": len(items) > offset + 50, "run_sha256": run.sha256}

    async def linked_metrics(self, submission, selected):
        source = submission.warehouse_snapshot
        bundle = await self.db.scalar((await self.visible()).where(StandardReleaseBundle.id == source["bundle_id"]))
        if bundle is None or bundle.sha256 != source["bundle_sha256"] or snapshot_hash(bundle.snapshot) != bundle.sha256:
            raise HTTPException(409, "冻结组合无法核验")
        pins = {pin["id"]: pin["sha256"] for pin in bundle.snapshot["caliber"]}
        versions = list(
            await self.db.scalars(
                select(StandardGovernanceVersion).where(
                    StandardGovernanceVersion.tenant_id == self.tenant_id,
                    StandardGovernanceVersion.kind == "caliber",
                    StandardGovernanceVersion.id.in_(pins),
                )
            )
        )
        if len(versions) != len(pins) or any(version.sha256 != pins[version.id] or snapshot_hash(version.snapshot) != version.sha256 for version in versions):
            raise HTTPException(409, "冻结口径无法核验")
        complete_fields = all(item["kind"] == "field_difference" and item["field_count"] == len(item["fields"]) for item in selected)
        fields = {field for item in selected for field in item["fields"]}
        return [
            public(version, "metric_definition_id", "metric_version_id")
            for version in sorted(versions, key=lambda item: item.id)
            if any(binding["table_key"] == source["table_key"] and (not complete_fields or binding["field"] in fields) for binding in version.snapshot["definition"]["bindings"])
        ]

    async def create_attribution(self, submission_id, run_id, data, key):
        submission, run = await self.matching_run(submission_id, run_id, lock=True)
        if run.sha256 != data.run_sha256:
            raise HTTPException(409, "明细匹配摘要不一致")
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        query = self.cases(run.id)
        existing = await self.db.scalar(query.where(Attribution.created_by == self.user_id, Attribution.request_key == key))
        if existing:
            if existing.request_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他差异归因")
            return public(existing, *FIELDS)
        if max(data.finding_nos) > len(run.findings):
            raise HTTPException(422, "差异编号不属于本次匹配")
        selected = [run.findings[index - 1] for index in data.finding_nos]
        if any(item["kind"] == "matched" for item in selected):
            raise HTTPException(422, "一致行对无需归因")
        active = await self.db.scalars(query.with_only_columns(Attribution.finding_nos).where(Attribution.status.in_(("pending", "confirmed"))))
        if any(set(data.finding_nos).intersection(numbers) for numbers in active):
            raise HTTPException(409, "部分差异已有待审核或已确认的归因")
        scope = evidence_scope(submission, run)
        assessment = {
            "scope": scope,
            "rules": [dict(suggestion(item), finding_no=index) for index, item in zip(data.finding_nos, selected, strict=True)],
        }
        if data.category == "reasonable_caliber":
            day = date.fromisoformat(run.parameters["alignment"]["business_on"])
            if not data.applies_from <= day or (data.applies_until and day > data.applies_until):
                raise HTTPException(422, "说明适用期须覆盖本次核对日期")
            if any(item["kind"] not in EXPLAINABLE or item["field_error_count"] or item["field_count"] > len(item["fields"]) for item in selected):
                raise HTTPException(422, "含主键异常、字段校验错误或字段范围不完整的差异须另行核对")
            assessment["explanation_scope"] = {
                "kinds": sorted({item["kind"] for item in selected}),
                "fields": sorted({field for item in selected for field in item["fields"]}),
            }
        assessment["affected_metric_versions"] = await self.linked_metrics(submission, selected)
        row = Attribution(
            tenant_id=self.tenant_id,
            run_id=run.id,
            run_sha256=run.sha256,
            scope_sha256=snapshot_hash(scope),
            finding_nos=data.finding_nos,
            category=data.category,
            evidence_ref=data.evidence_ref,
            reason=data.reason,
            assessment=assessment,
            applies_from=data.applies_from,
            applies_until=data.applies_until,
            status="pending",
            revision=0,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_hash=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.audit("integration.standard.attribution_submit", row.id, run_id=run.id, category=row.category)
        return public(row, *FIELDS)

    async def decide(self, submission_id, run_id, case_id, data, key):
        _, run = await self.matching_run(submission_id, run_id)
        row = await self.db.scalar(self.cases(run.id).where(Attribution.id == case_id).with_for_update())
        if row is None:
            raise HTTPException(404, "没有可查阅的归因记录")
        if row.created_by == self.user_id:
            raise HTTPException(403, "归因登记人须回避审核")
        fingerprint = snapshot_hash(data.model_dump(mode="json"))
        if row.reviewed_by == self.user_id and row.review_key == key:
            if row.review_hash != fingerprint:
                raise HTTPException(409, "该幂等键已用于其他审核操作")
            return public(row, *FIELDS)
        if row.status != "pending" or row.revision != data.revision or row.run_sha256 != run.sha256:
            raise HTTPException(409, "归因状态、修订或来源已变化")
        row.status = "confirmed" if data.action == "confirm" else "returned"
        row.revision += 1
        row.reviewed_by = self.user_id
        row.reviewed_at = utcnow()
        row.review_note = data.note
        row.review_key = key
        row.review_hash = fingerprint
        await self.flush()
        self.audit("integration.standard.attribution_review", row.id, status=row.status, run_id=run.id)
        return public(row, *FIELDS)
