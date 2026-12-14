from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

CustodyKind = Literal["loan", "transfer", "review"]


class CustodyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: CustodyKind
    reviewer_id: PositiveInt
    reason: str = Field(min_length=1, max_length=250)
    medium: Literal["electronic", "paper"] | None = None
    due_on: date | None = None
    destination: str | None = Field(default=None, min_length=1, max_length=250)

    @model_validator(mode="after")
    def check_fields(self):
        if self.kind == "loan":
            valid = self.medium is not None and self.due_on is not None and self.destination is None
        elif self.kind == "transfer":
            valid = self.destination is not None and self.medium is None and self.due_on is None
        else:
            valid = self.medium is None and self.due_on is None and self.destination is None
        if not valid:
            raise ValueError("申请字段与业务类型不匹配")
        return self


class CustodyAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    revision: NonNegativeInt
    action: Literal["approve", "reject", "cancel", "issue", "return"]
    note: str = Field(min_length=1, max_length=250)
    outcome: Literal["retain", "replace"] | None = None
    next_review_on: date | None = None
