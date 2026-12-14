from typing import Literal

from pydantic import Field, PositiveInt, model_validator

from .schema import DownloadInput
from .workflow_schema import WorkflowReason


class ArchiveDownloadInput(DownloadInput):
    approval_id: PositiveInt | None = None


class ExemptionInput(DownloadInput):
    reviewer_id: PositiveInt
    hours: int = Field(default=24, ge=1, le=168)
    uses: int = Field(default=1, ge=1, le=10)


class ExemptionDecisionInput(WorkflowReason):
    decision: Literal["approve", "reject", "withdraw", "revoke"]
    hours: int | None = Field(default=None, ge=1, le=168)
    uses: int | None = Field(default=None, ge=1, le=10)

    @model_validator(mode="after")
    def approval_terms(self):
        if self.decision != "approve" and (self.hours is not None or self.uses is not None):
            raise ValueError("有效期和次数仅用于批准")
        return self
