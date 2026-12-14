"""Unapproved SD 2026 test definitions. No tenant data or persisted releases."""

from .standard_metric_check import MetricCheckInput, compare_contributions

NURSING = "EMR_GENERAL_NURSING"
BIRTH = "EMR_CHILDBIRTH"


def term(*conditions):
    return {
        "filters": [item for item in conditions if "values" in item],
        "ranges": [item for item in conditions if "minimum" in item],
    }


def codes(field, *values):
    return {"field": field, "values": list(values)}


def interval(field, minimum, below=None, *, integer=True):
    return {"field": field, "minimum": minimum, "below": below, "integer": integer}


def definitions():
    nursing = codes("NURSE_LEVEL_CODE", "1", "2", "3", "4")
    for level, label in enumerate(("特级", "一级", "二级", "三级"), 1):
        yield NURSING, f"TEST-NUR-{level}", f"{label}护理级别占比", f"{label}护理记录 / 有效护理记录", (
            codes("NURSE_LEVEL_CODE", str(level)),
        ), (nursing,)

    delivery = codes("DELIVERY_WAY_CODE", "1", "2", "3", "9")
    cesarean = codes("DELIVERY_WAY_CODE", "3")
    first = codes("BIRTH_TIMES", 1)
    yield BIRTH, "OB-CSR-01", "剖宫产率", "剖宫产产妇 / 分娩产妇", (cesarean,), (delivery,)
    yield BIRTH, "OB-PCS-01", "初产妇剖宫产率", "初产剖宫产产妇 / 初产妇（产次含本次）", (first, cesarean), (first, delivery)
    vaginal = codes("DELIVERY_WAY_CODE", "1", "2")
    yield BIRTH, "OB-EPD-02", "阴道分娩椎管内麻醉使用率", "椎管内麻醉阴道分娩产妇 / 阴道分娩产妇", (
        vaginal, codes("ANES_METHOD_CODE", "2", "21", "22"),
    ), (vaginal,)

    live = codes("DELIVERY_OUTCOME_CODE", "1")
    weeks = "DELIVERY_GESTATIONAL_WEEKS"
    days = interval("DELIVERY_GESTATIONAL_DAYS", 0, 7)
    eligible = (live, interval(weeks, 28, 46), days)
    for code, label, upper in (("OB-PB/EPB-03", "早产率", 37), ("OB-EPB-03", "早期早产率", 32)):
        yield BIRTH, code, label, f"满28周未满{upper}周活产儿 / 满28至不足46周活产儿", (
            live, interval(weeks, 28, upper), days,
        ), eligible
    weight = "NEWBORN_HEAVY"
    yield BIRTH, "OB-MS-04", "巨大儿发生率", "出生体重≥4000克活产儿 / 有效体重活产儿", (
        live, interval(weight, 4000, integer=False),
    ), (live, interval(weight, 1, integer=False))


def samples():
    # Six singleton deliveries, including both week cutoffs and a stillbirth.
    births = [
        ("3", 1, "22", 31, 6, 1600, "1"),
        ("1", 1, "21", 32, 0, 2000, "1"),
        ("2", 2, "3", 36, 6, 3999, "1"),
        ("3", 2, "1", 37, 0, 4000, "1"),
        ("1", 1, "22", 40, 0, 4100, "1"),
        ("3", 2, "1", 30, 0, 1500, "2"),
    ]
    fields = ("DELIVERY_WAY_CODE", "BIRTH_TIMES", "ANES_METHOD_CODE", "DELIVERY_GESTATIONAL_WEEKS",
              "DELIVERY_GESTATIONAL_DAYS", "NEWBORN_HEAVY", "DELIVERY_OUTCOME_CODE")
    return {
        NURSING: [{"NURSE_LEVEL_CODE": code} for code in "1223334444"],
        BIRTH: [dict(zip(fields, row, strict=True)) for row in births],
    }


def metric_examples():
    rows = samples()
    result = []
    for table, code, name, description, numerator, denominator in definitions():
        side = {"numerator": term(*numerator), "denominator": term(*denominator)}
        data = MetricCheckInput.model_validate({
            "name": name, "table": table, "ratio_scale": "percent", "precision": 2,
            "hospital": side, "standard": side,
        })
        pairs = ((index, row, row) for index, row in enumerate(rows[table], 1))
        preview = compare_contributions(data, pairs, {})["standard"]
        result.append({
            "code": code, "description": description, "preview": preview,
            "definition": data.model_dump(mode="json", exclude_none=True, exclude_defaults=True),
        })
    return result
