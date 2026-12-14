from typing import Annotated, Literal

from pydantic import BaseModel, Field, PositiveInt, StringConstraints

ScopeKind = Literal["campus", "unit"]
Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{1,48}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
DepartmentIds = Annotated[set[PositiveInt], Field(min_length=1, max_length=200)]


class RolloutInput(BaseModel):
    code: Code
    title: Title
    scope_kind: ScopeKind
    scope_id: PositiveInt
    pilot_department_ids: DepartmentIds


class BatchInput(BaseModel):
    name: Name
    department_ids: DepartmentIds
    attendee_ids: Annotated[set[PositiveInt], Field(min_length=1, max_length=500)]


class BatchAction(BaseModel):
    action: Literal["train", "launch", "pause", "resume", "verify", "reopen"]
    reference: Reference


class HandoffInput(BaseModel):
    receiver_id: PositiveInt
    runbook: Reference
    on_call: Reference
    monitoring: Reference
    recovery: Reference
    business_acceptance: Reference
    training_support: Reference


class Confirmation(BaseModel):
    reference: Reference


class HandoffAcceptance(Confirmation):
    submitted_at: Reference
