from datetime import date

import pytest

from app.plugin.module_hospital.integration.standard_datasets import StandardTable
from app.plugin.module_hospital.integration.standard_mapping import convert_rows
from app.plugin.module_hospital.integration.standard_metric_check import MetricCheckInput, compare_contributions, filter_checks


def test_equal_totals_still_show_shifted_rows_and_inconsistent_code_filters():
    rule = MetricCheckInput.model_validate({
        "name": "出院方式对账",
        "hospital": {"numerator": {"filters": [{"field": "local", "values": ["A"]}]}},
        "standard": {"numerator": {"filters": [{"field": "exit", "values": ["2"]}]}},
    })
    mapping = {"exit": {"target": "exit", "operation": "code_map", "sources": ["local"], "codes": [
        {"source": "A", "target": "1"}, {"source": "B", "target": "2"},
    ]}}
    result = compare_contributions(rule, [(1, {"local": "A"}, {"exit": "1"}), (2, {"local": "B"}, {"exit": "2"})], mapping)
    assert result["difference"]["numerator"] == "0"
    assert result["groups"] == {"inclusion_changed": 2}
    assert [item["row"] for item in result["findings"]] == [1, 2]
    checks = filter_checks(rule, mapping)
    assert checks[0]["mapped_codes_missing_on_standard_side"] == 1
    assert checks[0]["other_local_codes_matching_standard_filter"] == 1


def test_zero_denominator_and_missing_sum_stay_unavailable():
    side = {"numerator": {"aggregation": "sum", "field": "cost"}, "denominator": {"filters": [{"field": "eligible", "values": ["Y"]}]}}
    rule = MetricCheckInput.model_validate({"name": "费用比", "hospital": side, "standard": side})
    result = compare_contributions(rule, [(1, {"cost": "12.50", "eligible": "N"}, {"cost": None, "eligible": "N"})], {})
    assert not result["comparable"]
    assert result["hospital"] == {
        "numerator": "12.5", "denominator": "0", "value": None, "incomplete_numerator": 0, "incomplete_denominator": 0,
    }
    assert result["standard"]["numerator"] is None
    assert result["findings"][0]["standard_status"] == "invalid_sum_input"


def test_conditional_field_accepts_only_eligible_blank_with_known_control():
    table = StandardTable.model_validate({
        "key": "visits", "name": "visits", "title": "诊疗记录", "grain": "每次就诊",
        "fields": [
            {"key": "flag", "name": "flag", "title": "分类", "meaning": "分类", "required": False, "data_type": "string"},
            {"key": "note", "name": "note", "title": "说明", "meaning": "说明", "required": False, "data_type": "string",
             "required_when": {"field": "flag", "values": ["1"]}},
        ],
    }).model_dump(mode="json")
    rules = [{"target": field, "operation": "copy", "sources": [field], "codes": []} for field in ("flag", "note")]
    result = convert_rows({"target_table": table, "definition": {"rules": rules}}, {}, [
        {"flag": "0"}, {"flag": "1"}, {"flag": "1", "note": "说明"}, {"flag": "   "},
    ], "2026-11-01")
    assert result[0]["data"]["note"] is None
    assert result[1]["errors"] == [{"field": "note", "code": "conditional_required"}]
    assert result[2]["data"]["note"] == "说明"
    assert result[3]["errors"] == [{"field": "note", "code": "condition_input_missing"}]


def test_shandong_examples_and_boundaries():
    from app.plugin.module_hospital.integration.standard_metric_examples import metric_examples, samples

    examples = metric_examples()
    assert len(examples) == 10
    assert [(x["preview"]["numerator"], x["preview"]["denominator"], x["preview"]["value"]) for x in examples] == [
        ("1", "10", "10"), ("2", "10", "20"), ("3", "10", "30"), ("4", "10", "40"),
        ("3", "6", "50"), ("1", "3", "33.33"), ("2", "3", "66.67"),
        ("3", "5", "60"), ("1", "5", "20"), ("2", "5", "40"),
    ]
    for example in examples:
        rule = MetricCheckInput.model_validate(example["definition"])
        rows = samples()[rule.table]
        assert compare_contributions(rule, [(i, r, r) for i, r in enumerate(rows)], {})["hospital"] == example["preview"]
    rule = MetricCheckInput.model_validate(examples[7]["definition"])
    row = samples()[rule.table][2]
    changed = dict(row, DELIVERY_GESTATIONAL_WEEKS=37)
    result = compare_contributions(rule, [(5, row, changed)], {})
    assert result["difference"]["value"] == "-100"
    assert result["findings"][0]["row"] == 5
    for weeks in (None, "bad", "NaN", 36.5):
        bad = dict(row, DELIVERY_GESTATIONAL_WEEKS=weeks)
        assert not compare_contributions(rule, [(1, bad, row)], {})["comparable"]


