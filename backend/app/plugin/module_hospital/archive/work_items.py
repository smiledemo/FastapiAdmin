"""Query live business work with a common inbox shape."""

from datetime import UTC, date, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import Date, DateTime, Integer, String, and_, case, cast, false, func, literal, null, or_, select, union_all
from sqlalchemy.orm import aliased

from ..access import CUSTODY, utcnow
from ..model import Resource
from ..service import public
from .custody import hospital_date
from .custody_model import ArchiveCustody
from .exemptions import EXEMPT_APPROVE
from .files import DOWNLOAD
from .model import ArchiveApproval, ArchiveCollaborator, ArchiveExemption, ArchiveVersion
from .workflow import APPROVE, EDIT, VIEW, ArchiveWorkflowService, require_revision
from .workflow_schema import ApprovalDecision, WorkflowRevision

Responsibility = Literal["assigned", "submitted", "collaborator", "substitute"]
WorkKind = Literal["all", "archive_approval", "custody", "watermark_exemption"]
WorkState = Literal["active", "open", "in_progress", "completed", "cancelled", "all"]


class WorkAction(WorkflowRevision):
    action: Literal["start", "approve", "return", "remind", "collaborate", "escalate"]
    reason: str | None = Field(default=None, max_length=250)

    @model_validator(mode="after")
    def require_decision_reason(self):
        if self.action in {"approve", "return", "escalate"} and not self.reason:
            raise ValueError("处理或升级审批须填写理由")
        return self


def archive_state(approval, now):
    return case(
        (approval.status.in_(("approved", "returned")), "completed"),
        (approval.status != "pending", "cancelled"),
        (approval.due_at <= now, "cancelled"),
        (approval.started_at.is_not(None), "in_progress"),
        else_="open",
    )


