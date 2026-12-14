from typing import Literal

from pydantic import Field, PositiveInt, field_validator, model_validator

from ..assessment.schema import Input

MAX_AUDIO_BYTES = 32 * 1024 * 1024
MAX_SEGMENTS = 3000
MAX_TRANSCRIPT_CHARS = 400_000
AUDIO_EXTENSIONS = {
    "audio/wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
}


class RecordingInput(Input):
    title: str = Field(min_length=1, max_length=150)
    media_type: Literal["audio/wav", "audio/mpeg", "audio/mp4", "audio/webm", "audio/ogg"]
    byte_size: int = Field(ge=1, le=MAX_AUDIO_BYTES)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    record_id: PositiveInt | None = None
    retention_days: int | None = Field(default=None, ge=1, le=365)


class TranscriptionInput(Input):
    language: Literal["zh", "en", "auto"] = "zh"
    hotwords: list[str] = Field(default_factory=list, max_length=40)

    @field_validator("hotwords")
    @classmethod
    def validate_hotwords(cls, values):
        normalized = [value.strip() for value in values]
        if any(not value or len(value) > 40 or any(ord(char) < 32 for char in value) for value in normalized):
            raise ValueError("术语每项须为 1 至 40 字")
        return list(dict.fromkeys(normalized))


class SegmentEdit(Input):
    index: int = Field(ge=0, lt=MAX_SEGMENTS)
    text: str = Field(min_length=1, max_length=4000)
    speaker: str | None = Field(default=None, min_length=1, max_length=64)


class TranscriptEdit(Input):
    base_id: PositiveInt
    reason: str = Field(min_length=1, max_length=250)
    edits: list[SegmentEdit] = Field(min_length=1, max_length=150)

    @model_validator(mode="after")
    def unique_segments(self):
        if len({row.index for row in self.edits}) != len(self.edits):
            raise ValueError("同一段落只能提交一次")
        return self
