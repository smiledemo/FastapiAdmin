from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

BusinessType = Literal["LARGE_HOSPITAL_INSPECTION", "TERTIARY_HOSPITAL_ACCREDITATION"]
INSPECTION = "LARGE_HOSPITAL_INSPECTION"
ACCREDITATION = "TERTIARY_HOSPITAL_ACCREDITATION"
CONCLUSIONS = {
    INSPECTION: ("A", "B+", "B", "B-", "C", "not_applicable"),
    ACCREDITATION: ("compliant", "gap", "non_compliant", "not_applicable"),
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class StandardInput(Input):
    title: str = Field(min_length=1, max_length=150)
    version: str = Field(min_length=1, max_length=80)
    source_note: str = Field(min_length=1, max_length=500)


class StandardRelease(Input):
    reason: str = Field(min_length=1, max_length=500)


class ProjectInput(Input):
    title: str = Field(min_length=1, max_length=150)
    standard_id: PositiveInt
    owner_dept_id: PositiveInt
    campus_ids: list[PositiveInt] = Field(default_factory=list, max_length=20)
    cutoff: date
    classification: int = Field(ge=0, le=2, default=1)
    trial: bool = True


class Responsibilities(Input):
    primary_id: PositiveInt
    collaborator_ids: list[PositiveInt] = Field(default_factory=list, max_length=10)
    reviewer_id: PositiveInt
    substitute_id: PositiveInt | None = None
    submission_order: PositiveInt = Field(le=10000)
    due_on: date

    @model_validator(mode="after")
    def distinct(self):
        participants = [self.primary_id, *self.collaborator_ids, self.reviewer_id]
        if self.substitute_id is not None:
            participants.append(self.substitute_id)
        if len(participants) != len(set(participants)):
            raise ValueError("主责、协同、审核和替补须指定不同账号")
        return self


class AssignmentItem(Input):
    node_id: PositiveInt
    revision: NonNegativeInt


class AssignInput(Input):
    items: list[AssignmentItem] = Field(min_length=1, max_length=50)
    responsibilities: Responsibilities


class ItemUpdate(Input):
    revision: NonNegativeInt


class RequirementInput(ItemUpdate):
    title: str = Field(min_length=1, max_length=150)
    choice_group: str | None = Field(default=None, min_length=1, max_length=80)
    valid_from: date | None = None
    valid_until: date | None = None
    campus_id: PositiveInt | None = None

    @model_validator(mode="after")
    def valid_range(self):
        if self.valid_from and self.valid_until and self.valid_from > self.valid_until:
            raise ValueError("起始日期须早于或等于截止日期")
        return self


class ConclusionInput(ItemUpdate):
    conclusion: str | None = Field(max_length=24)
    note: str = Field(max_length=500, default="")


class EvidenceInput(Input):
    source_version_id: PositiveInt
    chunk_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    reason: str = Field(min_length=1, max_length=250)


class EvidenceDecision(Input):
    decision: Literal["confirm", "discard"]


class ReminderInput(Input):
    node_ids: list[PositiveInt] = Field(min_length=1, max_length=50)
    reason: str = Field(min_length=1, max_length=250)


class SubstituteInput(ItemUpdate):
    reason: str = Field(min_length=1, max_length=250)
