"""Plan meetings and preserve attendance, field notes and fixed archive references."""

from collections import defaultdict
from datetime import UTC
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from app.api.v1.module_platform.tenant.model import TenantModel
from app.api.v1.module_system.dept.model import DeptModel
from app.api.v1.module_system.user.model import UserModel

from ..access import MEETING_MANAGE, MEETING_TRANSCRIBE, utcnow
from ..archive.evidence import EvidenceService
from ..archive.evidence_model import EvidenceReference
from ..archive.service import digest
from ..assessment.model import AssessmentProject, AssessmentRound, RoundItem, Standard, StandardNode
from ..assessment.remediation import AssessmentWorkflowService
from ..assessment.review_model import AssessmentIssue
from ..model import Campus, Organisation, Resource
from ..service import public
from .model import Meeting, MeetingParticipant, MeetingRecord

VIEW = "meeting:view"
ATTEND = "meeting:attend"
RECORD = "meeting:record"
MEETING_ATTACHMENT = "meeting"
RECORD_ATTACHMENT = "meeting_record"
PAGE_SIZE = 50
PLANNING = {"draft", "scheduled"}
TRANSITIONS = {
    "draft": {"schedule": "scheduled", "cancel": "cancelled"},
    "scheduled": {"start": "in_progress", "cancel": "cancelled"},
    "in_progress": {"finish": "completed"},
}


