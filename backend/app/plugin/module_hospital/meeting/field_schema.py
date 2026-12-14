from typing import Annotated, Literal

from pydantic import Field, PositiveInt, StringConstraints

from ..assessment.schema import Input


class DispatchReply(Input):
    response: Literal["confirmed", "unavailable"]
    note: str = Field(default="", max_length=250)


class DispatchFollowup(Input):
    action: Literal["remind", "escalate"]
    reason: str = Field(min_length=1, max_length=250)


class IssuePacket(Input):
    round_id: PositiveInt
    dossier_id: PositiveInt
    recipient_id: PositiveInt
    source_ids: list[PositiveInt] = Field(min_length=1, max_length=10)
    hours: int = Field(ge=1, le=72)
    reason: str = Field(min_length=1, max_length=250)
    desensitized: Literal[True]


class RevokePacket(Input):
    reason: str = Field(min_length=1, max_length=250)


class ClaimPacket(Input):
    key: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