class ArchiveWorkService(ArchiveWorkflowService):
    def query_items(self, model, kind, state, reviewer, *, title=Resource.name, due_at=None, due_on=None, extra=None):
        extra = extra or {}
        columns = {
            "id": model.id,
            "version_id": model.version_id,
            "kind": literal(kind),
            "title": title,
            "status": state,
            "reviewer_id": reviewer,
            "revision": model.revision if model is not ArchiveApproval else ArchiveVersion.workflow_revision,
            "due_at": due_at if due_at is not None else cast(null(), DateTime),
            "due_on": due_on if due_on is not None else cast(null(), Date),
            "started_at": cast(null(), DateTime),
            "reminded_at": cast(null(), DateTime),
            "escalated_at": cast(null(), DateTime),
            "substitute_id": cast(null(), Integer),
            "can_collaborate": false(),
            "business_type": cast(null(), Resource.kind.type),
            "is_assignee": false(),
        }
        columns.update(extra)
        return (
            select(*(value.label(key) for key, value in columns.items()))
            .select_from(model)
            .join(ArchiveVersion, and_(ArchiveVersion.tenant_id == model.tenant_id, ArchiveVersion.id == model.version_id))
            .join(Resource, and_(Resource.tenant_id == ArchiveVersion.tenant_id, Resource.id == ArchiveVersion.resource_id))
            .where(model.tenant_id == self.tenant_id)
        )

    async def approval_items(self, responsibility, now):
        approval = ArchiveApproval
        state = archive_state(approval, now)
        actor = {
            "assigned": approval.active_reviewer_id,
            "submitted": approval.submitted_by,
            "substitute": approval.substitute_id,
            "collaborator": ArchiveCollaborator.user_id,
        }[responsibility]
        collaborate = false()
        if responsibility == "collaborator":
            step = aliased(ArchiveCollaborator)
            first = select(func.min(step.position)).where(step.tenant_id == approval.tenant_id, step.approval_id == approval.id, step.completed_at.is_(None)).correlate(approval).scalar_subquery()
            collaborate = and_(state.in_(("open", "in_progress")), ArchiveCollaborator.completed_at.is_(None), ArchiveCollaborator.position == first)
            state = case(
                (ArchiveCollaborator.completed_at.is_not(None), "completed"),
                (state.in_(("completed", "cancelled")), "cancelled"),
                else_="open",
            )
        query = self.query_items(
            approval,
            "archive_approval",
            state,
            approval.reviewer_id,
            due_at=approval.due_at,
            extra={
                "started_at": approval.started_at,
                "reminded_at": approval.reminded_at,
                "escalated_at": approval.escalated_at,
                "substitute_id": approval.substitute_id,
                "can_collaborate": collaborate,
                "is_assignee": approval.active_reviewer_id == self.user_id,
            },
        )
        if responsibility == "collaborator":
            query = query.join(ArchiveCollaborator, and_(ArchiveCollaborator.tenant_id == approval.tenant_id, ArchiveCollaborator.approval_id == approval.id))
        permission = APPROVE if responsibility in ("assigned", "substitute") else EDIT
        return query.where(actor == self.user_id, await self.scope_query(VIEW), await self.scope_query(permission, include_archived_base=True))

    async def custody_items(self, responsibility, now):
        record = ArchiveCustody
        pending_expired = and_(record.kind == "loan", record.status.in_(("pending", "approved")), record.due_on < hospital_date(now))
        state = case(
            (or_(record.status == "cancelled", pending_expired), "cancelled"),
            (record.status.in_(("completed", "rejected")), "completed"),
            (record.status == "pending", "open"),
            else_="in_progress",
        )
        normal_view = await self.scope_query(VIEW)
        cleanup = and_(Resource.state == "voided", record.medium == "paper", record.status == "active")
        if responsibility == "assigned":
            permission = and_(
                await self.scope_query(CUSTODY, include_voided=True),
                await self.scope_query(VIEW, include_voided=True),
                or_(cleanup, and_(normal_view, or_(record.reviewer_id == self.user_id, and_(record.medium == "paper", record.status == "active")))),
            )
        else:
            permission = and_(normal_view, record.requested_by == self.user_id)
        return self.query_items(
            record,
            "custody",
            state,
            record.reviewer_id,
            due_on=record.due_on,
            title=case((cleanup, null()), else_=Resource.name),
            extra={"business_type": record.kind, "is_assignee": record.reviewer_id == self.user_id},
        ).where(permission)

    async def exemption_items(self, responsibility, now):
        row = ArchiveExemption
        state = case(
            (and_(row.status == "pending", row.review_until > now), "open"),
            (row.status.in_(("approved", "rejected", "revoked", "exhausted")), "completed"),
            else_="cancelled",
        )
        assigned = responsibility == "assigned"
        return self.query_items(row, "watermark_exemption", state, row.reviewer_id, due_at=row.review_until, extra={"is_assignee": row.reviewer_id == self.user_id}).where(
            (row.reviewer_id if assigned else row.requester_id) == self.user_id,
            await self.scope_query(VIEW),
            await self.scope_query(EXEMPT_APPROVE if assigned else DOWNLOAD),
        )

    async def work_items(self, offset, responsibility, status, kind="all"):
        now = utcnow()
        queries = []
        if kind in ("all", "archive_approval"):
            queries.append(await self.approval_items(responsibility, now))
        if responsibility in ("assigned", "submitted"):
            if kind in ("all", "custody"):
                queries.append(await self.custody_items(responsibility, now))
            if kind in ("all", "watermark_exemption"):
                queries.append(await self.exemption_items(responsibility, now))
        if not queries:
            return {"items": [], "has_more": False}
        items = (union_all(*queries) if len(queries) > 1 else queries[0]).subquery()
        query = select(items)
        if status == "active":
            query = query.where(items.c.status.in_(("open", "in_progress")))
        elif status != "all":
            query = query.where(items.c.status == status)
        # Date-only custody deadlines last through the local day in Asia/Shanghai.
        deadline = func.coalesce(cast(items.c.due_at, String), cast(items.c.due_on, String) + literal(" 15:59:59"))
        rows = (await self.db.execute(query.order_by(deadline.asc().nulls_last(), items.c.kind, items.c.id).offset(offset).limit(51))).mappings().all()
        result = []
        for row in rows[:50]:
            values = {}
            for key, value in row.items():
                values[key] = value.replace(tzinfo=UTC).isoformat() if isinstance(value, datetime) else value.isoformat() if isinstance(value, date) else value
            result.append(dict(values, work_id=f"{row['kind']}:{row['id']}"))
        return {"items": result, "has_more": len(rows) > 50}

    async def act(self, item_id, data):
        item = await self.scoped(ArchiveApproval, item_id)
        if data.action in {"approve", "return"}:
            if item.active_reviewer_id != self.user_id:
                raise HTTPException(404, "未找到可处理的待办")
            result = await self.decide(item_id, ApprovalDecision(decision=data.action, revision=data.revision, reason=data.reason))
            return {"id": item_id, "status": "completed", "revision": result["revision"]}
        reviewer_action = data.action == "start"
        if data.action == "collaborate":
            membership = await self.db.scalar(
                select(ArchiveCollaborator.id).where(
                    ArchiveCollaborator.tenant_id == self.tenant_id,
                    ArchiveCollaborator.approval_id == item_id,
                    ArchiveCollaborator.user_id == self.user_id,
                )
            )
            if not membership:
                raise HTTPException(404, "未找到可处理的协同待办")
        elif (item.active_reviewer_id if reviewer_action else item.submitted_by) != self.user_id:
            raise HTTPException(404, "未找到可处理的待办")
        version, resource, _, approval = await self.context(item.version_id, APPROVE if reviewer_action else EDIT, locked=True)
        now = utcnow()
        if approval is None or approval.id != item_id or resource.state != "draft" or approval.status != "pending" or approval.due_at <= now:
            raise HTTPException(409, "待办已结束或到期")
        if data.action == "collaborate":
            await self.confirm_collaboration(version, approval, data, now)
            return {"id": item_id, "status": "completed", "revision": version.workflow_revision}
        else:
            expected_actor = approval.active_reviewer_id if reviewer_action else approval.submitted_by
            if self.user_id != expected_actor:
                raise HTTPException(404, "未找到可处理的待办")
            require_revision(version, data.revision)
            if data.action == "remind":
                await self.remind(version, approval, data, now)
            elif data.action == "escalate":
                await self.escalate(version, approval, data, now)
            elif approval.started_at is None:
                approval.started_at = now
                self.audit("work_item.start", item_id, target_version_id=version.id, revision=version.workflow_revision, result="in_progress")
        return dict(
            public(approval, "id", "started_at", "reminded_at", "escalated_at"),
            status="in_progress" if approval.started_at else "open",
            revision=version.workflow_revision,
        )

    async def remind(self, version, approval, data, now):
        if not await self.can_review_as(approval.active_reviewer_id, version.resource_id):
            raise HTTPException(409, "受理人当前无权审核该档案")
        if approval.reminded_at is None:
            approval.reminded_at = now
            self.notify(version, "review_reminded", approval.active_reviewer_id, approval_id=approval.id)
            self.audit("work_item.remind", approval.id, target_version_id=version.id, revision=version.workflow_revision, reason=data.reason, result="sent")

    async def escalate(self, version, approval, data, now):
        if not approval.substitute_id or approval.escalated_at is not None:
            raise HTTPException(409, "当前待办无可启用的替补审核人")
        if not await self.can_review_as(approval.substitute_id, version.resource_id):
            raise HTTPException(409, "替补人员当前无权审核该档案")
        approval.escalated_at = now
        approval.started_at = None
        version.workflow_revision += 1
        self.notify(version, "review_escalated", approval.substitute_id, approval_id=approval.id)
        self.notify(version, "review_reassigned", approval.reviewer_id, approval_id=approval.id)
        self.audit(
            "work_item.escalate",
            approval.id,
            target_version_id=version.id,
            revision=version.workflow_revision,
            reason=data.reason,
            reviewer_id=approval.reviewer_id,
            substitute_id=approval.substitute_id,
            result="reassigned",
        )

    async def confirm_collaboration(self, version, approval, data, now):
        rows = list(
            await self.db.scalars(
                select(ArchiveCollaborator)
                .where(ArchiveCollaborator.tenant_id == self.tenant_id, ArchiveCollaborator.approval_id == approval.id)
                .order_by(ArchiveCollaborator.position)
                .execution_options(populate_existing=True)
            )
        )
        member = next((row for row in rows if row.user_id == self.user_id), None)
        if member is None:
            raise HTTPException(404, "未找到可处理的协同待办")
        if member.completed_at is not None:
            return
        require_revision(version, data.revision)
        unmet = [row for row in rows if row.completed_at is None]
        if unmet[0] is not member:
            raise HTTPException(409, "请等待前一位协同人确认")
        member.completed_at = now
        version.workflow_revision += 1
        if len(unmet) > 1:
            self.notify(version, "collaboration_ready", unmet[1].user_id, approval_id=approval.id)
        else:
            self.notify(version, "collaboration_complete", approval.active_reviewer_id, approval.submitted_by, approval_id=approval.id)
        self.audit(
            "work_item.collaborate",
            approval.id,
            target_version_id=version.id,
            revision=version.workflow_revision,
            position=member.position,
            reason=data.reason,
            result="completed",
        )
