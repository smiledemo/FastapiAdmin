from typing import Annotated

from pydantic import Field, PositiveInt, StringConstraints, model_validator

from ..assessment.schema import Input

MINUTES_PROMPT_VERSION = "meeting-minutes-v1"
MAX_SOURCE_CHARS = 16000


class SourceSelection(Input):
    recording_id: PositiveInt
    transcript_id: PositiveInt
    start: int = Field(default=0, ge=0, lt=3000)
    count: int = Field(default=20, ge=1, le=40)


class MinutesBody(Input):
    title: str = Field(min_length=1, max_length=150)
    summary: str = Field(min_length=1, max_length=6000)
    decisions: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]] = Field(default_factory=list, max_length=25)


class SaveMinutes(MinutesBody):
    base_id: PositiveInt | None = None
    source: SourceSelection | None = None
    suggestion_id: PositiveInt | None = None

    @model_validator(mode="after")
    def source_mode(self):
        if self.source and self.suggestion_id:
            raise ValueError("选择转写范围或采用摘要建议")
        return self


class ConfirmMinutes(Input):
    reason: str = Field(min_length=1, max_length=250)


class ArchiveMinutes(Input):
    directory_id: PositiveInt
    category_id: PositiveInt
