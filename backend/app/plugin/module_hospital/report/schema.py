from calendar import monthrange
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from ..access import utcnow
from ..archive.custody import hospital_date

PERIOD_LABELS = {"day": "日报", "week": "周报", "month": "月报", "quarter": "季报", "year": "年报", "custom": "指定日期报告"}


def shift_month(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def windows(period, anchor, through=None):
    if period in {"day", "week", "custom"}:
        start = anchor - timedelta(days=anchor.weekday()) if period == "week" else anchor
        end = through if period == "custom" else start + timedelta(days=6 if period == "week" else 0)
        span = (end - start).days + 1
        prior = (start - timedelta(days=span), start - timedelta(days=1))
        if period == "week":
            anniversary = start - timedelta(weeks=52)
        else:
            anniversary = shift_month(start, -12)
        return [(start, end), prior, (anniversary, anniversary + timedelta(days=span - 1))]
    months = {"month": 1, "quarter": 3, "year": 12}[period]
    start = date(anchor.year, (anchor.month - 1) // months * months + 1, 1)
    previous = shift_month(start, -months)
    anniversary = shift_month(start, -12)
    return [(day, shift_month(day, months) - timedelta(days=1)) for day in (start, previous, anniversary)]


class ReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=150)
    period: Literal["day", "week", "month", "quarter", "year", "custom"]
    anchor: date = Field(ge=date(2000, 1, 1))
    through: date | None = None
    cutoff: date
    directory_id: PositiveInt
    category_id: PositiveInt
    owner_dept_id: PositiveInt
    campus_id: PositiveInt | None = None
    classification: int = Field(ge=0, le=2)
    advantages: str = Field(max_length=1500)
    problems: str = Field(max_length=1500)
    recommendations: str = Field(max_length=1500)
    reconciliation_submission_id: PositiveInt | None = None

    @model_validator(mode="after")
    def dates(self):
        if self.period == "custom":
            if self.through is None or not 0 <= (self.through - self.anchor).days <= 365:
                raise ValueError("指定日期须提供结束日，跨度最多 366 天")
        elif self.through is not None:
            raise ValueError("仅指定日期报告需要填写结束日")
        today = hospital_date(utcnow())
        if not self.anchor <= today or not windows(self.period, self.anchor, self.through)[0][1] <= self.cutoff <= today:
            raise ValueError("数据截止日须在统计期结束日至今天之间")
        return self
