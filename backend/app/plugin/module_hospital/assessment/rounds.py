"""Independent rounds and comparisons bound to hospital review records."""

from collections import defaultdict
from datetime import date
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, PositiveInt, model_validator
from sqlalchemy import and_, case, func, or_, select

from ..access import ASSESS_MANAGE, utcnow
from ..archive.service import digest
from ..service import public
from .model import AssessmentRound, MaterialRequirement, RoundItem, StandardNode
from .remediation import AssessmentWorkflowService
from .review import event_view
from .review_model import AssessmentEvent, AssessmentIssue
from .schema import INSPECTION, Input
from .service import EDIT, PAGE_SIZE, VIEW, page, people_ids, standard_data

INSPECTION_RANK = {grade: rank for rank, grade in enumerate(("C", "B-", "B", "B+", "A"))}


class NewRound(Input):
    cutoff: date
    mode: Literal["blank", "history", "partial", "revision"]
    source_round_id: PositiveInt | None = None
    node_ids: list[PositiveInt] = Field(default_factory=list, max_length=1500)
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_scope(self):
        if (self.mode == "blank") != (self.source_round_id is None):
            raise ValueError("参考历史、局部复评和独立修订须选择已定稿轮次")
        if (self.mode == "partial") != bool(self.node_ids) or len(set(self.node_ids)) != len(self.node_ids):
            raise ValueError("仅局部复评须选择条目，条目不可重复")
        return self


