from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator


class WorkflowRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    revision: NonNegativeInt


class SubmitApproval(WorkflowRevision):
    reviewer_id: PositiveInt
    substitute_id: PositiveInt | None = None
    collaborator_ids: list[PositiveInt] = Field(default_factory=list, max_length=10)
    due_days: int = Field(default=7, ge=1, le=30)
    note: str = Field(default="", max_length=250)

    @model_validator(mode="after")
    def distinct_responsibilities(self):
        participants = [self.reviewer_id, *self.collaborator_ids]
        if self.substitute_id is not None:
            participants.append(self.substitute_id)
        if len(participants) != len(set(participants)):
            raise ValueError("审核、替补和协同须指定不同人员")
        return self


class WorkflowReason(WorkflowRevision):
    reason: str = Field(min_length=1, max_length=250)


class ApprovalDecision(WorkflowReason):
    decision: Literal["approve", "return", "withdraw"]
