"""Version and publish manually arranged field schedules."""

from datetime import UTC, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, or_, select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.user.model import UserModel

from ..access import MEETING_MANAGE, utcnow
from ..archive.service import digest
from ..model import Campus
from ..service import public
from .decision_model import DecisionTask
from .field_model import FieldArrival
from .model import Meeting, MeetingParticipant
from .schedule_model import FieldScheduleNotice, FieldScheduleSlot, FieldScheduleVersion
from .schedule_schema import SchedulePlan
from .schedule_validation import Slot, resource_conflicts, validate_plan
from .service import ATTEND, PAGE_SIZE, VIEW, MeetingService


class ScheduleService(MeetingService):
    def schedule_rows(self, meeting_id):
        return select(FieldScheduleVersion).where(
            FieldScheduleVersion.tenant_id == self.tenant_id,
            FieldScheduleVersion.meeting_id == meeting_id,
        )

    async def schedule_options(self, meeting_id):
        _, resource = await self.meeting(meeting_id, MEETING_MANAGE)
        rows = (
            await self.db.execute(
                self.roster_query(meeting_id)
                .add_columns(UserModel.name)
                .join(
                    UserModel,
                    and_(UserModel.id == MeetingParticipant.user_id, UserModel.tenant_id == MeetingParticipant.tenant_id),
                )
                .order_by(UserModel.name, UserModel.id)
            )
        ).all()
        members = [{"id": row.user_id, "name": name} for row, name in rows if await self.person_has_access(row.user_id, resource.id, ATTEND, VIEW)]
        campuses = await self.db.scalars(select(Campus).where(Campus.tenant_id == self.tenant_id, Campus.active.is_(True)).order_by(Campus.id))
        decisions = await self.db.scalars(select(DecisionTask).where(DecisionTask.tenant_id == self.tenant_id, DecisionTask.meeting_id == meeting_id).order_by(DecisionTask.id.desc()).limit(100))
        return {"members": members, "campuses": [public(row, "id", "name") for row in campuses], "decisions": [public(row, "id", "title") for row in decisions]}

    @staticmethod
    def schedule_metadata(row):
        return public(row, "id", "number", "active", "reason", "created_by", "created_at")

    async def get_schedule(self, meeting_id, number=None):
        meeting, resource = await self.meeting(meeting_id)
        manages = await self.authorize(MEETING_MANAGE, resource.id)
        if number is not None and not manages:
            raise HTTPException(404, "未找到可查看的排程版本")
        query = self.schedule_rows(meeting_id)
        row = await self.db.scalar(query.where(FieldScheduleVersion.number == number if number is not None else FieldScheduleVersion.active.is_(True)))
        if row is None and number is not None:
            raise HTTPException(404, "未找到排程版本")
        plan = row.plan if row else SchedulePlan().model_dump(mode="json")
        if not manages:
            tasks = [task for task in plan["tasks"] if meeting.status != "cancelled" and task["start"] and any(person["user_id"] == self.user_id for person in task["staff"])]
            keys = {task["key"] for task in tasks}
            venues = {task["site"] for task in tasks}
            plan = {
                "tasks": [
                    dict(task, staff=[person for person in task["staff"] if person["user_id"] == self.user_id], predecessors=[key for key in task["predecessors"] if key in keys], decision_id=None)
                    for task in tasks
                ],
                "sites": [dict(site, windows=[]) for site in plan["sites"] if site["key"] in venues],
                "availability": [],
                "travel": [],
                "default_travel_minutes": 0,
            }
        return {
            "version": (self.schedule_metadata(row) if manages else public(row, "number", "active", "created_at")) if row else None,
            "plan": plan,
            "can_manage": manages and meeting.status != "cancelled",
            "can_view_history": manages,
            "cancelled": meeting.status == "cancelled",
        }

    async def schedule_history(self, meeting_id, offset):
        await self.meeting(meeting_id, MEETING_MANAGE)
        rows = list(await self.db.scalars(self.schedule_rows(meeting_id).order_by(FieldScheduleVersion.number.desc()).offset(offset).limit(PAGE_SIZE + 1)))
        return {"items": [self.schedule_metadata(row) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}

    async def validate_schedule(self, meeting_id, resource, plan):
        issues, slots, order = validate_plan(plan)
        campus_ids = {site.campus_id for site in plan.sites} | {campus for line in plan.travel for campus in (line.from_campus, line.to_campus)}
        campuses = set(
            await self.db.scalars(
                select(Campus.id).where(
                    Campus.tenant_id == self.tenant_id,
                    Campus.active.is_(True),
                    Campus.id.in_(campus_ids),
                )
            )
        )
        issues.extend({"code": "unknown_campus", "campus_id": key} for key in sorted(campus_ids - campuses))
        people = {staff.user_id for task in plan.tasks for staff in task.staff} | {row.user_id for row in plan.availability}
        roster = set(await self.db.scalars(self.roster_query(meeting_id).with_only_columns(MeetingParticipant.user_id)))
        for user_id in sorted(people):
            if user_id not in roster or not await self.person_has_access(user_id, resource.id, ATTEND, VIEW):
                issues.append({"code": "unavailable_person", "person_id": user_id})
        decision_ids = {row.decision_id for row in plan.tasks if row.decision_id}
        decisions = set(
            await self.db.scalars(
                select(DecisionTask.id).where(
                    DecisionTask.tenant_id == self.tenant_id,
                    DecisionTask.meeting_id == meeting_id,
                    DecisionTask.id.in_(decision_ids),
                )
            )
        )
        issues.extend({"code": "unknown_decision", "task": task.key} for task in plan.tasks if task.decision_id and task.decision_id not in decisions)
        external = await self.other_slots(meeting_id, slots)
        issues.extend(resource_conflicts(slots + external))
        return {"conflicts": issues[:500], "order": order}, slots

    async def other_slots(self, meeting_id, slots):
        if not slots:
            return []
        pad = timedelta(minutes=480)
        begin = min(row.start for row in slots).replace(tzinfo=None) - pad
        end = max(row.end for row in slots).replace(tzinfo=None) + pad
        rows = (
            await self.db.execute(
                select(FieldScheduleSlot, FieldScheduleVersion)
                .join(
                    FieldScheduleVersion,
                    and_(
                        FieldScheduleVersion.tenant_id == FieldScheduleSlot.tenant_id,
                        FieldScheduleVersion.id == FieldScheduleSlot.version_id,
                    ),
                )
                .join(Meeting, and_(Meeting.tenant_id == FieldScheduleVersion.tenant_id, Meeting.id == FieldScheduleVersion.meeting_id))
                .where(
                    FieldScheduleSlot.tenant_id == self.tenant_id,
                    FieldScheduleVersion.active.is_(True),
                    FieldScheduleVersion.meeting_id != meeting_id,
                    Meeting.status != "cancelled",
                    FieldScheduleSlot.resource_key.in_({slot.resource_key for slot in slots}),
                    FieldScheduleSlot.starts_at < end,
                    FieldScheduleSlot.ends_at > begin,
                )
            )
        ).all()
        plans = {}
        result = []
        for slot, version in rows:
            if version.id not in plans:
                plans[version.id] = SchedulePlan.model_validate(version.plan)
            result.append(
                Slot(
                    slot.resource_key,
                    slot.task_key,
                    slot.campus_id,
                    slot.starts_at.replace(tzinfo=UTC),
                    slot.ends_at.replace(tzinfo=UTC),
                    plans[version.id],
                    external=True,
                )
            )
        return result

    async def check_schedule(self, meeting_id, plan):
        _, resource = await self.meeting(meeting_id, MEETING_MANAGE)
        result, _ = await self.validate_schedule(meeting_id, resource, plan)
        return result

    async def save_schedule(self, meeting_id, data, key):
        # Serialize releases sharing personnel and venues across meetings of the same hospital.
        await self.meeting(meeting_id, MEETING_MANAGE)
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
        meeting, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            self.schedule_rows(meeting_id).where(
                FieldScheduleVersion.created_by == self.user_id,
                FieldScheduleVersion.request_key == key,
            )
        )
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一份现场排程")
            return self.schedule_metadata(prior)
        if meeting.status == "cancelled":
            raise HTTPException(409, "已取消的会议不可调整排程")
        active = await self.db.scalar(self.schedule_rows(meeting_id).where(FieldScheduleVersion.active.is_(True)))
        current = active.number if active else 0
        if current != data.base_version:
            raise HTTPException(409, "排程已有新版本，请刷新后调整")
        result, slots = await self.validate_schedule(meeting_id, resource, data)
        if result["conflicts"]:
            raise HTTPException(409, "排程存在冲突，请先检查并调整")
        plan = data.model_dump(mode="json", exclude={"base_version", "reason"})
        if active:
            active.active = False
            await self.flush()
        row = FieldScheduleVersion(
            tenant_id=self.tenant_id,
            meeting_id=meeting_id,
            number=current + 1,
            active=True,
            plan=plan,
            reason=data.reason,
            request_key=key,
            request_digest=fingerprint,
            created_by=self.user_id,
            created_at=utcnow(),
        )
        self.db.add(row)
        await self.flush()
        self.db.add_all(
            FieldScheduleSlot(
                tenant_id=self.tenant_id,
                version_id=row.id,
                task_key=slot.task_key,
                resource_key=slot.resource_key,
                campus_id=slot.campus_id,
                starts_at=slot.start.replace(tzinfo=None),
                ends_at=slot.end.replace(tzinfo=None),
            )
            for slot in slots
        )
        recipients = self.changed_people(active.plan if active else {"tasks": [], "sites": []}, plan)
        if active and meeting.status in {"scheduled", "in_progress"}:
            pending = await self.db.scalars(
                select(FieldScheduleNotice.user_id).where(FieldScheduleNotice.tenant_id == self.tenant_id, FieldScheduleNotice.version_id == active.id, FieldScheduleNotice.response.is_(None))
            )
            recipients.update(pending)
            await self.carry_arrivals(active, row)
        self.db.add_all(FieldScheduleNotice(tenant_id=self.tenant_id, version_id=row.id, user_id=user_id, created_at=utcnow()) for user_id in recipients)
        self.audit("meeting.schedule.save", meeting_id, schedule_id=row.id, number=row.number, affected=len(recipients))
        return self.schedule_metadata(row)

    @staticmethod
    def scheduled_tasks(plan):
        sites = {site["key"]: (site["name"], site["campus_id"]) for site in plan["sites"]}
        return {task["key"]: (task, sites.get(task["site"])) for task in plan["tasks"] if task["start"]}

    @classmethod
    def changed_people(cls, before, after):
        old, new = cls.scheduled_tasks(before), cls.scheduled_tasks(after)
        recipients = set()
        for key in old.keys() | new.keys():
            if old.get(key) != new.get(key):
                for view in (old.get(key), new.get(key)):
                    if view:
                        recipients.update(person["user_id"] for person in view[0]["staff"])
        return recipients

    async def carry_arrivals(self, previous, current):
        old, new = self.scheduled_tasks(previous.plan), self.scheduled_tasks(current.plan)
        unchanged = [key for key in old if old[key] == new.get(key)]
        if not unchanged:
            return
        rows = await self.db.scalars(select(FieldArrival).where(FieldArrival.tenant_id == self.tenant_id, FieldArrival.version_id == previous.id, FieldArrival.task_key.in_(unchanged)))
        self.db.add_all(FieldArrival(tenant_id=self.tenant_id, version_id=current.id, task_key=row.task_key, user_id=row.user_id, arrived_at=row.arrived_at) for row in rows)

    async def schedule_inbox(self, offset, unread):
        query = (
            select(FieldScheduleNotice, FieldScheduleVersion)
            .join(
                FieldScheduleVersion,
                and_(
                    FieldScheduleVersion.tenant_id == FieldScheduleNotice.tenant_id,
                    FieldScheduleVersion.id == FieldScheduleNotice.version_id,
                ),
            )
            .where(FieldScheduleNotice.tenant_id == self.tenant_id, FieldScheduleNotice.user_id == self.user_id)
        )
        notice = FieldScheduleNotice
        pending_followup = or_(*(and_(date.is_not(None), or_(notice.followup_read_at.is_(None), date > notice.followup_read_at)) for date in (notice.reminded_at, notice.escalated_at)))
        unseen = or_(notice.read_at.is_(None), pending_followup)
        if unread:
            query = query.where(unseen)
        attention = case(
            (and_(notice.escalated_at.is_not(None), or_(notice.reminded_at.is_(None), notice.escalated_at >= notice.reminded_at)), notice.escalated_at),
            (notice.reminded_at.is_not(None), notice.reminded_at),
            else_=notice.created_at,
        )
        rows = (await self.db.execute(query.add_columns(unseen.label("unread")).order_by(attention.desc(), notice.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        items = []
        for notice, version, is_unread in rows[:PAGE_SIZE]:
            item = dict(public(notice, "id", "created_at", "read_at", "response", "responded_at", "reminded_at", "escalated_at"), unread=is_unread)
            try:
                meeting, resource = await self.meeting(version.meeting_id)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                item.update(meeting_id=None, title=None, number=None, needs_reply=False)
            else:
                needs_reply = version.active and not notice.response and meeting.status in {"scheduled", "in_progress"}
                item.update(meeting_id=version.meeting_id, title=resource.name, number=version.number, needs_reply=needs_reply and await self.authorize(ATTEND, resource.id))
            items.append(item)
        return {"items": items, "has_more": len(rows) > PAGE_SIZE}

    async def read_schedule_notice(self, notice_id):
        row = await self.db.scalar(
            select(FieldScheduleNotice)
            .where(
                FieldScheduleNotice.tenant_id == self.tenant_id,
                FieldScheduleNotice.user_id == self.user_id,
                FieldScheduleNotice.id == notice_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise HTTPException(404, "未找到排程通知")
        if row.read_at is None:
            row.read_at = utcnow()
        latest = max((value for value in (row.reminded_at, row.escalated_at) if value is not None), default=None)
        if latest and (not row.followup_read_at or row.followup_read_at < latest):
            row.followup_read_at = utcnow()
        return public(row, "id", "read_at")