def test_scales_match_metric_center_after_aggregation():
    from types import SimpleNamespace

    from app.plugin.module_hospital.metric.batch_input import totals

    side = {"numerator": {"filters": [{"field": "yes", "values": [1]}]}, "denominator": {}}
    rows = [(i, {"yes": i}, {"yes": i}) for i in range(3)]
    for scale, expected in (("fraction", "0.33"), ("percent", "33.33"), ("per_mille", "333.33"), ("per_ten_thousand", "3333.33")):
        rule = MetricCheckInput(name="比率", hospital=side, standard=side, ratio_scale=scale, precision=2)
        result = compare_contributions(rule, rows, {})
        formula = {"kind": "ratio", "unit": result["unit"], "ratio_scale": scale, "precision": 2, "rounding": "half_up"}
        total = totals(formula, [SimpleNamespace(numerator=1, denominator=1), SimpleNamespace(numerator=0, denominator=2)])
        assert result["standard"]["value"] == total["value"] == expected


def test_filter_order_and_complete_diagnostic_index():
    ranges = [{"field": "age", "minimum": 18}, {"field": "weeks", "minimum": 28}]
    rule = MetricCheckInput(
        name="纳排", hospital={"numerator": {"ranges": ranges}}, standard={"numerator": {"ranges": ranges[::-1]}},
    )
    excluded = {"age": "bad", "weeks": 27}
    result = compare_contributions(rule, [(1, excluded, excluded)], {})
    assert result["comparable"] and not result["finding_count"]
    rows = [(i, {"age": "bad", "weeks": 30}, {"age": 20, "weeks": 30}) for i in range(1, 1001)]
    result = compare_contributions(rule, rows, {})
    assert result["truncated"] and len(result["findings"]) == 100
    assert len(result["details"]) == result["finding_count"] == 1000
    assert result["details"][-1]["row"] == 1000
    assert result["details"][-1]["hospital_causes"] == ["age"]
    assert result["details"][-1]["hospital_status"] == "invalid_range_input"
    assert "bad" not in str(result)


def test_unreachable_condition_codes():
    import pytest
    from pydantic import ValidationError

    control = {"key": "flag", "name": "flag", "title": "分类", "meaning": "分类", "required": True, "data_type": "integer"}
    note = {"key": "note", "name": "note", "title": "备注", "meaning": "备注", "required": False, "data_type": "string"}
    for values in [["01"], ["1", "1"], [" "], ["1.0"]]:
        with pytest.raises(ValidationError, match="触发编码"):
            StandardTable(key="T", name="T", title="表", grain="行", fields=[
                control, dict(note, required_when={"field": "flag", "values": values}),
            ])


def test_conversion_summary_counts_errors_beyond_the_retained_sample():
    from app.plugin.module_hospital.integration.standard_warehouse import MAX_FINDINGS, conversion_errors

    common = {"field": "code", "code": "unmapped_code"}
    late = {"field": "amount", "code": "precision"}
    items = [{"row": n + 1, "errors": [common]} for n in range(MAX_FINDINGS + 1)]
    items.append({"row": len(items) + 1, "errors": [common, late]})
    samples, total, groups = conversion_errors(items)
    assert len(samples) == MAX_FINDINGS
    assert all(row["field"] == "code" for row in samples)
    assert total == MAX_FINDINGS + 3
    assert groups == [dict(common, count=MAX_FINDINGS + 2), dict(late, count=1)]


