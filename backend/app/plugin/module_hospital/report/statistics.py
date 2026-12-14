"""Statistics over the records visible in the report's department and campus."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from ..access import CUSTODY, MEETING_MANAGE
from ..archive.custody import HOSPITAL_TIMEZONE, hospital_date
from ..archive.custody_model import ArchiveCustody
from ..archive.extraction import ArchiveExtractionService
from ..archive.model import ArchiveCategory, ArchiveVersion
from ..assessment.model import AssessmentProject, AssessmentRound, RoundItem
from ..assessment.review_model import AssessmentEvent, AssessmentIssue
from ..meeting.decision_model import DecisionTask
from ..meeting.model import Meeting, MeetingParticipant
from ..model import Audit, Resource, ResourceCampus

SOURCE_LIMIT = 4000


def midnight(day):
    return datetime.combine(day, time.min, HOSPITAL_TIMEZONE).astimezone(UTC).replace(tzinfo=None)


def interval(column, start, end):
    return column >= start, column < end


@dataclass(frozen=True)
class Rate:
    count: int
    total: int

    def __str__(self):
        return f"{self.count}/{self.total}（{self.count / self.total:.1%}）" if self.total else "0/0（无分母）"


class ReportStatistics(ArchiveExtractionService):
    async def scoped_resources(self, data, *actions):
        predicates = [await self.scope_query(action) for action in actions]
        links = select(ResourceCampus.id).where(
            ResourceCampus.tenant_id == self.tenant_id, ResourceCampus.resource_id == Resource.id,
        ).correlate(Resource)
        if data.campus_id is None:
            campus = and_(Resource.campus_id.is_(None), ~links.exists())
        else:
            campus = and_(
                or_(Resource.campus_id == data.campus_id, links.where(ResourceCampus.campus_id == data.campus_id).exists()),
                ~links.where(ResourceCampus.campus_id != data.campus_id).exists(),
            )
        return and_(*predicates, campus, Resource.owner_dept_id == data.owner_dept_id, Resource.classification <= data.classification)

    async def bounded(self, query):
        rows = (await self.db.execute(query.limit(SOURCE_LIMIT + 1))).all()
        if len(rows) > SOURCE_LIMIT:
            raise HTTPException(422, "报告来源超过 4000 条，请缩小统计期间或选择校区")
        return rows

    async def audit_rows(self, ids, actions, upper, lower=None):
        if not ids:
            return []
        query = select(Audit).where(
            Audit.tenant_id == self.tenant_id, Audit.target_id.in_(ids),
            Audit.action.in_(actions), Audit.occurred_at < upper,
        )
        if lower is not None:
            query = query.where(Audit.occurred_at >= lower)
        return [row for (row,) in await self.bounded(query.order_by(Audit.occurred_at, Audit.id))]

    async def meetings(self, data, start, end, upper):
        meetings = await self.bounded(
            select(Meeting, Resource.id)
            .join(Resource, Resource.id == Meeting.resource_id)
            .where(Meeting.tenant_id == self.tenant_id, await self.scoped_resources(data, "meeting:view"), *interval(Meeting.opened_at, start, end))
        )
        ids = {meeting.id for meeting, _ in meetings}
        managed = await self.batch_authorize(MEETING_MANAGE, [resource for _, resource in meetings])
        managed_ids = {meeting.id for meeting, resource in meetings if resource in managed}
        people = await self.bounded(select(MeetingParticipant).where(
            MeetingParticipant.tenant_id == self.tenant_id, MeetingParticipant.meeting_id.in_(managed_ids), MeetingParticipant.required.is_(True),
        ))
        attendance = await self.audit_rows(managed_ids, ("meeting.attendance",), upper)
        status = {(row.target_id, row.details["participant_id"]): row.details["status"] for row in attendance}
        present = sum(status.get((row.meeting_id, row.user_id)) == "present" for (row,) in people)
        tasks = await self.bounded(
            select(DecisionTask).join(Meeting, and_(Meeting.tenant_id == DecisionTask.tenant_id, Meeting.id == DecisionTask.meeting_id))
            .join(Resource, Resource.id == Meeting.resource_id)
            .where(
                DecisionTask.tenant_id == self.tenant_id, await self.scoped_resources(data, "meeting:view", MEETING_MANAGE),
                *interval(DecisionTask.created_at, start, end),
            )
        )
        linked = sum(meeting.project_id is not None for meeting, _ in meetings)
        return (
            {"会议次数（实际开始）": len(ids), "评审或巡查项目会议": linked, "其他会议": len(ids) - linked,
             "应到人员出席率（有管理权限的会议）": Rate(present, len(people)),
             **self.task_counts(tasks, end, upper, "决议")},
            {"会议": ids, "会议签到事件": [row.id for row in attendance], "决议任务": [row.id for (row,) in tasks]},
        )

    @staticmethod
    def task_counts(tasks, end, upper, label):
        closed = sum(row.closed_at is not None and row.closed_at < upper for (row,) in tasks)
        as_of = min(end, upper)
        overdue = sum(
            row.due_on < hospital_date(as_of)
            and (row.closed_at is None or row.closed_at >= as_of)
            for (row,) in tasks
        )
        return {f"{label}完成率（期间新增任务）": Rate(closed, len(tasks)), f"{label}期末逾期未结（期间新增任务）": overdue}

    async def archives(self, data, start, end, upper, starts_on, ends_on, cutoff, exclude_version):
        scope = await self.scoped_resources(data, "archive:view")
        versions = await self.bounded(
            select(ArchiveVersion, ArchiveCategory.name, Resource.id)
            .join(ArchiveCategory, and_(ArchiveCategory.tenant_id == ArchiveVersion.tenant_id, ArchiveCategory.id == ArchiveVersion.category_id))
            .join(Resource, Resource.id == ArchiveVersion.resource_id)
            .where(ArchiveVersion.tenant_id == self.tenant_id, scope, ArchiveVersion.created_at < upper, ArchiveVersion.id != exclude_version)
        )
        created = {}
        for row, category, _ in versions:
            if row.version_no == 1 and starts_on <= (row.formed_on or row.created_at.replace(tzinfo=UTC).astimezone(HOSPITAL_TIMEZONE).date()) <= ends_on:
                created[row.archive_id] = (row.id, category)
        lifecycle = await self.audit_rows(
            {row.id for row, _, _ in versions}, ("archive.workflow.publish", "archive.workflow.archive", "archive.workflow.void"), upper,
        )
        state = {row.target_id: row.action.removeprefix("archive.workflow.") for row in lifecycle}
        archived = {row.archive_id for row, _, _ in versions if row.archive_id in created and state.get(row.id) == "archive"}
        missing = set(created) - archived
        categories = Counter(category for _, category in created.values())
        custody_resources = await self.batch_authorize(CUSTODY, [resource for _, _, resource in versions])
        custody_versions = {row.id: row for row, _, resource in versions if resource in custody_resources and state.get(row.id) in {"publish", "archive"}}
        custody = await self.bounded(select(ArchiveCustody).where(
            ArchiveCustody.tenant_id == self.tenant_id, ArchiveCustody.version_id.in_(custody_versions),
            ArchiveCustody.created_at < upper,
        ))
        next_review = {}
        loans = []
        for (row,) in custody:
            if row.kind == "review" and row.status == "completed" and row.closed_at and row.closed_at < upper and row.next_review_on:
                next_review[row.version_id] = max(next_review.get(row.version_id, row.next_review_on), row.next_review_on)
            if row.kind == "loan" and row.issued_at and start <= row.issued_at < end:
                loans.append(row.id)
        due = {
            row.id for row in custody_versions.values()
            if (day := next_review.get(row.id, row.valid_until)) and day <= cutoff
        }
        downloads = await self.audit_rows({resource for _, _, resource in versions}, ("archive:download",), end, start)
        return (
            {"应归档份数（已有登记，按形成日或登记日）": len(created), "已归档率": Rate(len(archived), len(created)),
             "未归档率": Rate(len(missing), len(created)), "应归档分类": "，".join(f"{category} {count}" for category, count in sorted(categories.items())) or "无",
             "到期复核（截至数据截止日）": len(due), "借阅发放次数": len(loans), "下载交付次数": len(downloads)},
            {"应归档版本": [entry[0] for entry in created.values()], "未归档版本": [created[key][0] for key in missing],
             "档案状态事件": [row.id for row in lifecycle], "到期复核版本": due,
             "借阅发放记录": loans, "下载审计事件": [row.id for row in downloads]},
        )

    async def assessment(self, data, start, end, upper):
        scope = await self.scoped_resources(data, "assessment:view")
        projects = (
            select(AssessmentProject.id).join(Resource, Resource.id == AssessmentProject.resource_id)
            .where(AssessmentProject.tenant_id == self.tenant_id, scope)
        )
        rounds = select(AssessmentRound.id).where(AssessmentRound.tenant_id == self.tenant_id, AssessmentRound.project_id.in_(projects))
        items = select(RoundItem.id).where(RoundItem.tenant_id == self.tenant_id, RoundItem.round_id.in_(rounds))
        events = await self.bounded(
            select(AssessmentEvent).where(
                AssessmentEvent.tenant_id == self.tenant_id,
                ((AssessmentEvent.target_kind == "item") & AssessmentEvent.target_id.in_(items) & AssessmentEvent.action.in_(("submit", "department_approve")))
                | ((AssessmentEvent.target_kind == "round") & AssessmentEvent.target_id.in_(rounds) & (AssessmentEvent.action == "approve")),
                *interval(AssessmentEvent.created_at, start, end),
            )
        )
        activity = defaultdict(set)
        for (row,) in events:
            activity[(row.target_kind, row.action)].add(row.target_id)
        issues = await self.bounded(
            select(AssessmentIssue).where(
                AssessmentIssue.tenant_id == self.tenant_id, AssessmentIssue.item_id.in_(items), *interval(AssessmentIssue.created_at, start, end),
            )
        )
        return (
            {"自评提交条目数（条目去重）": len(activity["item", "submit"]),
             "科室通过条目数（条目去重）": len(activity["item", "department_approve"]),
             "院级通过轮次数": len(activity["round", "approve"]),
             **self.task_counts(issues, end, upper, "整改")},
            {"评审流程事件": [row.id for (row,) in events], "整改任务": [row.id for (row,) in issues]},
        )

    async def statistics(self, data, window, cutoff, captured_at, exclude_version):
        starts_on, ends_on = window
        start, end = midnight(starts_on), midnight(ends_on + timedelta(days=1))
        upper = min(captured_at, midnight(cutoff + timedelta(days=1)))
        figures, sources = {}, {}
        for rows, origin in (
            await self.meetings(data, start, end, upper),
            await self.archives(data, start, end, upper, starts_on, ends_on, cutoff, exclude_version),
            await self.assessment(data, start, end, upper),
        ):
            figures.update(rows)
            sources.update(origin)
        return figures, sources
