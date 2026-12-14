from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, PositiveInt

from .schema import Input, ItemUpdate


class ItemAction(ItemUpdate):
    action: Literal["submit", "department_approve", "department_return"]
    reason: str = Field(min_length=1, max_length=500)


class RoundSubmit(ItemUpdate):
    reviewer_id: PositiveInt
    reason: str = Field(min_length=1, max_length=500)


class RoundDecision(ItemUpdate):
    decision: Literal["approve", "return"]
    reason: str = Field(min_length=1, max_length=500)


class MetricReading(Input):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[\w.-]+$")
    value: Decimal = Field(max_digits=20, decimal_places=6, allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=40)
    definition: str = Field(min_length=1, max_length=100)
    cutoff: date


class MetricSource(ItemUpdate):
    source_version_id: PositiveInt
    chunk_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")


class MetricInput(MetricSource):
    reading: MetricReading


class MetricImport(MetricSource):
    csv_text: str = Field(min_length=1, max_length=65_536)


class IssueInput(Input):
    title: str = Field(min_length=1, max_length=150)
    finding: str = Field(min_length=1, max_length=2000)
    measure: str = Field(min_length=1, max_length=2000)
    assignee_id: PositiveInt
    reviewer_id: PositiveInt
    due_on: date


class IssueAction(ItemUpdate):
    action: Literal["start", "submit", "return", "close", "withdraw"]
    reason: str = Field(min_length=1, max_length=500)


class RoundRecall(ItemUpdate):
    reason: str = Field(min_length=1, max_length=500)


class IssueReassign(ItemUpdate):
    assignee_id: PositiveInt
    reviewer_id: PositiveInt
    reason: str = Field(min_length=1, max_length=500)


class OfficialMetricInput(ItemUpdate):
    run_id: PositiveInt