def test_grouped_required_conditions_resolve_known_and_unknown_branches():
    fields = [
        {"key": name, "name": name, "title": name, "meaning": name, "data_type": "string", "required": False}
        for name in ("area", "level", "flag", "note")
    ]
    fields[-1]["required_when"] = {"any_of": [
        [{"field": "area", "values": ["01"]}, {"field": "level", "operator": "not_in", "values": ["4"]}],
        [{"field": "flag", "values": ["Y"]}],
    ]}
    table = StandardTable(key="T", name="T", title="T", grain="行", fields=fields).model_dump(mode="json")
    rules = [{"target": item["key"], "operation": "copy", "sources": [item["key"]], "codes": []} for item in fields]
    result = convert_rows({"target_table": table, "definition": {"rules": rules}}, {}, [
        {"area": "01", "level": "2"}, {"flag": "Y"}, {"area": "02", "flag": "N"},
        {"area": "01", "flag": "N"}, {"area": "01", "level": "4", "flag": "N"},
        {"area": "01", "level": "3", "note": "已填"},
    ], "2026-12-01")
    assert [[e["code"] for e in item["errors"]] for item in result] == [
        ["conditional_required"], ["conditional_required"], [], ["condition_input_missing"], [], [],
    ]
    from app.plugin.module_hospital.integration.standard_matching import normalized_records

    province = list(normalized_records([
        (1, {"area": "01", "level": "2", "flag": "N"}),
        (2, {"area": "02", "flag": "N"}),
    ], table["fields"], {}, "2026-12-01"))
    assert province[0].errors == {"note": "conditional_required"}
    assert province[1].errors == {}


@pytest.mark.asyncio
async def test_cross_batch_ratio_uses_combined_totals_and_refuses_overlapping_keys(monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.plugin.module_hospital.integration.standard_metric_check import WarehouseMetricCheck

    batches = {
        i: SimpleNamespace(id=i, business_on=date(2026, 12, i),
                           bundle_id=1, mapping_id=1, pin_id=i, collection_batch_id=i,
                           source_sha256=str(i), output_sha256=str(i))
        for i in (1, 2)
    }
    table = {"key": "T", "primary_key": ["id"], "fields": [
        {"key": key, "name": key, "data_type": "integer"} for key in ("id", "level")
    ]}
    mapping = SimpleNamespace(id=1, sha256="digest", snapshot={"target_table": table, "definition": {"rules": []}})
    stream = SimpleNamespace(id=7)
    audit = []
    checker = object.__new__(WarehouseMetricCheck)

    async def context(batch_id):
        return batches[batch_id], mapping, None, stream

    async def pin(_model, _id):
        return SimpleNamespace(scope_code="SAME")

    results = {
        1: [(1, {"level": 1}, {"id": 1, "level": 1})],
        2: [(i, {"level": 2}, {"id": i + 1, "level": 2}) for i in range(1, 4)],
    }
    results[2][0][2]["level"] = 1

    async def rows(batch, *_args):
        return results[batch.id]

    monkeypatch.setattr(checker, "checked_context", context)
    monkeypatch.setattr(checker, "scoped", pin)
    monkeypatch.setattr(checker, "checked_rows", rows)
    monkeypatch.setattr(checker, "audit", lambda *args, **kwargs: audit.append(kwargs))
    term = {"numerator": {"filters": [{"field": "level", "values": [1]}]}, "denominator": {}}
    data = MetricCheckInput(name="等级", hospital=term, standard=term, ratio_scale="percent", additional_batch_ids=[2], period_grain="day")
    out = await checker.compare(1, data)
    assert out["hospital"]["value"] == "25"
    assert out["standard"]["value"] == "50"
    assert [{key: f[key] for key in ("batch_id", "row")} for f in out["details"]] == [{"batch_id": 2, "row": 1}]
    assert out["diagnostics"] == [{"part": "numerator", "side": "both", "code": "inclusion_changed", "count": 1}]
    assert [b["id"] for b in out["batches"]] == [1, 2]
    assert [(p["period"], p["rows"], p["hospital"]["value"]) for p in out["periods"]] == [
        ("2026-12-01", 1, "100"), ("2026-12-02", 3, "0"),
    ]
    monthly = await checker.compare(1, data.model_copy(update={"period_grain": "month"}))
    assert monthly["periods"][0]["hospital"]["value"] == "25"
    assert audit[0]["additional_batch_ids"] == [2]
    results[2][0][2]["id"] = 1
    with pytest.raises(HTTPException, match="重复或空主键"):
        await checker.compare(1, data)
    assert len(audit) == 2
