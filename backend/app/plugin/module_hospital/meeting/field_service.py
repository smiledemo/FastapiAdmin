"""Mobile field work and affirmative responses to schedule changes."""

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from app.api.v1.module_system.user.model import UserModel

from ..access import MEETING_MANAGE, utcnow
from ..model import Campus
from ..service import public
from .decision_model import DecisionTask
from .decision_service import MeetingDecisionService
from .field_model import FieldArrival
from .model import Meeting, MeetingParticipant
from .schedule_model import FieldScheduleNotice, FieldScheduleVersion
from .schedule_service import ScheduleService
from .service import ATTEND, PAGE_SIZE, VIEW

FIELD_STATES = ("scheduled", "in_progress")
NOTICE_FIELDS = ("id", "created_at", "read_at", "response", "response_note", "responded_at", "reminded_at", "escalated_at")


class FieldService(ScheduleService):
    async def mobile_meetings(self, offset):
        query = (
            self.meeting_rows()
            .add_columns(MeetingParticipant)
            .join(
                MeetingParticipant,
                and_(MeetingParticipant.tenant_id == Meeting.tenant_id, MeetingParticipant.meeting_id == Meeting.id),
            )
            .where(
                MeetingParticipant.user_id == self.user_id,
                Meeting.status.in_(FIELD_STATES),
                await self.scope_query(VIEW),
                await self.scope_query(ATTEND),
            )
            .order_by(Meeting.starts_at, Meeting.id)
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        rows = (await self.db.execute(query)).all()
        items = [
            dict(self.meeting_data(meeting, resource), attendance=self.attendance_data(person), can_check_in=meeting.status == "in_progress" and person.status == "pending")
            for meeting, resource, person in rows[:PAGE_SIZE]
        ]
        return {"items": items, "has_more": len(rows) > PAGE_SIZE}

    async def mobile_decisions(self, offset):
        query = (
            self.meeting_rows()
            .add_columns(DecisionTask)
            .join(DecisionTask, and_(DecisionTask.tenant_id == Meeting.tenant_id, DecisionTask.meeting_id == Meeting.id))
            .where(
                self.on_roster(),
                await self.scope_query(VIEW),
                await self.scope_query(ATTEND),
                or_(
                    and_(DecisionTask.assignee_id == self.user_id, DecisionTask.status.in_(("assigned", "in_progress"))),
                    and_(DecisionTask.reviewer_id == self.user_id, DecisionTask.status == "pending_review"),
                ),
            )
            .order_by(DecisionTask.due_on, DecisionTask.id)
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        rows = (await self.db.execute(query)).all()
        return {
            "items": [dict(MeetingDecisionService.summary(task), meeting_title=resource.name, reviewing=task.reviewer_id == self.user_id) for _, resource, task in rows[:PAGE_SIZE]],
            "has_more": len(rows) > PAGE_SIZE,
        }

    async def field_assignments(self, meeting_id):
        meeting, _ = await self.meeting(meeting_id, ATTEND)
        if meeting.status not in FIELD_STATES:
            return []
        if not await self.is_member(meeting.id):
            raise HTTPException(404, "未找到您的现场任务")
        version = await self.current_schedule(meeting_id)
        if not version:
            return []
        arrivals = await self.db.scalars(select(FieldArrival).where(FieldArrival.tenant_id == self.tenant_id, FieldArrival.version_id == version.id, FieldArrival.user_id == self.user_id))
        received = {row.task_key: public(row, "arrived_at")["arrived_at"] for row in arrivals}
        sites = {site["key"]: site for site in version.plan["sites"]}
        campus_names = dict((await self.db.execute(select(Campus.id, Campus.name).where(Campus.tenant_id == self.tenant_id, Campus.id.in_({site["campus_id"] for site in sites.values()})))).all())
        items = []
        for task in version.plan["tasks"]:
            staff = next((row for row in task["staff"] if row["user_id"] == self.user_id), None)
            if task["start"] and staff:
                arrived_at = received.get(task["key"])
                site = sites.get(task["site"])
                items.append(
                    {
                        "version": version.number,
                        "key": task["key"],
                        "title": task["title"],
                        "start": task["start"],
                        "minutes": task["minutes"],
                        "site": site["name"] if site else None,
                        "campus": campus_names.get(site["campus_id"]) if site else None,
                        "mode": staff["mode"],
                        "arrived_at": arrived_at,
                        "can_arrive": not arrived_at and staff["mode"] == "onsite" and self.arrival_window(task),
                    }
                )
        return sorted(items, key=lambda row: row["start"])

    async def is_member(self, meeting_id):
        return await self.db.scalar(self.roster_query(meeting_id).with_only_columns(MeetingParticipant.id).where(MeetingParticipant.user_id == self.user_id))

    async def current_schedule(self, meeting_id):
        return await self.db.scalar(self.schedule_rows(meeting_id).where(FieldScheduleVersion.active.is_(True)).execution_options(populate_existing=True))

    @staticmethod
    def arrival_window(task):
        start = datetime.fromisoformat(task["start"]).replace(tzinfo=None)
        now = utcnow()
        return start - timedelta(minutes=30) <= now < start + timedelta(minutes=task["minutes"])

    async def arrive(self, meeting_id, number, task_key):
        meeting, _ = await self.meeting(meeting_id, ATTEND, lock=True)
        version = await self.current_schedule(meeting_id)
        if not version or version.number != number or meeting.status not in FIELD_STATES:
            raise HTTPException(409, "现场日程已变更，请刷新")
        task = next((row for row in version.plan["tasks"] if row["key"] == task_key and row["start"]), None)
        if not task or not await self.is_member(meeting_id) or not any(row["user_id"] == self.user_id and row["mode"] == "onsite" for row in task["staff"]):
            raise HTTPException(404, "未找到您的到场任务")
        row = await self.db.scalar(
            select(FieldArrival).where(FieldArrival.tenant_id == self.tenant_id, FieldArrival.version_id == version.id, FieldArrival.task_key == task_key, FieldArrival.user_id == self.user_id)
        )
        if row:
            return public(row, "arrived_at")
        if not self.arrival_window(task):
            raise HTTPException(409, "请在任务开始前 30 分钟至结束前确认到场")
        row = FieldArrival(tenant_id=self.tenant_id, version_id=version.id, task_key=task_key, user_id=self.user_id, arrived_at=utcnow())
        self.db.add(row)
        self.audit("meeting.field.arrive", meeting_id, schedule_id=version.id, task_key=task_key)
        return public(row, "arrived_at")

    def notice_query(self):
        return (
            select(FieldScheduleNotice, FieldScheduleVersion)
            .join(FieldScheduleVersion, and_(FieldScheduleVersion.tenant_id == FieldScheduleNotice.tenant_id, FieldScheduleVersion.id == FieldScheduleNotice.version_id))
            .where(FieldScheduleNotice.tenant_id == self.tenant_id)
        )

    async def reply(self, notice_id, data):
        key = self.notice_query().where(FieldScheduleNotice.id == notice_id, FieldScheduleNotice.user_id == self.user_id)
        match = (await self.db.execute(key)).one_or_none()
        if not match:
            raise HTTPException(404, "未找到您的调度通知")
        meeting, _ = await self.meeting(match[1].meeting_id, ATTEND, lock=True)
        if not await self.is_member(meeting.id):
            raise HTTPException(404, "未找到您的调度通知")
        row, version = (await self.db.execute(key.with_for_update(of=FieldScheduleNotice).execution_options(populate_existing=True))).one()
        if row.response:
            if row.response == data.response and row.response_note == data.note:
                return public(row, *NOTICE_FIELDS)
            raise HTTPException(409, "此版本已回执，请联系统筹员调整")
        if not version.active or meeting.status not in FIELD_STATES:
            raise HTTPException(409, "仅可回执当前生效的现场日程")
        if data.response == "unavailable" and not data.note.strip():
            raise HTTPException(422, "请填写无法执行的原因")
        row.response, row.response_note, row.responded_at = data.response, data.note, utcnow()
        row.read_at = row.read_at or row.responded_at
        row.followup_read_at = row.responded_at
        self.audit("meeting.dispatch.reply", meeting.id, notice_id=row.id, response=row.response)
        return public(row, *NOTICE_FIELDS)

    async def dispatch_status(self, meeting_id, number, offset):
        meeting, _ = await self.meeting(meeting_id, MEETING_MANAGE)
        version = await self.db.scalar(self.schedule_rows(meeting_id).where(FieldScheduleVersion.number == number))
        if version is None:
            raise HTTPException(404, "未找到排程版本")
        rows = (
            await self.db.execute(
                select(FieldScheduleNotice, UserModel.name)
                .join(UserModel, and_(UserModel.id == FieldScheduleNotice.user_id, UserModel.tenant_id == FieldScheduleNotice.tenant_id))
                .where(FieldScheduleNotice.tenant_id == self.tenant_id, FieldScheduleNotice.version_id == version.id)
                .order_by(FieldScheduleNotice.id)
                .offset(offset)
                .limit(PAGE_SIZE + 1)
            )
        ).all()
        arrivals = await self.db.scalars(select(FieldArrival).where(FieldArrival.tenant_id == self.tenant_id, FieldArrival.version_id == version.id).order_by(FieldArrival.arrived_at))
        return {
            "items": [dict(public(row, "user_id", *NOTICE_FIELDS), name=name) for row, name in rows[:PAGE_SIZE]],
            "has_more": len(rows) > PAGE_SIZE,
            "can_followup": version.active and meeting.status in FIELD_STATES,
            "arrivals": [public(row, "user_id", "task_key", "arrived_at") for row in arrivals],
        }

    async def followup(self, meeting_id, notice_id, data):
        meeting, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        match = (
            await self.db.execute(
                self.notice_query()
                .where(FieldScheduleNotice.id == notice_id, FieldScheduleVersion.meeting_id == meeting_id)
                .with_for_update(of=FieldScheduleNotice)
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if match is None:
            raise HTTPException(404, "未找到调度通知")
        row, version = match
        member = await self.db.scalar(self.roster_query(meeting_id).with_only_columns(MeetingParticipant.id).where(MeetingParticipant.user_id == row.user_id))
        if not member or not await self.person_has_access(row.user_id, resource.id, ATTEND, VIEW):
            raise HTTPException(409, "收件人已无参会权限")
        if not version.active or meeting.status not in FIELD_STATES or row.response == "confirmed":
            raise HTTPException(409, "当前通知无需继续督办")
        field = "reminded_at" if data.action == "remind" else "escalated_at"
        if getattr(row, field) is None:
            setattr(row, field, utcnow())
            self.audit("meeting.dispatch." + data.action, meeting_id, notice_id=row.id, recipient_id=row.user_id, reason=data.reason)
        return public(row, *NOTICE_FIELDS)
