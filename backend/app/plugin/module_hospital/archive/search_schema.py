from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class ArchiveSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    q: str = Field(default="", max_length=120)
    mode: Literal["all", "metadata", "body"] = "all"
    current_only: bool = True
    state: Literal["published", "frozen"] | None = None
    directory_id: PositiveInt | None = None
    category_id: PositiveInt | None = None
    campus_id: PositiveInt | None = None
    department_id: PositiveInt | None = None
    classification: int | None = Field(default=None, ge=0, le=2)
    active_on: date | None = None
    offset: int = Field(default=0, ge=0)
