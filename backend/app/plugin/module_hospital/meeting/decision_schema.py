from datetime import date
from typing import Literal

from pydantic import Field, NonNegativeInt, PositiveInt, model_validator

from ..assessment.schema import Input
from .schema import Attachment

TaskStatus = Literal["assigned", "in_progress", "pending_review", "closed"]


class Assignment(Input):
    assignee_id: PositiveInt
    reviewer_id: PositiveInt
    due_on: date

    @model_validator(mode="after")
    def independent(self):
        if self.assignee_id == self.reviewer_id:
            raise ValueError("责任人与复核人须为不同账号")
        return self


class DecisionInput(Assignment):
    minutes_id: PositiveInt
    decision_index: NonNegativeInt
    segment_index: NonNegativeInt | None = None
    title: str = Field(min_length=1, max_length=150)
    instruction: str = Field(min_length=1, max_length=2000)


class DecisionAction(Input):
    revision: NonNegativeInt
    action: Literal["start", "progress", "submit", "return", "withdraw", "close", "remind"]
    note: str = Field(min_length=1, max_length=2000)
    evidence: Attachment | None = None

    @model_validator(mode="after")
    def evidence_on_submission(self):
        if self.evidence and self.action != "submit":
            raise ValueError("仅提交复核时可附证")
        return self


class ReassignDecision(Assignment):
    revision: NonNegativeInt
    note: str = Field(min_length=1, max_length=500)
