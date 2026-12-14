"""Item submission, departmental review, and independent hospital review."""

import csv
from datetime import date
from decimal import Decimal
from io import StringIO

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import and_, func, select

from ..access import ASSESS_MANAGE, ASSESS_REVIEW_ROUND, utcnow
from ..archive.evidence_model import EvidenceReference
from ..archive.model import ArchiveVersion
from ..metric.formal import FormalMetrics
from ..service import public
from .model import AssessmentRound, MaterialRequirement, RoundItem
from .review_model import AssessmentEvent, AssessmentIssue, AssessmentMetric
from .review_schema import MetricReading
from .service import EDIT, EVIDENCE_KIND, VIEW, AssessmentService

METRIC_COLUMNS = ("code", "value", "unit", "definition", "cutoff")
METRIC_HEADERS = ("指标编码", "数值", "单位", "口径标识", "截止日期")


def parse_metrics(content):
    try:
        reader = csv.reader(StringIO(content.lstrip("\ufeff"), newline=""), strict=True)
        headers = tuple(next(reader, []))
        if headers not in (METRIC_COLUMNS, METRIC_HEADERS):
            raise HTTPException(422, "CSV 表头应为指标编码、数值、单位、口径标识、截止日期")
        rows = []
        for line in reader:
            if not any(cell.strip() for cell in line):
                continue
            if len(line) != len(METRIC_COLUMNS) or len(rows) >= 100:
                raise HTTPException(422, f"CSV 第 {reader.line_num} 行列数错误或超过 100 条")
            try:
                rows.append(MetricReading.model_validate(dict(zip(METRIC_COLUMNS, line, strict=True))))
            except ValidationError as exc:
                raise HTTPException(422, f"CSV 第 {reader.line_num} 行的值、单位、口径或日期无效") from exc
    except csv.Error as exc:
        raise HTTPException(422, "CSV 格式有误") from exc
    if not rows or len({row.code for row in rows}) != len(rows):
        raise HTTPException(422, "CSV 须有至少一条指标，编码不能重复")
    return rows


def reviewer_for(item):
    roles = item.responsibilities or {}
    return roles.get("substitute_id" if roles.get("substitute_active") else "reviewer_id")


def event_view(row):
    return public(row, "id", "revision", "action", "actor_id", "reason", "created_at")


