"""Archive circulation and custody changes scoped to a fixed version."""

from datetime import UTC, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select

from ..access import CUSTODY, utcnow
from ..model import Resource
from ..service import public
from .custody_model import ArchiveCustody
from .disposition_guard import approved_disposition
from .model import Archive, ArchiveVersion
from .service import digest
from .workflow import VIEW, ArchiveWorkflowService, add_notice

OFFICIAL = ("published", "frozen")
OPEN = ("pending", "approved", "active")
HOSPITAL_TIMEZONE = ZoneInfo("Asia/Shanghai")


def hospital_date(now):
    return now.replace(tzinfo=UTC).astimezone(HOSPITAL_TIMEZONE).date()


def review_due_date(version):
    follow_up = (
        select(func.max(ArchiveCustody.next_review_on))
        .where(
            ArchiveCustody.tenant_id == version.tenant_id,
            ArchiveCustody.version_id == version.id,
            ArchiveCustody.kind == "review",
            ArchiveCustody.status == "completed",
        )
        .correlate(version)
        .scalar_subquery()
    )
    return func.coalesce(follow_up, version.valid_until)


class ArchiveCustodyService(ArchiveWorkflowService):
    async def custody_scope(self, *, include_voided=False):
        return and_(
            await self.scope_query(VIEW, include_voided=include_voided),
            await self.scope_query(CUSTODY, include_voided=include_voided),
        )

    def version_records(self, version_id):
        return select(ArchiveCustody).where(ArchiveCustody.tenant_id == self.tenant_id, ArchiveCustody.version_id == version_id)

    async def paper_location(self, version):
        prior = await self.db.scalar(
            self.version_records(version.id)
            .with_only_columns(ArchiveCustody.destination)
            .where(ArchiveCustody.kind == "transfer", ArchiveCustody.status == "completed")
            .order_by(ArchiveCustody.closed_at.desc(), ArchiveCustody.id.desc())
            .limit(1)
        )
        return prior or version.paper_location

    async def open_paper_loan(self, version):
        return await self.db.scalar(
            self.version_records(version.id).with_only_columns(ArchiveCustody.id).where(ArchiveCustody.kind == "loan", ArchiveCustody.medium == "paper", ArchiveCustody.status == "active").limit(1)
        )

    @staticmethod
    def in_review_window(due, today):
        return due is not None and due <= today + timedelta(days=30)

    async def review_date(self, version):
        return await self.db.scalar(select(review_due_date(ArchiveVersion)).where(ArchiveVersion.tenant_id == self.tenant_id, ArchiveVersion.id == version.id))

    def actions(self, row, *, manages, state, today):
        if state == "voided":
            return ["return"] if manages and row.kind == "loan" and row.medium == "paper" and row.status == "active" else []
        available = []
        expired = row.kind == "loan" and row.due_on < today
        if row.requested_by == self.user_id and row.status in ("pending", "approved"):
            available.append("cancel")
        if row.reviewer_id == self.user_id and manages:
            if row.status == "pending":
                available.append("reject")
                if not expired:
                    available.append("approve")
            if row.status == "approved" and not expired:
                available.append("issue")
        if row.kind == "loan" and row.status == "active" and (manages or (row.medium == "electronic" and row.requested_by == self.user_id)):
            available.append("return")
        return available

    def describe(self, row, *, manages, state, today, title):
        if state == "voided":
            # The custody team can reconcile a physical return after withdrawal of the digital archive.
            return dict(
                public(row, "id", "version_id", "status", "revision", "kind", "medium", "due_on", "paper_location"),
                title=None,
                date_status="overdue" if row.due_on < today else None,
                actions=self.actions(row, manages=manages, state=state, today=today),
            )
        date_status = None
        if row.kind == "loan" and row.due_on < today:
            if row.status == "active":
                date_status = "overdue"
            elif row.status in ("pending", "approved") or (row.status == "cancelled" and row.closed_by is None):
                date_status = "expired"
        return dict(
            public(
                row,
                "id",
                "version_id",
                "revision",
                "kind",
                "status",
                "medium",
                "paper_location",
                "destination",
                "due_on",
                "next_review_on",
                "review_outcome",
                "requested_by",
                "reviewer_id",
                "reason",
                "created_at",
                "decided_at",
                "decision_note",
                "issued_at",
                "closed_at",
                "closed_by",
            ),
            title=title,
            date_status=date_status,
            actions=self.actions(row, manages=manages, state=state, today=today),
        )

    async def list_version(self, version_id, offset, record_id=None):
        version, resource, archive, _ = await self.context(version_id)
        official = resource.state in OFFICIAL
        manages = official and await self.authorize(CUSTODY, resource.id)
        query = self.version_records(version.id)
        if record_id is not None:
            query = query.where(ArchiveCustody.id == record_id)
        if not manages:
            query = query.where(ArchiveCustody.requested_by == self.user_id)
        rows = list(await self.db.scalars(query.order_by(ArchiveCustody.id.desc()).offset(offset).limit(51))) if official else []
        today = hospital_date(utcnow())
        due = await self.review_date(version)
        return {
            "items": [self.describe(row, manages=manages, state=resource.state, today=today, title=resource.name) for row in rows[:50]],
            "has_more": len(rows) > 50,
            "can_loan": official,
            "can_transfer": manages,
            "can_review": manages and archive.current_version_id == version.id and self.in_review_window(due, today),
            "paper_location": await self.paper_location(version) if official else None,
            "review_due_on": due,
        }

    async def reviewers(self, version_id, after, keyword):
        _, resource, _, _ = await self.context(version_id)
        if resource.state not in OFFICIAL:
            return {"items": [], "after": None}
        return await self.authorized_people(resource.id, CUSTODY, after, keyword)

    async def validate_review_cycle(self, version, archive, due, today):
        if archive.current_version_id != version.id or not self.in_review_window(due, today) or due != await self.review_date(version):
            raise HTTPException(409, "该版本已更换或当前复核周期已变化")

    async def create(self, version_id, data, key):
        action = VIEW if data.kind == "loan" else CUSTODY
        version, resource, archive, _ = await self.context(version_id, action, locked=True)
        if resource.state not in OFFICIAL:
            raise HTTPException(409, "仅正式版本可办理档案保管业务")
        if data.reviewer_id == self.user_id:
            raise HTTPException(403, "申请人与经办审核人须为不同账号")
        if not await self.user_can_access(data.reviewer_id, resource.id, CUSTODY):
            raise HTTPException(422, "接收人或审核人当前无权办理此档案")
        payload = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(self.version_records(version.id).where(ArchiveCustody.requested_by == self.user_id, ArchiveCustody.request_key == key))
        now = utcnow()
        today = hospital_date(now)
        if prior is not None:
            if prior.request_digest != payload:
                raise HTTPException(409, "幂等键已用于其他申请")
            return self.describe(prior, manages=False, state=resource.state, today=today, title=resource.name)
        if data.kind in ("loan", "transfer") and await self.db.scalar(select(approved_disposition(self.tenant_id, version.id))):
            raise HTTPException(409, "档案处置已批准，暂停新借阅和纸件移交")
        location = await self.paper_location(version) if data.medium == "paper" or data.kind == "transfer" else None
        if (data.medium == "paper" or data.kind == "transfer") and not location:
            raise HTTPException(422, "纸质原件须已登记存放位置")
        if data.kind == "transfer" and location == data.destination:
            raise HTTPException(422, "移交目的位置须与当前位置不同")
        due = data.due_on
        if data.kind == "loan" and due < today:
            raise HTTPException(422, "借阅截止日期不能早于今天")
        if data.kind == "review":
            due = await self.review_date(version)
            await self.validate_review_cycle(version, archive, due, today)
            pending = await self.db.scalar(self.version_records(version.id).where(ArchiveCustody.kind == "review", ArchiveCustody.status == "pending", ArchiveCustody.due_on == due))
            if pending:
                if await self.user_can_access(pending.reviewer_id, resource.id, CUSTODY):
                    raise HTTPException(409, "本复核周期已有待审批申请")
                pending.status = "cancelled"
                pending.closed_at = now
                pending.closed_by = self.user_id
                pending.revision += 1
                self.audit("archive.custody.reassign", pending.id, version_id=version.id, kind="review", reason="原受理人已无权限", result="cancelled")
                add_notice(self.db, version, "custody_decided", f"c:{pending.id}:{pending.revision}", [pending.requested_by], now=now)
        row = ArchiveCustody(
            tenant_id=self.tenant_id,
            version_id=version.id,
            kind=data.kind,
            status="pending",
            revision=0,
            requested_by=self.user_id,
            reviewer_id=data.reviewer_id,
            reason=data.reason,
            medium=data.medium,
            paper_location=location,
            destination=data.destination,
            due_on=due,
            created_at=now,
            request_key=key,
            request_digest=payload,
        )
        self.db.add(row)
        await self.flush()
        self.audit(
            "archive.custody.request",
            row.id,
            version_id=version.id,
            kind=row.kind,
            medium=row.medium,
            reason=row.reason,
            reviewer_id=row.reviewer_id,
            due_on=due.isoformat() if due else None,
            result=row.status,
        )
        add_notice(self.db, version, "custody_requested", f"c:{row.id}:requested", [row.reviewer_id], now=now)
        return self.describe(row, manages=False, state=resource.state, today=today, title=resource.name)

    async def verify_paper_available(self, version, row):
        if row.paper_location != await self.paper_location(version):
            raise HTTPException(409, "纸质位置已变化，请重新提交申请")
        if await self.open_paper_loan(version):
            raise HTTPException(409, "纸质原件仍在借阅，归还后才能办理")

    async def act(self, record_id, data):
        row = await self.scoped(ArchiveCustody, record_id)
        returning = data.action == "return"
        paper_return = returning and row.kind == "loan" and row.medium == "paper"
        owner = row.requested_by == self.user_id
        permission = VIEW if (data.action == "cancel" or (returning and owner and not paper_return)) else CUSTODY
        version, resource, archive, _ = await self.context(row.version_id, permission, locked=True, custody_return=paper_return)
        await self.db.refresh(row, with_for_update=True)
        manages = permission == CUSTODY
        now = utcnow()
        today = hospital_date(now)
        if not (owner or row.reviewer_id == self.user_id or paper_return or (returning and manages)):
            raise HTTPException(404, "未找到可办理的记录")
        if data.revision != row.revision:
            raise HTTPException(409, "记录已变化，请刷新后重试")
        if data.action not in self.actions(row, manages=manages, state=resource.state, today=today):
            raise HTTPException(409, "当前状态或责任关系不允许该操作")
        if row.kind in ("loan", "transfer") and data.action in ("approve", "issue") and await self.db.scalar(
            select(approved_disposition(self.tenant_id, version.id))
        ):
            raise HTTPException(409, "档案处置已批准，暂停新借阅和纸件移交")
        review_approval = data.action == "approve" and row.kind == "review"
        if not review_approval and (data.outcome is not None or data.next_review_on is not None):
            raise HTTPException(422, "只有复核批准可提交复核结论")
        if data.action == "approve" and row.kind == "transfer":
            if not await self.user_can_access(row.requested_by, resource.id, CUSTODY):
                raise HTTPException(409, "移交发起人当前无经办权限")
            await self.verify_paper_available(version, row)
        if data.action == "issue" and row.medium == "paper":
            await self.verify_paper_available(version, row)
        if data.action in ("approve", "issue") and row.kind == "loan" and not await self.user_can_access(row.requested_by, resource.id, VIEW):
            raise HTTPException(409, "申请人当前无档案查看权限")
        if review_approval:
            await self.validate_review_cycle(version, archive, row.due_on, today)
            if not data.outcome or not data.next_review_on or data.next_review_on <= max(today, row.due_on):
                raise HTTPException(422, "请选择复核结论，并填写晚于本次到期日及今天的复核日期")
            row.review_outcome = data.outcome
            row.next_review_on = data.next_review_on

        if data.action in ("approve", "reject"):
            row.decided_at = now
            row.decision_note = data.note
        if data.action == "issue":
            row.issued_at = now
        state = {"reject": "rejected", "cancel": "cancelled", "issue": "active", "return": "completed"}
        row.status = state.get(data.action, "approved" if row.kind == "loan" else "completed")
        row.revision += 1
        if row.status in ("completed", "cancelled", "rejected"):
            row.closed_by = self.user_id
            row.closed_at = now
        self.audit(
            "archive.custody." + data.action,
            row.id,
            version_id=version.id,
            kind=row.kind,
            revision=row.revision,
            reason=data.note,
            result=row.status,
            origin=row.paper_location,
            destination=row.destination,
            outcome=row.review_outcome,
            next_review_on=row.next_review_on.isoformat() if row.next_review_on else None,
        )
        if data.action in ("approve", "reject", "issue", "return") and row.requested_by != self.user_id:
            add_notice(self.db, version, "custody_decided", f"c:{row.id}:{row.revision}", [row.requested_by], now=now)
        if resource.state == "voided":
            return public(row, "id", "status", "revision")
        return self.describe(row, manages=manages, state=resource.state, today=today, title=resource.name)

    async def queue(self, mode, offset):
        now = utcnow()
        today = hospital_date(now)
        if mode == "reviews":
            due = review_due_date(ArchiveVersion)
            rows = (
                await self.db.execute(
                    select(ArchiveVersion.id, Resource.name, due.label("due_on"))
                    .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
                    .join(Archive, and_(Archive.current_version_id == ArchiveVersion.id, Archive.tenant_id == ArchiveVersion.tenant_id))
                    .where(ArchiveVersion.tenant_id == self.tenant_id, await self.custody_scope(), due <= today + timedelta(days=30))
                    .order_by(due, ArchiveVersion.id)
                    .offset(offset)
                    .limit(51)
                )
            ).all()
            return {"items": [{"version_id": row.id, "title": row.name, "due_on": row.due_on} for row in rows[:50]], "has_more": len(rows) > 50}
        void_paper = and_(Resource.state == "voided", ArchiveCustody.kind == "loan", ArchiveCustody.medium == "paper", ArchiveCustody.status == "active")
        custody = await self.custody_scope(include_voided=True)
        visible = or_(
            and_(await self.scope_query(VIEW), ArchiveCustody.requested_by == self.user_id),
            and_(
                custody,
                or_(
                    void_paper,
                    and_(
                        Resource.state.in_(OFFICIAL),
                        or_(
                            ArchiveCustody.reviewer_id == self.user_id,
                            and_(ArchiveCustody.kind == "loan", ArchiveCustody.medium == "paper", ArchiveCustody.status == "active"),
                        ),
                    ),
                ),
            ),
        )
        rows = (
            await self.db.execute(
                select(ArchiveCustody, Resource.state, Resource.name, custody.label("manages"))
                .join(ArchiveVersion, and_(ArchiveVersion.id == ArchiveCustody.version_id, ArchiveVersion.tenant_id == ArchiveCustody.tenant_id))
                .join(Resource, and_(Resource.id == ArchiveVersion.resource_id, Resource.tenant_id == ArchiveVersion.tenant_id))
                .where(ArchiveCustody.tenant_id == self.tenant_id, ArchiveCustody.status.in_(OPEN), visible)
                .order_by(ArchiveCustody.id.desc())
                .offset(offset)
                .limit(51)
            )
        ).all()
        return {
            "items": [self.describe(row, manages=may_manage, state=state, today=today, title=name) for row, state, name, may_manage in rows[:50]],
            "has_more": len(rows) > 50,
        }