class AssessmentRoundService(AssessmentWorkflowService):
    async def append_project_event(self, kind, project_id, action, reason, snapshot):
        query = self.events(kind, project_id).order_by(AssessmentEvent.revision.desc()).limit(1)
        last = await self.db.scalar(query)
        row = AssessmentEvent(
            tenant_id=self.tenant_id,
            target_kind=kind,
            target_id=project_id,
            action=action,
            revision=last.revision + 1 if last else 1,
            actor_id=self.user_id,
            reason=reason,
            snapshot=snapshot,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.audit(f"assessment.{kind}.{action}", project_id, event_id=row.id)
        return event_view(row)

    async def round_scope(self, business_type, project_id, keyword, offset):
        _, _, standard = await self.project(business_type, project_id, ASSESS_MANAGE)
        query = self.node_query(standard).where(StandardNode.actionable.is_(True))
        if keyword:
            query = query.where(or_(StandardNode.code.contains(keyword, autoescape=True), StandardNode.title.contains(keyword, autoescape=True)))
        rows = list(await self.db.scalars(query.order_by(StandardNode.position).offset(offset).limit(PAGE_SIZE + 1)))
        return page(rows, lambda row: public(row, "id", "code", "title"))

    async def finalized(self, project, round_id):
        row = await self.round_for(project, round_id)
        if row.status != "reviewed":
            raise HTTPException(409, "请选择已通过院级复核的轮次")
        approval = await self.latest_event("round", row.id, "approve")
        if approval is None:
            raise HTTPException(409, "轮次缺少定稿记录")
        submitted = await self.db.scalar(
            self.events("round", row.id).where(
                AssessmentEvent.id == approval.snapshot["submission_id"],
                AssessmentEvent.action == "submit",
            )
        )
        if submitted is None or submitted.snapshot["standard_id"] != project.standard_id:
            raise HTTPException(409, "轮次定稿与项目标准版本不一致")
        return row, approval, submitted

    async def create_round(self, business_type, project_id, data, key):
        project, resource, standard = await self.project(business_type, project_id, ASSESS_MANAGE, lock=True)
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            select(AssessmentRound).where(
                AssessmentRound.tenant_id == self.tenant_id,
                AssessmentRound.project_id == project.id,
                AssessmentRound.request_key == key,
            )
        )
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于其他轮次")
            return self.round_data(prior)

        entries = []
        scope = None
        source_approval = None
        if data.source_round_id is not None:
            source, source_approval, submitted = await self.finalized(project, data.source_round_id)
            if data.mode == "revision":
                if data.cutoff != source.cutoff:
                    raise HTTPException(422, "独立修订须沿用原轮截止日期")
                scope = source.scope_node_ids
            elif data.cutoff < source.cutoff:
                raise HTTPException(422, "复评截止日期不能早于参考轮次")
            entries = submitted.snapshot["entries"]
            if data.mode == "partial":
                scope = sorted(data.node_ids)
                valid = set(
                    await self.db.scalars(
                        self.node_query(standard)
                        .with_only_columns(StandardNode.id)
                        .where(
                            StandardNode.id.in_(scope),
                            StandardNode.actionable.is_(True),
                        )
                    )
                )
                if valid != set(scope):
                    raise HTTPException(422, "局部复评范围包含无效条目")
                entries = [entry for entry in entries if entry["node_id"] in valid]

        latest = await self.db.scalar(
            select(func.max(AssessmentRound.number)).where(
                AssessmentRound.tenant_id == self.tenant_id,
                AssessmentRound.project_id == project.id,
            )
        )
        row = AssessmentRound(
            tenant_id=self.tenant_id,
            project_id=project.id,
            number=(latest or 0) + 1,
            cutoff=data.cutoff,
            status="preparation",
            mode=data.mode,
            source_round_id=data.source_round_id,
            scope_node_ids=scope,
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        await self.copy_round_template(row, resource, entries)
        self.log_event(
            "round",
            row,
            "create",
            data.reason,
            {"mode": data.mode, "source_approval_id": source_approval.id if source_approval else None, "scope_node_ids": scope},
        )
        return self.round_data(row)

    async def copy_round_template(self, row, resource, entries):
        if not entries:
            return
        submitted = await self.load_frozen_items([entry["submission_id"] for entry in entries])
        templates = {event.target_id: event for event in submitted}
        participants = {person for event in submitted for person in people_ids(event.snapshot["responsibilities"])}
        eligible = {person for person in participants if await self.person_has_access(person, resource.id, EDIT, VIEW)}
        rules = defaultdict(list)
        for rule in await self.db.scalars(
            select(MaterialRequirement)
            .where(
                MaterialRequirement.tenant_id == self.tenant_id,
                MaterialRequirement.item_id.in_(templates),
            )
            .order_by(MaterialRequirement.id)
        ):
            rules[rule.item_id].append(rule)
        copied = {}
        for entry in entries:
            event = templates[entry["item_id"]]
            source_roles = event.snapshot["responsibilities"]
            roles = None
            if source_roles and people_ids(source_roles) <= eligible:
                roles = dict(source_roles, due_on=row.cutoff.isoformat(), substitute_active=False)
            item = RoundItem(
                tenant_id=self.tenant_id,
                round_id=row.id,
                node_id=entry["node_id"],
                revision=0,
                responsibilities=roles,
            )
            if row.mode == "revision":
                item.conclusion = event.snapshot["conclusion"]
                item.conclusion_note = event.snapshot["note"]
                item.concluded_by = event.actor_id
                item.concluded_at = event.created_at
            self.db.add(item)
            copied[event.target_id] = item
        await self.flush()
        for item_id, item in copied.items():
            self.db.add_all(
                MaterialRequirement(
                    tenant_id=self.tenant_id,
                    item_id=item.id,
                    title=rule.title,
                    choice_group=rule.choice_group,
                    campus_id=rule.campus_id,
                    valid_from=rule.valid_from,
                    valid_until=rule.valid_until,
                )
                for rule in rules[item_id]
            )

    async def round_report(self, business_type, project_id, round_ids, offset, assessed_only=False):
        if len(round_ids) != len(set(round_ids)):
            raise HTTPException(422, "报告中的轮次不能重复")
        project, _, standard = await self.project(business_type, project_id)
        finalized = [await self.finalized(project, round_id) for round_id in round_ids]
        finalized.sort(key=lambda row: row[0].number)
        partial_scopes = [set(row.scope_node_ids) for row, _, _ in finalized if row.scope_node_ids is not None]
        common_scope = set.intersection(*partial_scopes) if partial_scopes else None
        nodes = self.node_query(standard).where(StandardNode.actionable.is_(True))
        if common_scope is not None:
            nodes = nodes.where(StandardNode.id.in_(common_scope))
        assessed = {entry["node_id"] for _, _, submission in finalized for entry in submission.snapshot["entries"]}
        if assessed_only:
            nodes = nodes.where(StandardNode.id.in_(assessed))
        priority = case((StandardNode.id.in_(assessed), 0), else_=1)
        page = list(await self.db.scalars(nodes.order_by(priority, StandardNode.position, StandardNode.id).offset(offset).limit(PAGE_SIZE + 1)))
        visible_nodes = {node.id for node in page[:PAGE_SIZE]}
        entries = {(row.id, entry["node_id"]): entry for row, _, submitted in finalized for entry in submitted.snapshot["entries"] if entry["node_id"] in visible_nodes}
        events = {event.id: event for event in await self.load_frozen_items([entry["submission_id"] for entry in entries.values()])}
        issue_statuses = {}
        legacy_ids = {issue["id"] for _, approval, _ in finalized for issue in approval.snapshot.get("issues", []) if "node_id" not in issue}
        legacy_nodes = {}
        if legacy_ids:
            legacy_nodes = dict(
                (
                    await self.db.execute(
                        select(AssessmentIssue.id, RoundItem.node_id)
                        .join(RoundItem, and_(RoundItem.tenant_id == AssessmentIssue.tenant_id, RoundItem.id == AssessmentIssue.item_id))
                        .where(AssessmentIssue.tenant_id == self.tenant_id, AssessmentIssue.id.in_(legacy_ids))
                    )
                ).all()
            )
        for row, approval, _ in finalized:
            issues = defaultdict(list)
            for issue in approval.snapshot.get("issues", []):
                node_id = issue.get("node_id") or legacy_nodes.get(issue["id"])
                if node_id in visible_nodes:
                    issues[node_id].append(dict(issue, node_id=node_id))
            issue_statuses[row.id] = issues
        items = []
        for node in page[:PAGE_SIZE]:
            readings = []
            for row, _, _ in finalized:
                entry = entries.get((row.id, node.id))
                if entry is None:
                    readings.append(None)
                    continue
                event = events[entry["submission_id"]]
                readings.append(
                    {
                        "submission_id": event.id,
                        "conclusion": event.snapshot["conclusion"],
                        "responsibilities": event.snapshot["responsibilities"],
                        "issues": issue_statuses[row.id][node.id],
                    }
                )
            items.append(
                dict(
                    public(node, "id", "code", "title"),
                    readings=readings,
                    changes=[self.conclusion_change(business_type, left, right) for left, right in zip(readings[:-1], readings[1:], strict=True)],
                )
            )
        return {
            "standard": standard_data(standard),
            "common_scope": common_scope is not None,
            "rounds": [dict(self.round_data(row), approval_id=approval.id, finalized_at=approval.created_at) for row, approval, _ in finalized],
            "has_more": len(page) > PAGE_SIZE,
            "items": items,
        }

    @staticmethod
    def conclusion_change(business_type, left, right):
        if left is None or right is None:
            return "unassessed"
        before, after = left["conclusion"], right["conclusion"]
        if "not_applicable" in (before, after):
            return "not_applicable"
        if not before or not after:
            return "incomparable"
        if before == after:
            return "unchanged"
        if business_type != INSPECTION or before not in INSPECTION_RANK or after not in INSPECTION_RANK:
            return "incomparable"
        return "improved" if INSPECTION_RANK[after] > INSPECTION_RANK[before] else "declined"
