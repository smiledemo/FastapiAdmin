from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt, StringConstraints, model_validator

Note = Annotated[str, StringConstraints(min_length=1, max_length=250)]


class DispositionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["destroy", "transfer", "hold"]
    reviewer_id: PositiveInt
    reason: Note
    basis: Note
    policy_due_on: date | None = None
    destination: Note | None = None
    paper_destination: Note | None = None

    @model_validator(mode="after")
    def check_fields(self):
        if self.kind == "destroy":
            valid = self.policy_due_on is not None and self.destination is None and self.paper_destination is None
        elif self.kind == "transfer":
            valid = self.policy_due_on is None and self.destination is not None
        else:
            valid = self.policy_due_on is None and self.destination is None and self.paper_destination is None
        if not valid:
            raise ValueError("日期或移交字段与处置类型不符")
        return self


class DispositionAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Literal["approve", "reject", "cancel", "complete", "release"]
    revision: NonNegativeInt
    note: Note


class DispositionExport(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    purpose: Note
