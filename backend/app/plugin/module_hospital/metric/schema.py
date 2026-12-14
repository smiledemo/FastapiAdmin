from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, NonNegativeInt, PositiveInt, StringConstraints, model_validator

from ..assessment.schema import Input
from .ratio import RatioScale

Code = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
FieldKey = Annotated[str, StringConstraints(pattern=r"^[^\s,，;；]{1,80}$", strip_whitespace=True)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=600, strip_whitespace=True)]


class Reference(Input):
    system: Literal["assessment", "national", "provincial", "operations"]
    edition: str = Field(min_length=1, max_length=80)
    code: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=250)


class Formula(Input):
    kind: Literal["count", "ratio"]
    unit: str = Field(min_length=1, max_length=24)
    direction: Literal["higher", "lower", "neutral"]
    numerator: Text
    denominator: Text | None = None
    ratio_scale: RatioScale | None = None
    inclusion: Text
    exclusion: Text
    dedupe_keys: list[FieldKey] = Field(default_factory=list, max_length=10)
    nulls: Literal["exclude", "zero", "error"]
    anomalies: Text
    business_date: FieldKey
    timezone: str = Field(default="Asia/Shanghai", min_length=1, max_length=64)
    periods: list[Literal["day", "month", "quarter", "year"]] = Field(min_length=1, max_length=4)
    dimensions: list[Literal["campus", "department"]] = Field(default_factory=list, max_length=2)
    cutoff_rule: Text
    late_rule: Text
    source_note: Text
    mapping_note: str = Field(default="", max_length=600)
    precision: int = Field(default=0, ge=0, le=6)
    rounding: Literal["half_up", "half_even", "down"] = "half_up"
    zero_denominator: Literal["null", "zero", "error"] | None = None
    threshold: Decimal | None = Field(default=None, max_digits=18, decimal_places=6)
    references: list[Reference] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def valid_definition(self):
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("请选择有效的 IANA 时区") from exc
        if self.kind == "ratio":
            if not self.denominator or self.zero_denominator is None or self.ratio_scale is None:
                raise ValueError("比率须设置分母、展示比例及零分母处理方式")
        elif self.denominator is not None or self.zero_denominator is not None or self.ratio_scale is not None or self.precision:
            raise ValueError("计数使用整数精度，无分母及比例设置")
        keys = [(row.system, row.edition.casefold(), row.code.casefold()) for row in self.references]
        for values in (keys, self.periods, self.dimensions, self.dedupe_keys):
            if len(values) != len(set(values)):
                raise ValueError("统计周期、维度、去重键或标准引用存在重复项")
        return self


class NewVersion(Input):
    formula: Formula
    reason: Text
    important: bool = False


class NewMetric(NewVersion):
    code: Code
    name: str = Field(min_length=1, max_length=150)
    department_id: PositiveInt
    campus_id: PositiveInt | None = None
    responsible_id: PositiveInt
    classification: Literal[0, 1, 2] = 1


class UpdateVersion(NewVersion):
    revision: NonNegativeInt


class Rollback(Input):
    version_id: PositiveInt
    reason: Text


class Workflow(Input):
    revision: NonNegativeInt
    action: Literal["submit", "approve", "return", "withdraw", "publish", "discard"]
    reason: Text