class MeetingService(EvidenceService):
    def assessments(self):
        return AssessmentWorkflowService(self.db, self.tenant_id, self.user_id, self.storage)

    async def setup_grants(self):
        return [row for row in await self.grants(MEETING_MANAGE) if row.effect == "allow" and row.scope in {"hospital", "department", "campus"}]

    async def options(self):
        grants = await self.setup_grants()
        departments, campuses = [], []
        if grants:
            query = (
                select(DeptModel)
                .join(Organisation, and_(Organisation.tenant_id == DeptModel.tenant_id, Organisation.dept_id == DeptModel.id))
                .where(DeptModel.tenant_id == self.tenant_id, DeptModel.status == 0, DeptModel.is_deleted.is_(False))
            )
            if all(row.scope == "department" for row in grants):
                query = query.where(DeptModel.id.in_({row.scope_id for row in grants}))
            departments = [public(row, "id", "name") for row in await self.db.scalars(query.order_by(DeptModel.name, DeptModel.id))]
            campuses = [
                public(row, "id", "name")
                for row in await self.db.scalars(
                    select(Campus)
                    .where(
                        Campus.tenant_id == self.tenant_id,
                        Campus.active.is_(True),
                    )
                    .order_by(Campus.name, Campus.id)
                )
            ]
        return {
            "can_create": bool(grants),
            "departments": departments,
            "campuses": campuses,
            "max_classification": max((row.max_classification for row in grants), default=0),
        }

    def roster_query(self, meeting_id):
        return select(MeetingParticipant).where(
            MeetingParticipant.tenant_id == self.tenant_id,
            MeetingParticipant.meeting_id == meeting_id,
        )

    def meeting_rows(self):
        return (
            select(Meeting, Resource)
            .join(
                Resource,
                and_(Resource.tenant_id == Meeting.tenant_id, Resource.id == Meeting.resource_id),
            )
            .where(Meeting.tenant_id == self.tenant_id)
        )

    def on_roster(self):
        return self.roster_query(Meeting.id).where(MeetingParticipant.user_id == self.user_id).exists()

    async def meeting(self, meeting_id, action=VIEW, *, lock=False):
        query = (await self.visible_meetings()).where(Meeting.id == meeting_id)
        if action != VIEW:
            query = query.where(await self.scope_query(action))
        if lock:
            query = query.with_for_update(of=Meeting).execution_options(populate_existing=True)
        result = (await self.db.execute(query)).one_or_none()
        if result is None:
            raise HTTPException(404, "未找到可办理的会议")
        row, resource = result
        if lock:
            if not await self.authorize(VIEW, resource.id) or (action != VIEW and not await self.authorize(action, resource.id)):
                raise HTTPException(404, "未找到可办理的会议")
            if not await self.authorize(MEETING_MANAGE, resource.id):
                member = await self.db.scalar(self.roster_query(row.id).where(MeetingParticipant.user_id == self.user_id))
                if member is None or resource.state == "draft":
                    raise HTTPException(404, "未找到可办理的会议")
        return row, resource

    @staticmethod
    def meeting_data(row, resource):
        return dict(
            public(row, "id", "location", "starts_at", "ends_at", "status", "revision", "opened_at", "ended_at"),
            title=resource.name,
            resource_id=resource.id,
            owner_dept_id=resource.owner_dept_id,
            campus_id=resource.campus_id,
            classification=resource.classification,
        )

    async def visible_meetings(self):
        return self.meeting_rows().where(
            await self.scope_query(VIEW),
            or_(
                await self.scope_query(MEETING_MANAGE),
                and_(Resource.state != "draft", self.on_roster()),
            ),
        )

    async def list_meetings(self, offset, status, mine):
        query = await self.visible_meetings()
        if status is not None:
            query = query.where(Meeting.status == status)
        if mine:
            query = query.where(self.on_roster())
        rows = (await self.db.execute(query.order_by(Meeting.starts_at.desc(), Meeting.id.desc()).offset(offset).limit(PAGE_SIZE + 1))).all()
        return {"items": [self.meeting_data(*row) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}

    async def linked_project(self, project_id):
        if project_id is None:
            return None
        business_type = await self.db.scalar(
            select(Standard.business_type)
            .join(AssessmentProject, and_(AssessmentProject.tenant_id == Standard.tenant_id, AssessmentProject.standard_id == Standard.id))
            .where(AssessmentProject.tenant_id == self.tenant_id, AssessmentProject.id == project_id)
        )
        if business_type is None:
            raise HTTPException(404, "未找到可关联的巡查或评审项目")
        project, resource, _ = await self.assessments().project(business_type, project_id)
        return {"id": project.id, "title": resource.name, "business_type": business_type}, resource

    @staticmethod
    def set_plan(row, data):
        row.location = data.location
        row.starts_at = data.starts_at.astimezone(UTC).replace(tzinfo=None)
        row.ends_at = data.ends_at.astimezone(UTC).replace(tzinfo=None)
        row.agenda = [item.model_dump() for item in data.agenda]

    async def create_meeting(self, data, key):
        if not await self.setup_grants():
            raise HTTPException(403, "缺少新建会议授权")
        await self.db.execute(select(TenantModel.id).where(TenantModel.id == self.tenant_id).with_for_update())
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            select(Meeting).where(
                Meeting.tenant_id == self.tenant_id,
                Meeting.created_by == self.user_id,
                Meeting.request_key == key,
            )
        )
        if prior:
            row, resource = await self.meeting(prior.id, MEETING_MANAGE)
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一场会议")
            return self.meeting_data(row, resource)
        if any(item.presenter_id for item in data.agenda):
            raise HTTPException(422, "请先保存会议并添加参会人，再为议程选择发言人")
        await self.department(data.owner_dept_id)
        if data.campus_id:
            await self.scoped(Campus, data.campus_id, Campus.active.is_(True))
        if data.project_id:
            _, project_resource = await self.linked_project(data.project_id)
            if data.classification < project_resource.classification:
                raise HTTPException(422, "会议密级不能低于关联项目")
        resource = Resource(
            tenant_id=self.tenant_id,
            kind="meeting",
            key=uuid4().hex,
            name=data.title,
            owner_dept_id=data.owner_dept_id,
            campus_id=data.campus_id,
            classification=data.classification,
            state="draft",
            created_by=self.user_id,
        )
        self.db.add(resource)
        await self.flush()
        if not await self.authorize(VIEW, resource.id) or not await self.authorize(MEETING_MANAGE, resource.id):
            raise HTTPException(403, "无权在选择的科室、院区或密级新建会议")
        row = Meeting(
            tenant_id=self.tenant_id,
            resource_id=resource.id,
            project_id=data.project_id,
            status="draft",
            revision=0,
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_digest=fingerprint,
        )
        self.set_plan(row, data)
        self.db.add(row)
        await self.flush()
        self.audit("meeting.create", row.id, project_id=data.project_id)
        return self.meeting_data(row, resource)

    @staticmethod
    def require_revision(row, revision):
        if row.revision != revision:
            raise HTTPException(409, "记录已更新，请刷新后重试")

    def require_planning(self, row, revision):
        self.require_revision(row, revision)
        if row.status not in PLANNING:
            raise HTTPException(409, "会议开始后计划和参会名单已固定")

    async def revise_plan(self, meeting_id, data):
        row, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        self.require_planning(row, data.revision)
        if row.status == "scheduled" and not data.agenda:
            raise HTTPException(422, "已排定会议须保留至少一项议程")
        ids = set(await self.db.scalars(self.roster_query(row.id).with_only_columns(MeetingParticipant.user_id)))
        if {item.presenter_id for item in data.agenda if item.presenter_id} - ids:
            raise HTTPException(422, "议程发言人须在参会名单中")
        resource.name = data.title
        self.set_plan(row, data)
        row.revision += 1
        self.audit("meeting.plan.update", row.id, revision=row.revision)
        return self.meeting_data(row, resource)

    async def eligible_people(self, meeting_id, after, keyword):
        _, resource = await self.meeting(meeting_id, MEETING_MANAGE)
        return await self.authorized_people(resource.id, ATTEND, after, keyword, include_self=True, view=VIEW)

    async def replace_roster(self, meeting_id, data):
        row, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        self.require_planning(row, data.revision)
        planned = {person.user_id: person for person in data.participants}
        if row.status == "scheduled" and not planned:
            raise HTTPException(422, "已排定会议须保留参会人")
        if {item["presenter_id"] for item in row.agenda if item["presenter_id"]} - planned.keys():
            raise HTTPException(422, "请先调整议程中已指定的发言人")
        current = {person.user_id: person for person in await self.db.scalars(self.roster_query(row.id))}
        for person in planned.values():
            if not await self.person_has_access(person.user_id, resource.id, ATTEND, VIEW):
                raise HTTPException(422, "参会人须具备查看及参加本会议的权限")
            old = current.get(person.user_id)
            if old is not None:
                old.role, old.required = person.role, person.required
            else:
                self.db.add(
                    MeetingParticipant(
                        tenant_id=self.tenant_id,
                        meeting_id=row.id,
                        user_id=person.user_id,
                        role=person.role,
                        required=person.required,
                        status="pending",
                        revision=0,
                    )
                )
        for user_id in current.keys() - planned.keys():
            await self.db.delete(current[user_id])
        row.revision += 1
        self.audit("meeting.roster.update", row.id, revision=row.revision, added=sorted(planned.keys() - current.keys()), removed=sorted(current.keys() - planned.keys()))
        return self.meeting_data(row, resource)

    async def transition(self, meeting_id, data):
        row, resource = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        self.require_revision(row, data.revision)
        next_state = TRANSITIONS.get(row.status, {}).get(data.action)
        if next_state is None:
            raise HTTPException(409, "当前会议状态不允许此操作")
        if data.action == "schedule":
            roster = list(await self.db.scalars(self.roster_query(row.id)))
            if not row.agenda or not roster:
                raise HTTPException(409, "请先保存议程和参会名单")
            for person in roster:
                if not await self.person_has_access(person.user_id, resource.id, ATTEND, VIEW):
                    raise HTTPException(409, "名单中存在授权已变化的参会人")
            resource.state = "published"
        elif data.action == "start":
            row.opened_at = utcnow()
        else:
            row.ended_at = utcnow()
            if resource.state != "draft":
                resource.state = "frozen"
        row.status = next_state
        row.revision += 1
        self.audit("meeting." + data.action, row.id, revision=row.revision, reason=data.reason)
        return self.meeting_data(row, resource)

    async def check_in(self, meeting_id):
        row, _ = await self.meeting(meeting_id, ATTEND, lock=True)
        person = await self.db.scalar(self.roster_query(row.id).where(MeetingParticipant.user_id == self.user_id))
        if person is None:
            raise HTTPException(404, "未找到您的参会记录")
        if person.status == "present":
            return self.attendance_data(person)
        if row.status != "in_progress" or person.status != "pending":
            raise HTTPException(409, "当前无法自助签到，请联系会议统筹员")
        self.record_attendance(row, person, "present", None)
        return self.attendance_data(person)

    async def correct_attendance(self, meeting_id, user_id, data):
        row, _ = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        person = await self.db.scalar(self.roster_query(row.id).where(MeetingParticipant.user_id == user_id))
        if person is None:
            raise HTTPException(404, "未找到参会记录")
        self.require_revision(person, data.revision)
        if row.status not in {"in_progress", "completed"}:
            raise HTTPException(409, "会议开始后才可登记或更正签到")
        if person.status == data.status:
            return self.attendance_data(person)
        self.record_attendance(row, person, data.status, data.reason)
        return self.attendance_data(person)

    def record_attendance(self, row, person, status, reason):
        previous = person.status
        person.status = status
        person.checked_at = utcnow() if status == "present" else None
        person.recorded_by, person.reason = self.user_id, reason
        person.revision += 1
        self.audit("meeting.attendance", row.id, participant_id=person.user_id, previous=previous, status=status, revision=person.revision, reason=reason)

    @staticmethod
    def attendance_data(person):
        return public(person, "user_id", "role", "required", "status", "checked_at", "recorded_by", "reason", "revision")

    async def detail(self, meeting_id):
        row, resource = await self.meeting(meeting_id)
        manages = await self.authorize(MEETING_MANAGE, resource.id)
        people = (
            await self.db.execute(
                self.roster_query(row.id)
                .add_columns(UserModel.name)
                .join(UserModel, and_(UserModel.id == MeetingParticipant.user_id, UserModel.tenant_id == MeetingParticipant.tenant_id))
                .order_by(MeetingParticipant.id)
            )
        ).all()
        roster = {person.user_id: person for person, _ in people}
        members = [
            dict(self.attendance_data(person), name=name) if manages or person.user_id == self.user_id else dict(public(person, "user_id", "role", "required"), name=name) for person, name in people
        ]
        try:
            project = await self.linked_project(row.project_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            project = None
        own = roster.get(self.user_id)
        return dict(
            self.meeting_data(row, resource),
            agenda=row.agenda,
            participants=members,
            project=project[0] if project else None,
            can_manage=manages,
            can_plan=manages and row.status in PLANNING,
            can_attach=manages and row.status in PLANNING | {"in_progress"},
            can_record=row.status == "in_progress" and (manages or (own is not None and await self.authorize(RECORD, resource.id))),
            can_access_recordings=await self.authorize(MEETING_TRANSCRIBE, resource.id),
            can_check_in=row.status == "in_progress" and own is not None and own.status == "pending" and await self.authorize(ATTEND, resource.id),
            actions=list(TRANSITIONS.get(row.status, {})) if manages else [],
        )

    def reference_query(self, kind, target_ids):
        return select(EvidenceReference).where(
            EvidenceReference.tenant_id == self.tenant_id,
            EvidenceReference.target_kind == kind,
            EvidenceReference.target_id.in_(target_ids),
        )

    async def references_view(self, rows):
        sources = await self.sources(
            {row.source_version_id for row in rows},
            {row.source_version_id for row in rows if row.location},
        )
        return [self.describe(row, sources.get(row.source_version_id), False) for row in rows]

    async def list_attachments(self, meeting_id, offset):
        row, _ = await self.meeting(meeting_id)
        rows = list(
            await self.db.scalars(
                self.reference_query(MEETING_ATTACHMENT, [row.id])
                .order_by(
                    EvidenceReference.id.desc(),
                )
                .offset(offset)
                .limit(PAGE_SIZE + 1)
            )
        )
        return {"items": await self.references_view(rows[:PAGE_SIZE]), "has_more": len(rows) > PAGE_SIZE}

    async def new_reference(self, kind, target_id, data, key, revision):
        source = await self.source(data.source_version_id, chunk=bool(data.chunk_key))
        if source is None:
            raise HTTPException(404, "未找到可关联的档案版本")
        approval, location = await self.source_provenance(data.source_version_id, data.chunk_key)
        row = EvidenceReference(
            tenant_id=self.tenant_id,
            target_kind=kind,
            target_id=target_id,
            target_revision=revision,
            source_version_id=data.source_version_id,
            source_approval_id=approval.id,
            location=location,
            reason=data.reason,
            status="confirmed",
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_digest=digest(data.model_dump(mode="json")),
        )
        self.db.add(row)
        await self.flush()
        return self.describe(row, source, False)

    async def attach(self, meeting_id, data, key):
        row, _ = await self.meeting(meeting_id, MEETING_MANAGE, lock=True)
        prior = await self.db.scalar(
            self.reference_query(MEETING_ATTACHMENT, [row.id]).where(
                EvidenceReference.created_by == self.user_id,
                EvidenceReference.request_key == key,
            )
        )
        if prior:
            if prior.request_digest != digest(data.model_dump(mode="json")):
                raise HTTPException(409, "幂等键已用于另一份附件")
            return (await self.references_view([prior]))[0]
        if row.status not in PLANNING | {"in_progress"}:
            raise HTTPException(409, "已结束或取消的会议附件已固定")
        result = await self.new_reference(MEETING_ATTACHMENT, row.id, data, key, row.revision)
        self.audit("meeting.attachment.add", row.id, reference_id=result["id"])
        return result

    async def record_links(self, project, data):
        if data.round_id is None:
            return
        if project is None:
            raise HTTPException(422, "会议须先关联巡查或评审项目")
        details, _ = project
        service = self.assessments()
        project_row, _, round_row, _, _ = await service.item_context(
            details["business_type"],
            details["id"],
            data.round_id,
            data.node_id,
        )
        if data.issue_id and not await self.db.scalar(
            service.project_issues(project_row.id, round_row.number)
            .with_only_columns(AssessmentIssue.id)
            .where(
                AssessmentIssue.id == data.issue_id,
                # A recurring issue keeps the original id and assessment clause.
                RoundItem.node_id == data.node_id,
            )
        ):
            raise HTTPException(404, "未找到该条目可关联的整改问题")

    async def add_record(self, meeting_id, data, key):
        row, resource = await self.meeting(meeting_id, lock=True)
        manages = await self.authorize(MEETING_MANAGE, resource.id)
        if not manages and not await self.authorize(RECORD, resource.id):
            raise HTTPException(404, "未找到可记录的会议")
        fingerprint = digest(data.model_dump(mode="json"))
        prior = await self.db.scalar(
            select(MeetingRecord).where(
                MeetingRecord.tenant_id == self.tenant_id,
                MeetingRecord.meeting_id == row.id,
                MeetingRecord.created_by == self.user_id,
                MeetingRecord.request_key == key,
            )
        )
        if prior:
            if prior.request_digest != fingerprint:
                raise HTTPException(409, "幂等键已用于另一条现场记录")
            return {"id": prior.id}
        if row.status != "in_progress":
            raise HTTPException(409, "仅进行中的会议可登记现场记录")
        await self.record_links(await self.linked_project(row.project_id) if data.round_id else None, data)
        record = MeetingRecord(
            tenant_id=self.tenant_id,
            meeting_id=row.id,
            **data.model_dump(exclude={"attachment"}),
            created_by=self.user_id,
            created_at=utcnow(),
            request_key=key,
            request_digest=fingerprint,
        )
        self.db.add(record)
        await self.flush()
        if data.attachment:
            await self.new_reference(RECORD_ATTACHMENT, record.id, data.attachment, key, 0)
        self.audit("meeting.record.add", row.id, record_id=record.id, kind=record.kind)
        return {"id": record.id}

    async def list_records(self, meeting_id, offset):
        row, _ = await self.meeting(meeting_id)
        records = (
            await self.db.execute(
                select(MeetingRecord, AssessmentRound.number, StandardNode.code, StandardNode.title)
                .outerjoin(
                    AssessmentRound,
                    and_(AssessmentRound.tenant_id == MeetingRecord.tenant_id, AssessmentRound.id == MeetingRecord.round_id),
                )
                .outerjoin(
                    StandardNode,
                    and_(StandardNode.tenant_id == MeetingRecord.tenant_id, StandardNode.id == MeetingRecord.node_id),
                )
                .where(
                    MeetingRecord.tenant_id == self.tenant_id,
                    MeetingRecord.meeting_id == row.id,
                )
                .order_by(MeetingRecord.id.desc())
                .offset(offset)
                .limit(PAGE_SIZE + 1)
            )
        ).all()
        shown = records[:PAGE_SIZE]
        attachments = await self.references_view(
            list(
                await self.db.scalars(
                    self.reference_query(RECORD_ATTACHMENT, [item.id for item, *_ in shown]),
                )
            )
        )
        by_record = defaultdict(list)
        for attachment in attachments:
            by_record[attachment["target_id"]].append(attachment)
        try:
            project = await self.linked_project(row.project_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            project = None
        items = []
        for record, number, code, title in shown:
            link = None
            if project and record.node_id:
                link = dict(public(record, "round_id", "node_id", "issue_id"), round_number=number, code=code, title=title)
            items.append(
                dict(
                    public(record, "id", "kind", "location", "content", "created_at", "created_by"),
                    link=link,
                    attachments=by_record[record.id],
                )
            )
        return {"items": items, "has_more": len(records) > PAGE_SIZE}
