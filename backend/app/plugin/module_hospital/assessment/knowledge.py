"""Review and publish project knowledge while retaining archive authorization."""

from datetime import date
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, PositiveInt
from sqlalchemy import and_, or_, select

from ..access import ASSESS_MANAGE, ASSESS_REVIEW_ROUND, utcnow
from ..archive.custody import hospital_date
from ..archive.evidence_model import EvidenceReference
from ..archive.model import ArchiveVersion
from ..model import Appointment
from .mapping import AssessmentMappingService
from .model import MaterialRequirement
from .review import event_view
from .review_model import AssessmentEvent
from .schema import Input
from .service import EVIDENCE_KIND, PAGE_SIZE


class KnowledgeProposal(Input):
    round_id: PositiveInt
    node_id: PositiveInt
    evidence_id: PositiveInt
    revises_id: PositiveInt | None = None
    title: str = Field(min_length=1, max_length=150)
    sharing: Literal["project", "department"] = "project"
    review_due: date
    reason: str = Field(min_length=1, max_length=350)


class KnowledgeAction(Input):
    action: Literal["publish", "return", "feedback"]
    reason: str = Field(min_length=1, max_length=350)


class AssessmentKnowledgeService(AssessmentMappingService):
    async def knowledge_evidence(self, business_type, project_id, round_id, node_id, evidence_id):
        _, _, round_row, _, item = await self.item_context(business_type, project_id, round_id, node_id)
        if item is None:
            raise HTTPException(404, "未找到知识材料对应的条目")
        row = await self.db.scalar(
            select(EvidenceReference)
            .join(
                MaterialRequirement,
                and_(
                    MaterialRequirement.tenant_id == EvidenceReference.tenant_id,
                    MaterialRequirement.id == EvidenceReference.target_id,
                ),
            )
            .where(
                EvidenceReference.tenant_id == self.tenant_id,
                EvidenceReference.id == evidence_id,
                EvidenceReference.target_kind == EVIDENCE_KIND,
                EvidenceReference.target_revision == round_row.number,
                EvidenceReference.status == "confirmed",
                MaterialRequirement.item_id == item.id,
            )
        )
        source = await self.source(row.source_version_id, chunk=bool(row.location)) if row is not None else None
        if source is None:
            raise HTTPException(404, "未找到可访问的已确认材料")
        return row, source

    async def knowledge_event(self, project_id, entry_id):
        row = await self.db.scalar(
            self.events("knowledge", project_id).where(
                AssessmentEvent.id == entry_id,
                AssessmentEvent.action == "submit",
            )
        )
        if row is None:
            raise HTTPException(404, "未找到知识版本")
        return row

    async def propose_knowledge(self, business_type, project_id, data):
        project, _, _ = await self.project(business_type, project_id, ASSESS_MANAGE, lock=True)
        reference, _ = await self.knowledge_evidence(business_type, project_id, data.round_id, data.node_id, data.evidence_id)
        if data.review_due <= hospital_date(utcnow()):
            raise HTTPException(422, "下次复核日须晚于今天")
        version = await self.scoped(ArchiveVersion, reference.source_version_id)
        if version.valid_from and data.review_due <= version.valid_from:
            raise HTTPException(422, "下次复核日须晚于档案生效日")
        if version.valid_until and data.review_due > version.valid_until:
            raise HTTPException(422, "知识复核日不能晚于档案有效期")
        if data.revises_id:
            prior = await self.knowledge_event(project_id, data.revises_id)
            if prior.snapshot["node_id"] != data.node_id:
                raise HTTPException(422, "修订须沿用原条目")
        snapshot = data.model_dump(mode="json", exclude={"reason"}) | {
            "standard_id": project.standard_id,
            "source_version_id": reference.source_version_id,
        }
        return await self.append_project_event("knowledge", project_id, "submit", data.reason, snapshot)

    async def knowledge_decision(self, project_id, entry_id):
        return await self.db.scalar(
            self.events("knowledge", project_id).where(
                AssessmentEvent.action.in_(("publish", "return")),
                AssessmentEvent.snapshot["entry_id"].as_integer() == entry_id,
            )
        )

    async def department_scope(self, department_id):
        now = utcnow()
        user = await self.user(self.user_id)
        return or_(
            department_id == user.dept_id,
            select(Appointment.id).where(
                Appointment.tenant_id == self.tenant_id,
                Appointment.user_id == self.user_id,
                Appointment.dept_id == department_id,
                Appointment.starts_at <= now,
                Appointment.revoked_at.is_(None),
                (Appointment.ends_at.is_(None) | (Appointment.ends_at > now)),
            ).exists(),
        )

    async def department_member(self, department_id):
        return bool(await self.db.scalar(select(await self.department_scope(department_id))))

    async def act_knowledge(self, business_type, project_id, entry_id, data):
        scope = ASSESS_REVIEW_ROUND if data.action != "feedback" else "assessment:view"
        _, resource, _ = await self.project(business_type, project_id, scope, lock=True)
        entry = await self.knowledge_event(project_id, entry_id)
        value = entry.snapshot
        await self.knowledge_evidence(business_type, project_id, value["round_id"], value["node_id"], value["evidence_id"])
        decision = await self.knowledge_decision(project_id, entry.id)
        if data.action == "feedback":
            if decision is None or decision.action != "publish" or (value["sharing"] == "department" and not await self.department_member(resource.owner_dept_id)):
                raise HTTPException(404, "未找到可反馈的已发布知识")
        elif entry.actor_id == self.user_id or decision is not None:
            raise HTTPException(409, "待审核知识须由另一位院级复核人处理")
        elif data.action == "publish":
            if date.fromisoformat(value["review_due"]) <= hospital_date(utcnow()):
                raise HTTPException(409, "知识已到复核日，请提交新版本")
            if value["revises_id"] and await self.published_successor(project_id, value["revises_id"]):
                raise HTTPException(409, "原版本已有发布的修订，请沿最新版本提交")
            version = await self.scoped(ArchiveVersion, value["source_version_id"])
            if version.valid_from and version.valid_from > hospital_date(utcnow()):
                raise HTTPException(409, "档案尚未生效")
        return await self.append_project_event("knowledge", project_id, data.action, data.reason, {"entry_id": entry.id})

    async def published_successor(self, project_id, entry_id):
        successors = (
            self.events("knowledge", project_id)
            .with_only_columns(AssessmentEvent.id)
            .where(
                AssessmentEvent.action == "submit",
                AssessmentEvent.snapshot["revises_id"].as_integer() == entry_id,
            )
        )
        return await self.db.scalar(
            self.events("knowledge", project_id)
            .where(
                AssessmentEvent.action == "publish",
                AssessmentEvent.snapshot["entry_id"].as_integer().in_(successors),
            )
            .limit(1)
        )

    async def list_knowledge(self, business_type, project_id, offset, gallery):
        _, resource, _ = await self.project(business_type, project_id)
        manages = await self.authorize(ASSESS_MANAGE, resource.id)
        reviews = await self.authorize(ASSESS_REVIEW_ROUND, resource.id)
        if not gallery and not (manages or reviews):
            raise HTTPException(404, "未找到可办理的知识库")
        query = self.events("knowledge", project_id).where(AssessmentEvent.action == "submit")
        rows = list(await self.db.scalars(query.order_by(AssessmentEvent.revision.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        member = await self.department_member(resource.owner_dept_id)
        today = hospital_date(utcnow())
        entries = []
        for row in rows[:PAGE_SIZE]:
            value = row.snapshot
            try:
                reference, source = await self.knowledge_evidence(business_type, project_id, value["round_id"], value["node_id"], value["evidence_id"])
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                continue
            decision = await self.knowledge_decision(project_id, row.id)
            status = {"publish": "published", "return": "returned"}.get(decision.action if decision else "", "pending")
            if status == "published" and await self.published_successor(project_id, row.id):
                status = "superseded"
            if status == "published" and date.fromisoformat(value["review_due"]) <= today:
                status = "review_due"
            if gallery and (status != "published" or (value["sharing"] == "department" and not member)):
                continue
            feedback = []
            if not gallery:
                events = await self.db.scalars(
                    self.events("knowledge", project_id)
                    .where(
                        AssessmentEvent.action == "feedback",
                        AssessmentEvent.snapshot["entry_id"].as_integer() == row.id,
                    )
                    .order_by(AssessmentEvent.revision.desc())
                    .limit(20)
                )
                feedback = [{"reason": event.reason, "created_at": event.created_at} for event in events]
            entries.append(
                {
                    **event_view(row),
                    "title": value["title"],
                    "sharing": value["sharing"],
                    "review_due": value["review_due"],
                    "round_id": value["round_id"],
                    "node_id": value["node_id"],
                    "evidence_id": value["evidence_id"],
                    "revises_id": value["revises_id"],
                    "status": status,
                    "source": self.describe(reference, source, False)["source"],
                    "feedback": feedback,
                    "can_review": not gallery and reviews and row.actor_id != self.user_id and decision is None,
                }
            )
        return {"items": entries, "has_more": len(rows) > PAGE_SIZE, "can_manage": manages, "can_review": reviews}