class AssessmentReviewService(AssessmentService):
    def events(self, kind, target_id):
        return select(AssessmentEvent).where(
            AssessmentEvent.tenant_id == self.tenant_id,
            AssessmentEvent.target_kind == kind,
            AssessmentEvent.target_id == target_id,
        )

    async def latest_event(self, kind, target_id, action):
        return await self.db.scalar(self.events(kind, target_id).where(AssessmentEvent.action == action).order_by(AssessmentEvent.revision.desc()).limit(1))

    def log_event(self, kind, row, action, reason, snapshot=None):
        self.db.add(
            AssessmentEvent(
                tenant_id=self.tenant_id,
                target_kind=kind,
                target_id=row.id,
                revision=row.revision,
                action=action,
                actor_id=self.user_id,
                reason=reason,
                snapshot=snapshot or {},
                created_at=utcnow(),
            )
        )
        self.audit("assessment." + kind + "." + action, row.id, revision=row.revision, reason=reason)

    async def item_actions(self, resource, round_row, item):
        if item is None or not item.responsibilities or round_row.status != "preparation":
            return []
        if not await self.authorize(EDIT, resource.id):
            return []
        if item.workflow_state == "draft" and self.user_id == item.responsibilities["primary_id"]:
            return ["submit"]
        if item.workflow_state == "department_review" and self.user_id == reviewer_for(item):
            return ["department_approve", "department_return"]
        return []

    async def item_workflow(self, business_type, project_id, round_id, node_id):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id)
        result = {
            "state": item.workflow_state if item else "draft",
            "revision": item.revision if item else 0,
            "actions": await self.item_actions(resource, round_row, item),
            "history": [],
            "can_fill_metrics": False,
        }
        if item:
            rows = await self.db.scalars(self.events("item", item.id).order_by(AssessmentEvent.revision.desc()).limit(50))
            result["history"] = [event_view(row) for row in rows]
        result["can_fill_metrics"] = round_row.status == "preparation" and (item is None or item.workflow_state == "draft") and await self.can_material_edit(resource, item)
        return result

    async def item_submission(self, business_type, project_id, round_id, node_id, event_id):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id)
        if item is None:
            raise HTTPException(404, "未找到条目提交记录")
        event = await self.db.scalar(self.events("item", item.id).where(AssessmentEvent.id == event_id, AssessmentEvent.action == "submit"))
        if event is None:
            raise HTTPException(404, "未找到条目提交记录")
        snapshot = event.snapshot
        evidence = list(
            await self.db.scalars(
                select(EvidenceReference)
                .where(
                    EvidenceReference.tenant_id == self.tenant_id,
                    EvidenceReference.id.in_(snapshot["evidence_ids"]),
                )
                .order_by(EvidenceReference.id)
            )
        )
        metrics = list(
            await self.db.scalars(
                self.metric_rows(item.id)
                .where(
                    AssessmentMetric.id.in_(snapshot["metric_ids"]),
                )
                .order_by(AssessmentMetric.code)
            )
        )
        sources = await self.source_map(evidence + metrics, resource, round_row.cutoff)
        return dict(
            event_view(event),
            conclusion=snapshot["conclusion"],
            conclusion_note=snapshot["note"],
            evidence=[self.describe(row, sources.get(row.source_version_id), False) for row in evidence],
            metrics=[self.describe_metric(row, sources) for row in metrics],
        )

    def metric_rows(self, item_id):
        return select(AssessmentMetric).where(AssessmentMetric.tenant_id == self.tenant_id, AssessmentMetric.item_id == item_id)

    async def latest_metrics(self, item_id):
        version = self.metric_rows(item_id).with_only_columns(AssessmentMetric.code, func.max(AssessmentMetric.version).label("version")).group_by(AssessmentMetric.code).subquery()
        return list(
            await self.db.scalars(
                self.metric_rows(item_id)
                .join(
                    version,
                    and_(
                        AssessmentMetric.code == version.c.code,
                        AssessmentMetric.version == version.c.version,
                    ),
                )
                .order_by(AssessmentMetric.code)
            )
        )

    async def source_map(self, references, resource=None, cutoff=None):
        archives = [row for row in references if row.source_version_id is not None]
        sources = await self.sources(
            {row.source_version_id for row in archives},
            {row.source_version_id for row in archives if row.location},
        )
        ids = {row.metric_run_id for row in references if isinstance(row, AssessmentMetric) and row.metric_run_id}
        if resource is not None and ids:
            official, _ = await FormalMetrics(self.db, self.tenant_id, self.user_id).readings(resource.classification, cutoff, ids=ids, limit=len(ids))
            sources.update({("run", key): value for key, value in official.items()})
        return sources

    @staticmethod
    def source_visible(row, sources):
        if isinstance(row, AssessmentMetric) and row.metric_run_id:
            return sources.get(("run", row.metric_run_id))
        source = sources.get(row.source_version_id)
        return source if source and (not row.location or source.searchable) else None

    async def require_sources(self, rows, resource=None, cutoff=None):
        sources = await self.source_map(rows, resource, cutoff)
        if any(not self.source_visible(row, sources) for row in rows):
            raise HTTPException(409, "提交中有来源当前不可访问，请核对权限或退回调整")

    def describe_metric(self, row, sources):
        source = self.source_visible(row, sources)
        result = dict(
            public(row, "id", "code", "version", "unit", "definition", "cutoff", "origin", "created_at", "reviewed_by", "reviewed_at"),
            value=format(row.value, "f").rstrip("0").rstrip(".") if source else None,
            source=None,
        )
        if row.metric_run_id:
            result["run_source"] = source
        elif source:
            result["source"] = {"version_id": source.id, "version_no": source.version_no, "title": source.name, "approval_id": row.source_approval_id, "location": row.location}
        return result

    async def list_metrics(self, business_type, project_id, round_id, node_id, offset, history):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id)
        if item is None:
            return {"items": [], "has_more": False}
        if history:
            query = self.metric_rows(item.id).order_by(AssessmentMetric.id.desc()).offset(offset).limit(51)
            rows = list(await self.db.scalars(query))
        else:
            rows = (await self.latest_metrics(item.id))[offset : offset + 51]
        sources = await self.source_map(rows[:50], resource, round_row.cutoff)
        return {"items": [self.describe_metric(row, sources) for row in rows[:50]], "has_more": len(rows) > 50}

    async def official_options(self, business_type, project_id, round_id, node_id, before):
        _, resource, round_row, _, _ = await self.item_context(business_type, project_id, round_id, node_id)
        runs, next_before = await FormalMetrics(self.db, self.tenant_id, self.user_id).readings(resource.classification, round_row.cutoff, before=before)
        return {"items": list(runs.values()), "before": next_before}

    async def link_official(self, business_type, project_id, round_id, node_id, data):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id, EDIT, lock=True, initialize=True)
        if not await self.can_material_edit(resource, item):
            raise HTTPException(403, "当前账号不能关联本条指标")
        self.require_draft(item)
        self.check_revision(item, data.revision)
        options, _ = await FormalMetrics(self.db, self.tenant_id, self.user_id).readings(resource.classification, round_row.cutoff, ids={data.run_id})
        reading = options.get(data.run_id)
        if not reading:
            raise HTTPException(404, "未找到可引用的正式运行")
        latest = {row.code: row.version for row in await self.latest_metrics(item.id)}
        self.db.add(AssessmentMetric(
            tenant_id=self.tenant_id, item_id=item.id, code=reading["code"], version=latest.get(reading["code"], 0) + 1,
            value=Decimal(reading["value"]), unit=reading["unit"], definition=f"口径第 {reading['version_number']} 版",
            cutoff=date.fromisoformat(reading["cutoff"]), origin="run", metric_run_id=data.run_id,
            created_by=self.user_id, created_at=utcnow(),
        ))
        item.revision += 1
        self.audit("assessment.metric.link", item.id, round_id=round_id, run_id=data.run_id)
        return {"revision": item.revision}

    async def write_metrics(self, business_type, project_id, round_id, node_id, data, *, imported=False):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id, EDIT, lock=True, initialize=True)
        if not await self.can_material_edit(resource, item):
            raise HTTPException(403, "当前账号不能填报本条指标")
        self.require_draft(item)
        self.check_revision(item, data.revision)
        readings = parse_metrics(data.csv_text) if imported else [data.reading]
        if any(reading.cutoff > round_row.cutoff for reading in readings):
            raise HTTPException(422, "指标日期不能晚于本轮数据截止日")
        if not await self.source(data.source_version_id, chunk=bool(data.chunk_key)):
            raise HTTPException(404, "未找到可引用的指标来源")
        source_version = await self.scoped(ArchiveVersion, data.source_version_id)
        if source_version.formed_on and source_version.formed_on > round_row.cutoff:
            raise HTTPException(422, "指标来源形成日期晚于本轮截止日")
        approval, location = await self.source_provenance(data.source_version_id, data.chunk_key)
        previous = {row.code: row.version for row in await self.latest_metrics(item.id)}
        self.db.add_all(
            AssessmentMetric(
                tenant_id=self.tenant_id,
                item_id=item.id,
                **reading.model_dump(),
                version=previous.get(reading.code, 0) + 1,
                source_version_id=data.source_version_id,
                source_approval_id=approval.id,
                location=location,
                created_by=self.user_id,
                created_at=utcnow(),
                origin="csv" if imported else "manual",
            )
            for reading in readings
        )
        item.revision += 1
        self.audit("assessment.metric.import" if imported else "assessment.metric.fill", item.id, round_id=round_id, codes=[row.code for row in readings])
        return {"count": len(readings), "revision": item.revision}

    async def item_snapshot(self, round_row, item, resource):
        records = list(
            await self.db.scalars(
                select(EvidenceReference)
                .join(MaterialRequirement, and_(MaterialRequirement.tenant_id == EvidenceReference.tenant_id, MaterialRequirement.id == EvidenceReference.target_id))
                .where(
                    EvidenceReference.tenant_id == self.tenant_id,
                    MaterialRequirement.item_id == item.id,
                    EvidenceReference.target_kind == EVIDENCE_KIND,
                    EvidenceReference.target_revision == round_row.number,
                    EvidenceReference.status.in_(("candidate", "confirmed")),
                )
                .order_by(EvidenceReference.id)
            )
        )
        if any(row.status == "candidate" for row in records):
            raise HTTPException(409, "请先处理全部待审核材料")
        metrics = await self.latest_metrics(item.id)
        await self.require_sources(records + metrics, resource, round_row.cutoff)
        blockers = {self.user_id, item.concluded_by, *(row.created_by for row in records), *(row.created_by for row in metrics)} - {None}
        if reviewer_for(item) in blockers:
            raise HTTPException(409, "科室审核人须独立于填报人员，请调整审核分工")
        return {
            "conclusion": item.conclusion,
            "note": item.conclusion_note,
            "responsibilities": item.responsibilities,
            "evidence_ids": [row.id for row in records],
            "metric_ids": [row.id for row in metrics],
            "participants": sorted(blockers),
        }

    async def snapshot_sources(self, snapshots, resource=None, cutoff=None):
        references = {value for snapshot in snapshots for value in snapshot.get("evidence_ids", [])}
        metric_ids = {value for snapshot in snapshots for value in snapshot.get("metric_ids", [])}
        evidence = (
            list(
                await self.db.scalars(
                    select(EvidenceReference).where(
                        EvidenceReference.tenant_id == self.tenant_id,
                        EvidenceReference.id.in_(references),
                    )
                )
            )
            if references
            else []
        )
        metrics = (
            list(
                await self.db.scalars(
                    select(AssessmentMetric).where(
                        AssessmentMetric.tenant_id == self.tenant_id,
                        AssessmentMetric.id.in_(metric_ids),
                    )
                )
            )
            if metric_ids
            else []
        )
        if len(evidence) != len(references) or len(metrics) != len(metric_ids):
            raise HTTPException(409, "提交快照的证据或指标版本缺失")
        await self.require_sources(evidence + metrics, resource, cutoff)
        return metrics

    async def act_item(self, business_type, project_id, round_id, node_id, data):
        _, resource, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id, EDIT, lock=True)
        if data.action not in await self.item_actions(resource, round_row, item):
            raise HTTPException(409, "当前责任或条目状态不允许此操作")
        self.check_revision(item, data.revision)
        if data.action == "submit":
            if item.conclusion is None or not item.conclusion_note:
                raise HTTPException(409, "请先填写本轮结论及依据，可明确选择不适用")
            if not await self.person_has_access(reviewer_for(item), resource.id, EDIT, VIEW):
                raise HTTPException(409, "科室审核人当前没有办理权限")
            snapshot = await self.item_snapshot(round_row, item, resource)
            item.workflow_state = "department_review"
        else:
            submitted = await self.latest_event("item", item.id, "submit")
            if submitted is None:
                raise HTTPException(409, "条目提交快照缺失")
            snapshot = {"submission_id": submitted.id}
            if data.action == "department_approve":
                if self.user_id in submitted.snapshot.get("participants", []):
                    raise HTTPException(403, "填报人员不能自行通过科室审核")
                metrics = await self.snapshot_sources([submitted.snapshot], resource, round_row.cutoff)
                for row in metrics:
                    if row.reviewed_at is None:
                        row.reviewed_by, row.reviewed_at = self.user_id, utcnow()
                item.workflow_state = "department_approved"
            else:
                item.workflow_state = "draft"
        item.revision += 1
        self.log_event("item", item, data.action, data.reason, snapshot)
        return public(item, "workflow_state", "revision")

    async def round_items(self, round_row):
        return list(
            await self.db.scalars(
                select(RoundItem)
                .where(
                    RoundItem.tenant_id == self.tenant_id,
                    RoundItem.round_id == round_row.id,
                )
                .order_by(RoundItem.id)
            )
        )

    async def round_workflow(self, business_type, project_id, round_id):
        project, resource, _ = await self.project(business_type, project_id)
        round_row = await self.round_for(project, round_id)
        items = await self.round_items(round_row)
        ready = [row for row in items if row.workflow_state == "department_approved"]
        expected = len(round_row.scope_node_ids) if round_row.scope_node_ids is not None else len(items)
        rows = await self.db.scalars(self.events("round", round_id).order_by(AssessmentEvent.revision.desc()).limit(50))
        return dict(
            public(round_row, "status", "revision", "reviewer_id"),
            item_count=expected,
            ready_count=len(ready),
            can_submit=round_row.status == "preparation" and bool(items) and len(ready) == expected and await self.authorize(ASSESS_MANAGE, resource.id),
            can_recall=round_row.status == "hospital_review" and await self.authorize(ASSESS_MANAGE, resource.id),
            can_review=round_row.status == "hospital_review" and round_row.reviewer_id == self.user_id and await self.authorize(ASSESS_REVIEW_ROUND, resource.id),
            history=[event_view(row) for row in rows],
        )

    async def round_reviewers(self, business_type, project_id, after, keyword):
        _, resource, _ = await self.project(business_type, project_id, ASSESS_MANAGE)
        return await self.authorized_people(resource.id, ASSESS_REVIEW_ROUND, after, keyword, view=VIEW)

    async def round_submissions(self, items):
        approved = await self.db.scalars(
            select(AssessmentEvent)
            .where(
                AssessmentEvent.tenant_id == self.tenant_id,
                AssessmentEvent.target_kind == "item",
                AssessmentEvent.target_id.in_([item.id for item in items]),
                AssessmentEvent.action == "department_approve",
            )
            .order_by(AssessmentEvent.revision.desc())
        )
        decisions = {}
        for row in approved:
            decisions.setdefault(row.target_id, row)
        if len(decisions) != len(items):
            raise HTTPException(409, "有条目缺少科室审核记录")
        return decisions

    async def load_frozen_items(self, submission_ids):
        events = list(
            await self.db.scalars(
                select(AssessmentEvent).where(
                    AssessmentEvent.tenant_id == self.tenant_id,
                    AssessmentEvent.target_kind == "item",
                    AssessmentEvent.action == "submit",
                    AssessmentEvent.id.in_(submission_ids),
                )
            )
        )
        if len(events) != len(set(submission_ids)):
            raise HTTPException(409, "轮次包含无效的条目快照")
        return events

    async def submit_round(self, business_type, project_id, round_id, data):
        project, resource, _ = await self.project(business_type, project_id, ASSESS_MANAGE, lock=True)
        round_row = await self.round_for(project, round_id)
        self.require_preparation(round_row)
        self.check_revision(round_row, data.revision)
        if data.reviewer_id == self.user_id or not await self.person_has_access(data.reviewer_id, resource.id, ASSESS_REVIEW_ROUND, VIEW):
            raise HTTPException(422, "请选择具备现行权限的另一位院级复核人")
        items = await self.round_items(round_row)
        if round_row.scope_node_ids is not None and {item.node_id for item in items} != set(round_row.scope_node_ids):
            raise HTTPException(409, "局部复评范围内的条目须全部办理")
        if not items or any(not item.responsibilities or item.workflow_state != "department_approved" for item in items):
            raise HTTPException(409, "本轮已配置的条目须全部完成分派与科室审核")
        decisions = await self.round_submissions(items)
        submitted = await self.load_frozen_items([row.snapshot["submission_id"] for row in decisions.values()])
        if data.reviewer_id in {row.actor_id for row in decisions.values()} or any(data.reviewer_id in row.snapshot.get("participants", []) for row in submitted):
            raise HTTPException(422, "院级复核人须独立于本轮填报及科室审核")
        # The coordinator may submit already reviewed work without access to each clinical source.
        by_item = sorted(items, key=lambda item: (item.responsibilities["submission_order"], item.node_id))
        round_row.status, round_row.reviewer_id = "hospital_review", data.reviewer_id
        round_row.revision += 1
        self.log_event(
            "round",
            round_row,
            "submit",
            data.reason,
            {
                "entries": [{"item_id": item.id, "node_id": item.node_id, "approval_id": decisions[item.id].id, "submission_id": decisions[item.id].snapshot["submission_id"]} for item in by_item],
                "reviewer_id": data.reviewer_id,
                "cutoff": round_row.cutoff.isoformat(),
                "standard_id": project.standard_id,
            },
        )
        return public(round_row, "status", "revision", "reviewer_id")

    async def decide_round(self, business_type, project_id, round_id, data):
        project, resource, _ = await self.project(business_type, project_id, ASSESS_REVIEW_ROUND, lock=True)
        round_row = await self.round_for(project, round_id)
        if round_row.status != "hospital_review" or round_row.reviewer_id != self.user_id:
            raise HTTPException(404, "未找到可复核的轮次")
        self.check_revision(round_row, data.revision)
        submitted = await self.latest_event("round", round_id, "submit")
        if submitted is None or submitted.actor_id == self.user_id:
            raise HTTPException(409, "轮次缺少独立复核所需的提交记录")
        entries = submitted.snapshot["entries"]
        result = {"submission_id": submitted.id}
        if data.decision == "approve":
            items = await self.load_frozen_items([entry["submission_id"] for entry in entries])
            await self.snapshot_sources([row.snapshot for row in items], resource, round_row.cutoff)
            issues = await self.db.execute(
                select(AssessmentIssue.id, AssessmentIssue.status, AssessmentIssue.revision, RoundItem.node_id)
                .join(RoundItem, and_(RoundItem.tenant_id == AssessmentIssue.tenant_id, RoundItem.id == AssessmentIssue.item_id))
                .join(AssessmentRound, and_(AssessmentRound.tenant_id == RoundItem.tenant_id, AssessmentRound.id == RoundItem.round_id))
                .where(
                    AssessmentIssue.tenant_id == self.tenant_id,
                    AssessmentRound.project_id == project.id,
                    AssessmentRound.number <= round_row.number,
                    RoundItem.node_id.in_([entry["node_id"] for entry in entries]),
                )
                .order_by(AssessmentIssue.id)
            )
            result["issues"] = [dict(row._mapping) for row in issues]
            round_row.status = "reviewed"
        else:
            for item in await self.round_items(round_row):
                item.workflow_state = "draft"
                item.revision += 1
            round_row.status, round_row.reviewer_id = "preparation", None
        round_row.revision += 1
        self.log_event("round", round_row, data.decision, data.reason, result)
        return public(round_row, "status", "revision", "reviewer_id")

    async def recall_round(self, business_type, project_id, round_id, data):
        project, _, _ = await self.project(business_type, project_id, ASSESS_MANAGE, lock=True)
        round_row = await self.round_for(project, round_id)
        if round_row.status != "hospital_review":
            raise HTTPException(409, "仅待院级复核的轮次可撤回")
        self.check_revision(round_row, data.revision)
        submitted = await self.latest_event("round", round_id, "submit")
        round_row.status, round_row.reviewer_id = "preparation", None
        round_row.revision += 1
        self.log_event("round", round_row, "recall", data.reason, {"submission_id": submitted.id if submitted else None})
        return public(round_row, "status", "revision")
