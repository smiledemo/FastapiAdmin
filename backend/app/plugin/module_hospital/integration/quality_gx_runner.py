"""Isolated GX Core entry point. Emit counts and position masks."""

import base64
import json
import sys
from decimal import Decimal
from importlib.metadata import version

import great_expectations as gx
import pandas as pd
from great_expectations import expectations as ge
from great_expectations.data_context.types.base import DataContextConfig, InMemoryStoreBackendDefaults, ProgressBarsConfig


def expectation(rule):
    column = rule["field"]
    kind = rule["kind"]
    if kind == "not_null":
        return ge.ExpectColumnValuesToNotBeNull(column=column)
    if kind == "unique":
        return ge.ExpectColumnValuesToBeUnique(column=column)
    if kind == "in_set":
        return ge.ExpectColumnValuesToBeInSet(column=column, value_set=rule["values"])
    if kind == "between":
        return ge.ExpectColumnValuesToBeBetween(column=column, min_value=rule["minimum"], max_value=rule["maximum"])
    raise ValueError("Unsupported expectation")


def evaluate(payload):
    if version("great-expectations") != "1.9.3":
        raise RuntimeError("Unexpected GX release")
    context = gx.get_context(
        mode="ephemeral",
        project_config=DataContextConfig(
            store_backend_defaults=InMemoryStoreBackendDefaults(),
            progress_bars=ProgressBarsConfig(globally=False),
            analytics_enabled=False,
        ),
    )
    definition = context.data_sources.add_pandas(name="staging").add_dataframe_asset(name="snapshot").add_batch_definition_whole_dataframe("batch")
    frame = pd.DataFrame(payload["rows"], columns=payload["columns"], dtype=object)
    batch = definition.get_batch(batch_parameters={"dataframe": frame})
    results = []
    for rule in payload["rules"]:
        result = batch.validate(
            expectation(rule),
            result_format={
                "result_format": "COMPLETE",
                "partial_unexpected_count": 0,
                "return_unexpected_index_query": False,
                "exclude_unexpected_values": True,
            },
        ).result
        count = int(result["unexpected_count"])
        mask = bytearray((len(frame) + 7) // 8)
        for position in result.get("unexpected_index_list", []):
            if not 0 <= position < len(frame):
                raise ValueError("Invalid GX position")
            mask[position // 8] |= 1 << (position % 8)
        if sum(value.bit_count() for value in mask) != count:
            raise ValueError("Incomplete GX positions")
        results.append(
            {
                "id": rule["id"],
                "element_count": int(result["element_count"]),
                "unexpected_count": count,
                "failure_mask": base64.b64encode(mask).decode("ascii"),
            }
        )
    return {"version": "1.9.3", "results": results}


if __name__ == "__main__":
    data = json.load(sys.stdin, parse_float=Decimal)
    json.dump(evaluate(data), sys.stdout)
