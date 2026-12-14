from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator

from ..schema import Code, Name


class CatalogInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: Code
    name: Name


class DirectoryInput(CatalogInput):
    parent_id: PositiveInt | None = None


class ArchiveVersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=150)
    directory_id: PositiveInt
    category_id: PositiveInt
    owner_dept_id: PositiveInt
    campus_ids: list[PositiveInt] = Field(default_factory=list, max_length=50)
    classification: int = Field(default=1, ge=0, le=2)
    document_number: str | None = Field(default=None, max_length=100)
    formed_on: date | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    responsible_user_id: PositiveInt | None = None
    retention_years: PositiveInt | None = Field(default=None, le=2_147_483_647)
    retention_permanent: bool = False
    paper_location: str | None = Field(default=None, max_length=250)

    @model_validator(mode="after")
    def validate_metadata(self):
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("有效期结束日期须不早于开始日期")
        if self.retention_permanent and self.retention_years is not None:
            raise ValueError("永久保管无需填写年限")
        self.campus_ids = sorted(set(self.campus_ids))
        return self


class AppendVersionInput(ArchiveVersionInput):
    base_version_id: PositiveInt


class UploadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sha256: Annotated[str, StringConstraints(to_lower=True, pattern=r"^[0-9A-Fa-f]{64}$")]
    byte_size: PositiveInt = Field(le=9_223_372_036_854_775_807)
    media_type: Annotated[str, StringConstraints(to_lower=True, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.+-]*/[a-zA-Z0-9][a-zA-Z0-9.+-]*$")]


class ConfirmedOriginal(UploadInput):
    """Metadata supplied by the trusted storage layer after byte verification."""

    bucket: str = Field(min_length=1, max_length=63)
    object_key: str = Field(min_length=1, max_length=1024)
    storage_version: str | None = Field(default=None, max_length=255)


class DownloadInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    purpose: str = Field(min_length=1, max_length=250)
