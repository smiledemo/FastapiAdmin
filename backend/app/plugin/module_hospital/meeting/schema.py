from datetime import UTC
from typing import Literal

from pydantic import AwareDatetime, Field, NonNegativeInt, PositiveInt, model_validator

from ..assessment.schema import Input

MeetingState = Literal["draft", "scheduled", "in_progress", "completed", "cancelled"]


class AgendaItem(Input):
    title: str = Field(min_length=1, max_length=150)
    minutes: int = Field(ge=1, le=1440)
    presenter_id: PositiveInt | None = None


class MeetingPlan(Input):
    title: str = Field(min_length=1, max_length=150)
    location: str = Field(min_length=1, max_length=200)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    agenda: list[AgendaItem] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def validate_schedule(self):
        duration = (self.ends_at.astimezone(UTC) - self.starts_at.astimezone(UTC)).total_seconds()
        if duration <= 0 or sum(item.minutes for item in self.agenda) * 60 > duration:
            raise ValueError("结束时间须晚于开始时间，议程时长不能超过会议时段")
        return self


class CreateMeeting(MeetingPlan):
    owner_dept_id: PositiveInt
    campus_id: PositiveInt | None = None
    classification: int = Field(ge=0, le=2, default=1)
    project_id: PositiveInt | None = None


class RevisePlan(MeetingPlan):
    revision: NonNegativeInt


class Participant(Input):
    user_id: PositiveInt
    role: Literal["host", "attendee", "observer"] = "attendee"
    required: bool = True


class Roster(Input):
    revision: NonNegativeInt
    participants: list[Participant] = Field(max_length=150)

    @model_validator(mode="after")
    def distinct(self):
        if len({row.user_id for row in self.participants}) != len(self.participants):
            raise ValueError("参会名单中存在重复人员")
        return self


class StateChange(Input):
    revision: NonNegativeInt
    action: Literal["schedule", "start", "finish", "cancel"]
    reason: str = Field(min_length=1, max_length=250)


class Attendance(Input):
    revision: NonNegativeInt
    status: Literal["present", "absent", "excused", "pending"]
    reason: str = Field(min_length=1, max_length=250)


class Attachment(Input):
    source_version_id: PositiveInt
    chunk_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    reason: str = Field(min_length=1, max_length=250)


class FieldRecord(Input):
    kind: Literal["observation", "finding", "photo"]
    location: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=4000)
    round_id: PositiveInt | None = None
    node_id: PositiveInt | None = None
    issue_id: PositiveInt | None = None
    attachment: Attachment | None = None

    @model_validator(mode="after")
    def validate_links(self):
        if (self.round_id is None) != (self.node_id is None) or (self.issue_id and self.node_id is None):
            raise ValueError("现场记录须同时提供轮次和条目，整改须属于该条目")
        if self.kind == "photo" and self.attachment is None:
            raise ValueError("照片说明须关联档案附件")
        return self
