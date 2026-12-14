"""Delegate confirmed decisions and track fulfillment with an independent review."""

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.api.v1.module_system.user.model import UserModel

from ..access import MEETING_MANAGE, utcnow
from ..archive.custody import hospital_date
from ..archive.evidence_model import EvidenceReference
from ..archive.service import digest
from ..service import public
from .decision_model import DecisionEvent, DecisionNotice, DecisionTask
from .minutes_model import MinutesVersion
from .minutes_service import MeetingMinutesService
from .model import MeetingParticipant
from .service import ATTEND, PAGE_SIZE, VIEW

PROOF = "meeting_decision"
ASSIGNEE_ACTIONS = {
    "assigned": ("start", "progress", "submit"),
    "in_progress": ("progress", "submit"),
    "pending_review": ("withdraw",),
}


def deliver_notices(db, task, kind, recipients, key):
    now = utcnow()
    db.add_all(DecisionNotice(tenant_id=task.tenant_id, task_id=task.id, recipient_id=recipient, kind=kind, delivery_key=key, delivered_at=now) for recipient in sorted(set(recipients)))


class MeetingDecisionService(MeetingMinutesService):
    def decision_rows(self, meeting_id):
        return select(DecisionTask).where(DecisionTask.tenant_id == self.tenant_id, DecisionTask.meeting_id == meeting_id)

    def task_roles(self):
        return or_(DecisionTask.assignee_id == self.user_id, DecisionTask.reviewer_id == self.user_id)

    async def task_context(self, meeting_id, task_id, *, lock=False, manage=False):
        _, resource = await self.meeting(meeting_id, MEETING_MANAGE if manage else VIEW, lock=lock)
        manages = manage or await self.authorize(MEETING_MANAGE, resource.id)
        query = self.decision_rows(meeting_id).where(DecisionTask.id == task_id)
        if not manages:
            query = query.where(self.task_roles())
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        task = await self.db.scalar(query)
        if task is None:
            raise HTTPException(404, "未找到可办理的会议决议任务")
        attends = await self.authorize(ATTEND, resource.id)
        return task, resource, manages, attends

    async def decision_people(self, meeting_id, after, keyword):
        _, resource = await self.meeting(meeting_id, MEETING_MANAGE)
        roster = set(await self.db.scalars(self.roster_query(meeting_id).with_only_columns(MeetingParticipant.user_id)))
        page = await self.authorized_people(resource.id, ATTEND, after, keyword, include_self=True, view=VIEW)
        return dict(page, items=[row for row in page["items"] if row["id"] in roster])

    async def validate_assignment(self, meeting_id, resource_id, data):
        members = set(await self.db.scalars(self.roster_query(meeting_id).with_only_columns(MeetingParticipant.user_id)))
        for user_id in (data.assignee_id, data.reviewer_id):
            if user_id not in members or not await self.person_has_access(user_id, resource_id, ATTEND, VIEW):
                raise HTTPException(422, "责任人和复核人须为当前有参会权限的会议成员")
        if data.due_on < hospital_date(utcnow()):
            raise HTTPException(422, "办理期限不能早于今天")

    def event(self, task, action, note, snapshot=None):
        self.db.add(
            DecisionEvent(
                tenant_id=self.tenant_id,
                task_id=task.id,
                revision=task.revision,
                action=action,
                note=note,
                snapshot=snapshot or {},
                actor_id=self.user_id,
                created_at=utcnow(),
            )
        )
        self.audit("meeting.decision." + action, task.meeting_id, task_id=task.id, revision=task.revision)

    def notify(self, task, kind, *people):
        deliver_notices(self.db, task, kind, set(people) - {self.user_id}, f"event:{task.revision}:{kind}")

    @staticmethod
    def summary(task):
        return dict(
            public(
                task, "id", "meeting_id", "minutes_id", "decision_index", "title", "instruction", "assignee_id", "reviewer_id", "created_by", "due_on", "status", "revision", "created_at", "closed_at"
            ),
            overdue=task.status != "closed" and task.due_on < hospital_date(utcnow()),
        )

    async def create_task(self, meeting_id, data, key):
        meeting, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        fingerprint = digest(data.model_dump(mode="json"))
        old = await self.db.scalar(
            self.decision_rows(meeting_id).where(
                DecisionTask.created_by == self.user_id,
                DecisionTask.request_key == key,
            )
        )
        if old:
            if old.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一项任务")
            return self.summary(old)
        minute = await self.scoped(MinutesVersion, data.minutes_id, MinutesVersion.meeting_id == meeting_id)
        if meeting.status != "completed" or not minute.confirmed_at:
            raise HTTPException(409, "任务须来自已确认的会议纪要")
        if data.decision_index >= len(minute.body["decisions"]):
            raise HTTPException(422, "未找到该项会议决定")
        if data.segment_index is not None:
            await self.transcript_origin(meeting_id, minute.transcript_id)
            if not any(segment["index"] == data.segment_index for segment in minute.source):
                raise HTTPException(422, "请选择纪要引用的转写片段")
        await self.validate_assignment(meeting_id, resource.id, data)
        row = DecisionTask(
            tenant_id=self.tenant_id,
            meeting_id=meeting_id,
            **data.model_dump(),
            created_at=utcnow(),
            created_by=self.user_id,
            status="assigned",
            revision=0,
            attempt=1,
            deadline_cycle=1,
            last_due_notice=0,
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(row)
        await self.flush()
        self.event(row, "assign", data.instruction)
        self.notify(row, "assigned", row.assignee_id, row.reviewer_id)
        return self.summary(row)

    @staticmethod
    def available_actions(row, user_id, manages, attends):
        result = []
        if attends and row.assignee_id == user_id:
            result.extend(ASSIGNEE_ACTIONS.get(row.status, ()))
        if attends and row.reviewer_id == user_id and row.status == "pending_review":
            result.extend(("return", "close"))
        if manages and row.status != "closed":
            result.append("remind")
        return result

    async def list_tasks(self, meeting_id, offset, status, mine):
        meeting, resource = await self.meeting(meeting_id)
        manages = await self.authorize(MEETING_MANAGE, resource.id)
        query = self.decision_rows(meeting_id)
        if mine or not manages:
            query = query.where(self.task_roles())
        if status == "overdue":
            query = query.where(DecisionTask.status != "closed", DecisionTask.due_on < hospital_date(utcnow()))
        elif status:
            query = query.where(DecisionTask.status == status)
        rows = list(await self.db.scalars(query.order_by(DecisionTask.due_on, DecisionTask.id).offset(offset).limit(PAGE_SIZE + 1)))
        return {"items": [self.summary(row) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE, "can_create": manages and meeting.status == "completed"}

    def task_events(self, task):
        return select(DecisionEvent).where(DecisionEvent.tenant_id == self.tenant_id, DecisionEvent.task_id == task.id)

    async def task_detail(self, meeting_id, task_id, offset):
        row, _, manages, attends = await self.task_context(meeting_id, task_id)
        minute = await self.scoped(MinutesVersion, row.minutes_id, MinutesVersion.meeting_id == meeting_id)
        segment = None
        if row.segment_index is not None:
            try:
                recording_id = await self.transcript_origin(meeting_id, minute.transcript_id)
            except HTTPException as exc:
                if exc.status_code not in {404, 409}:
                    raise
            else:
                segment = next(item for item in minute.source if item["index"] == row.segment_index)
                segment = dict(segment, recording_id=recording_id, transcript_id=minute.transcript_id)
        events = list(await self.db.scalars(self.task_events(row).order_by(DecisionEvent.revision.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        proof_ids = [event.snapshot["evidence_id"] for event in events[:PAGE_SIZE] if "evidence_id" in event.snapshot]
        proof_views = await self.references_view(list(await self.db.scalars(self.reference_query(PROOF, [row.id]).where(EvidenceReference.id.in_(proof_ids)))))
        proofs = {proof["id"]: proof for proof in proof_views}
        people = dict(
            (
                await self.db.execute(
                    select(UserModel.id, UserModel.name).where(
                        UserModel.tenant_id == self.tenant_id,
                        UserModel.id.in_({row.assignee_id, row.reviewer_id}),
                    )
                )
            ).all()
        )
        return dict(
            self.summary(row),
            source={"minutes_number": minute.number, "decision": minute.body["decisions"][row.decision_index], "segment": segment},
            assignee_name=people.get(row.assignee_id),
            reviewer_name=people.get(row.reviewer_id),
            actions=self.available_actions(row, self.user_id, manages, attends),
            can_reassign=manages and row.status != "closed",
            history=[dict(public(event, "id", "revision", "action", "note", "actor_id", "created_at"), proof=proofs.get(event.snapshot.get("evidence_id"))) for event in events[:PAGE_SIZE]],
            has_more=len(events) > PAGE_SIZE,
        )

    async def act_task(self, meeting_id, task_id, data):
        row, resource, manages, attends = await self.task_context(meeting_id, task_id, lock=True)
        self.require_revision(row, data.revision)
        action = data.action
        if action not in self.available_actions(row, self.user_id, manages, attends):
            raise HTTPException(409, "当前状态或责任关系不允许此操作")
        snapshot = {"attempt": row.attempt}
        row.revision += 1
        if action == "submit":
            if not await self.person_has_access(row.reviewer_id, resource.id, ATTEND, VIEW):
                raise HTTPException(409, "复核人当前无办理权限")
            if data.evidence:
                proof = await self.new_reference(PROOF, row.id, data.evidence, f"submit:{row.revision}", row.attempt)
                snapshot["evidence_id"] = proof["id"]
            row.status = "pending_review"
            self.notify(row, "submitted", row.reviewer_id)
        elif action in {"return", "close", "withdraw"}:
            submitted = await self.db.scalar(
                self.task_events(row)
                .where(
                    DecisionEvent.action == "submit",
                )
                .order_by(DecisionEvent.revision.desc())
                .limit(1)
            )
            if submitted is None or submitted.snapshot["attempt"] != row.attempt:
                raise HTTPException(409, "未找到本次成果提交")
            snapshot["submission_id"] = submitted.id
            if action == "close":
                if submitted.actor_id == self.user_id:
                    raise HTTPException(403, "复核人须与提交人不同")
                evidence_id = submitted.snapshot.get("evidence_id")
                if evidence_id:
                    evidence = await self.db.scalar(self.reference_query(PROOF, [row.id]).where(EvidenceReference.id == evidence_id))
                    if evidence is None or await self.source(evidence.source_version_id, chunk=bool(evidence.location)) is None:
                        raise HTTPException(409, "提交的档案证据当前不可调阅，请退回后处理")
                row.status, row.closed_at = "closed", utcnow()
                self.notify(row, "closed", row.assignee_id, row.created_by)
            else:
                row.status = "in_progress"
                row.attempt += 1
                self.notify(row, action, row.assignee_id, row.reviewer_id)
        elif action in {"start", "progress"}:
            row.status = "in_progress"
        elif action == "remind":
            self.notify(row, "remind", row.reviewer_id if row.status == "pending_review" else row.assignee_id)
        self.event(row, action, data.note, snapshot)
        return self.summary(row)

    async def reassign(self, meeting_id, task_id, data):
        row, resource, _, _ = await self.task_context(meeting_id, task_id, lock=True, manage=True)
        self.require_revision(row, data.revision)
        if row.status == "closed":
            raise HTTPException(409, "已完成任务不可改派")
        await self.validate_assignment(meeting_id, resource.id, data)
        prior = public(row, "assignee_id", "reviewer_id", "due_on", "status", "attempt")
        prior["due_on"] = prior["due_on"].isoformat()
        changed_people = (row.assignee_id, row.reviewer_id) != (data.assignee_id, data.reviewer_id)
        if changed_people or row.due_on != data.due_on:
            row.deadline_cycle += 1
            row.last_due_notice = 0
        if changed_people:
            row.status = "assigned"
            row.attempt += 1
        row.assignee_id, row.reviewer_id, row.due_on = data.assignee_id, data.reviewer_id, data.due_on
        row.revision += 1
        self.event(row, "reassign", data.note, prior)
        self.notify(row, "reassigned", row.assignee_id, row.reviewer_id)
        return self.summary(row)

    async def inbox(self, offset, unread):
        query = (
            select(DecisionNotice, DecisionTask)
            .join(
                DecisionTask,
                (DecisionTask.id == DecisionNotice.task_id) & (DecisionTask.tenant_id == DecisionNotice.tenant_id),
            )
            .where(DecisionNotice.tenant_id == self.tenant_id, DecisionNotice.recipient_id == self.user_id)
        )
        if unread:
            query = query.where(DecisionNotice.read_at.is_(None))
        rows = (await self.db.execute(query.order_by(DecisionNotice.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        items = []
        for notice, task in rows[:PAGE_SIZE]:
            item = public(notice, "id", "kind", "delivered_at", "read_at")
            try:
                await self.task_context(task.meeting_id, task.id)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                item.update(meeting_id=None, task_id=None, title=None)
            else:
                item.update(meeting_id=task.meeting_id, task_id=task.id, title=task.title)
            items.append(item)
        return {"items": items, "has_more": len(rows) > PAGE_SIZE}

    async def read_notice(self, notice_id):
        row = await self.db.scalar(
            select(DecisionNotice)
            .where(
                DecisionNotice.tenant_id == self.tenant_id,
                DecisionNotice.id == notice_id,
                DecisionNotice.recipient_id == self.user_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise HTTPException(404, "未找到通知")
        if row.read_at is None:
            row.read_at = utcnow()
        return public(row, "id", "read_at")
