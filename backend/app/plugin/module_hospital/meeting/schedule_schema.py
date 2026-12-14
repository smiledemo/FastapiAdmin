from datetime import UTC
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, NonNegativeInt, PositiveInt, StringConstraints, model_validator

from ..assessment.schema import Input

Key = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_-]{1,48}$")]


class Window(Input):
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def ordered(self):
        self.start = self.start.astimezone(UTC)
        self.end = self.end.astimezone(UTC)
        if self.start >= self.end:
            raise ValueError("时间窗结束须晚于开始")
        return self


class Site(Input):
    key: Key
    name: str = Field(min_length=1, max_length=100)
    campus_id: PositiveInt
    windows: list[Window] = Field(default_factory=list, max_length=20)


class StaffWindow(Input):
    user_id: PositiveInt
    windows: list[Window] = Field(min_length=1, max_length=20)


class Staff(Input):
    user_id: PositiveInt
    mode: Literal["onsite", "remote"] = "onsite"


class Travel(Input):
    from_campus: PositiveInt
    to_campus: PositiveInt
    minutes: int = Field(ge=0, le=480)

    @model_validator(mode="after")
    def different_campuses(self):
        if self.from_campus == self.to_campus:
            raise ValueError("跨院区移动须选择不同院区")
        return self


class FieldTask(Input):
    key: Key
    title: str = Field(min_length=1, max_length=150)
    team: str = Field(default="", max_length=80)
    priority: Literal["high", "normal", "low"] = "normal"
    minutes: int = Field(ge=1, le=720)
    predecessors: list[Key] = Field(default_factory=list, max_length=30)
    staff: list[Staff] = Field(default_factory=list, max_length=20)
    decision_id: PositiveInt | None = None
    site: Key | None = None
    start: AwareDatetime | None = None

    @model_validator(mode="after")
    def normalize(self):
        if self.start:
            self.start = self.start.astimezone(UTC)
        if len({row.user_id for row in self.staff}) != len(self.staff):
            raise ValueError("每项任务的人员不可重复")
        if len(set(self.predecessors)) != len(self.predecessors):
            raise ValueError("前置任务不可重复")
        return self


class SchedulePlan(Input):
    sites: list[Site] = Field(default_factory=list, max_length=30)
    availability: list[StaffWindow] = Field(default_factory=list, max_length=150)
    travel: list[Travel] = Field(default_factory=list, max_length=100)
    default_travel_minutes: int = Field(default=30, ge=0, le=480)
    tasks: list[FieldTask] = Field(default_factory=list, max_length=80)

    @model_validator(mode="after")
    def keys(self):
        for values in (
            [site.key for site in self.sites],
            [task.key for task in self.tasks],
            [row.user_id for row in self.availability],
            [(row.from_campus, row.to_campus) for row in self.travel],
        ):
            if len(set(values)) != len(values):
                raise ValueError("任务、场地、人员时间窗或跨院区路线有重复项")
        return self


class SaveSchedule(SchedulePlan):
    base_version: NonNegativeInt = 0
    reason: str = Field(min_length=1, max_length=250)
