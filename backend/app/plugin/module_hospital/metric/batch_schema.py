from datetime import date
from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt, PositiveInt

from ..assessment.schema import Input
from .schema import Text

MAX_COUNT = 999_999_999_999
Count = Annotated[int, Field(strict=True, ge=0, le=MAX_COUNT)]


class Assignment(Input):
    campus_id: PositiveInt | None = None
    department_id: PositiveInt | None = None
    assignee_id: PositiveInt


class CreateBatch(Input):
    version_id: PositiveInt
    period: Literal["day", "month", "quarter", "year"]
    starts_on: date
    cutoff: date
    reason: Text
    assignments: list[Assignment] = Field(min_length=1, max_length=100)


class Entry(Input):
    numerator: Count
    denominator: Count | None = None
    source: Text


class SaveEntry(Entry):
    revision: NonNegativeInt


class BatchAction(Input):
    revision: NonNegativeInt
    action: Literal["submit", "approve", "return"]
    reason: Text


class Correction(Input):
    reason: Text
    cutoff: date | None = None


class SealBatch(Input):
    reason: Text
    revision: NonNegativeInt
    run_id: PositiveInt


class Reassign(Input):
    assignee_id: PositiveInt
    revision: NonNegativeInt
    reason: Text
