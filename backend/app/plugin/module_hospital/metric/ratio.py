"""Ratio multipliers shared by published metrics and warehouse checks."""

from typing import Literal

RatioScale = Literal["fraction", "percent", "per_mille", "per_ten_thousand"]
FACTORS = {"fraction": 1, "percent": 100, "per_mille": 1000, "per_ten_thousand": 10000}
UNITS = {"fraction": "比值", "percent": "%", "per_mille": "‰", "per_ten_thousand": "‱"}
