from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, PositiveInt, field_validator, model_validator

Code = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_]+$")]
Name = Annotated[str, Field(min_length=1, max_length=64)]


class CampusInput(BaseModel):
    code: Code
    name: Name


class DepartmentInput(CampusInput):
    kind: Literal["hospital", "administration", "clinical", "technical", "nursing"]
    parent_id: PositiveInt | None = None


class DepartmentUpdate(BaseModel):
    name: Name
    parent_id: PositiveInt | None = None


class UnitInput(CampusInput):
    kind: Literal["ward", "outpatient", "center", "committee"]
    campus_id: PositiveInt | None = None
    department_ids: list[PositiveInt] = Field(min_length=1, max_length=50)


class EffectiveInput(BaseModel):
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def to_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("时间须包含时区")
        return value.astimezone(UTC).replace(tzinfo=None)


class AppointmentInput(EffectiveInput):
    user_id: PositiveInt
    dept_id: PositiveInt
    campus_id: PositiveInt | None = None
    post: Name
    is_primary: bool = False


class GrantInput(EffectiveInput):
    user_id: PositiveInt
    role_id: PositiveInt
    appointment_id: PositiveInt | None = None
    scope: Literal["hospital", "campus", "department", "resource"]
    scope_id: PositiveInt | None = None
    effect: Literal["allow", "deny"] = "allow"
    max_classification: int = Field(default=0, ge=0, le=2)
    reason: str = Field(min_length=1, max_length=250)

    @model_validator(mode="after")
    def valid_scope(self):
        if (self.scope == "hospital") != (self.scope_id is None):
            raise ValueError("全院范围无需对象ID，其他范围必须指定对象ID")
        if self.effect == "allow" and self.max_classification == 2 and (self.scope != "resource" or self.ends_at is None):
            raise ValueError("高敏感资源授权须指定单个资源及失效时间")
        return self


class RevocationInput(BaseModel):
    reason: str = Field(min_length=1, max_length=250)


class GrantRequestInput(BaseModel):
    resource_id: PositiveInt
    action: Literal["archive:download", "archive:print"]
    ends_at: AwareDatetime
    reason: str = Field(min_length=1, max_length=250)


class GrantDecisionInput(RevocationInput):
    decision: Literal["approve", "reject"]
