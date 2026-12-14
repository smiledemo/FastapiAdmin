"""Exercise GX Core on known good and bad synthetic input tied to a collected batch."""

from importlib.metadata import version

import great_expectations as gx
import pandas as pd
from great_expectations import expectations as ge
from great_expectations.data_context.types.base import (
    DataContextConfig,
    InMemoryStoreBackendDefaults,
    ProgressBarsConfig,
)

RULE_VERSION = "synthetic-visits-v1"


def _frame(snapshot, invalid):
    # Extend the two collected rows with controlled test columns and lookup results.
    first, second = snapshot
    frame = pd.DataFrame(snapshot, columns=["visit_id", "department", "amount"])
    frame = frame.assign(
        record_key=[first[0], first[0] if invalid else second[0]],
        patient_key=["P101", None if invalid else "P104"],
        visit_number=["V-101", "invalid" if invalid else "V-104"],
        age=[38, 160 if invalid else 21],
        reimbursed=[10, -1 if invalid else 5],
        sex_code=["M", "?" if invalid else "F"],
        visit_type=["OP", "?" if invalid else "IP"],
        diagnosis_code=["D01", "D99" if invalid else "D02"],
        discharge_status=["HOME", "?" if invalid else "HOME"],
        record_state=["ACTIVE", "?" if invalid else "ACTIVE"],
        insured_code=[1, 3 if invalid else 0],
        institution_code=["H01", "bad" if invalid else "H01"],
        provider_key=[1, 99 if invalid else 2],
        admission=pd.to_datetime(["2026-01-02", "2026-01-03"]),
        discharge=pd.to_datetime(["2026-01-04", "2026-01-01" if invalid else "2026-01-05"]),
        submitted=pd.to_datetime(["2026-01-05", "2026-01-01" if invalid else "2026-01-06"]),
        length_days=[2, 8 if invalid else 2],
        reported_total=[first[2], second[2] + 1 if invalid else second[2]],
        self_pay=[first[2] - 10, second[2] + 2 if invalid else second[2] - 5],
    )
    frame.loc[1, "department"] = "ZZZ" if invalid else second[1]
    frame["computed_days"] = (frame["discharge"] - frame["admission"]).dt.days
    frame["bill_total"] = frame["self_pay"] + frame["reimbursed"]
    return frame


def _rules(first_id, second_id, departments, providers):
    return [
        ("source_key", ge.ExpectColumnValuesToBeUnique(column="visit_id"), []),
        ("duplicate_key", ge.ExpectColumnValuesToBeUnique(column="record_key"), [first_id, second_id]),
        ("patient_required", ge.ExpectColumnValuesToNotBeNull(column="patient_key"), [second_id]),
        ("visit_number_format", ge.ExpectColumnValuesToMatchRegex(column="visit_number", regex=r"^V-[0-9]{3}$"), [second_id]),
        ("age_range", ge.ExpectColumnValuesToBeBetween(column="age", min_value=0, max_value=120), [second_id]),
        ("amount_range", ge.ExpectColumnValuesToBeBetween(column="amount", min_value=0, max_value=1000), []),
        ("reimbursement_nonnegative", ge.ExpectColumnValuesToBeBetween(column="reimbursed", min_value=0), [second_id]),
        ("sex_dictionary", ge.ExpectColumnValuesToBeInSet(column="sex_code", value_set=["M", "F", "U"]), [second_id]),
        ("visit_type_dictionary", ge.ExpectColumnValuesToBeInSet(column="visit_type", value_set=["OP", "IP"]), [second_id]),
        ("diagnosis_dictionary", ge.ExpectColumnValuesToBeInSet(column="diagnosis_code", value_set=["D01", "D02"]), [second_id]),
        ("discharge_dictionary", ge.ExpectColumnValuesToBeInSet(column="discharge_status", value_set=["HOME", "TRANSFER"]), [second_id]),
        ("state_dictionary", ge.ExpectColumnValuesToBeInSet(column="record_state", value_set=["ACTIVE", "VOID"]), [second_id]),
        ("insurance_flag", ge.ExpectColumnValuesToBeInSet(column="insured_code", value_set=[0, 1]), [second_id]),
        ("institution_format", ge.ExpectColumnValuesToMatchRegex(column="institution_code", regex=r"^H[0-9]{2}$"), [second_id]),
        ("department_lookup", ge.ExpectColumnValuesToBeInSet(column="department", value_set=departments), [second_id]),
        ("provider_lookup", ge.ExpectColumnValuesToBeInSet(column="provider_key", value_set=providers), [second_id]),
        ("discharge_order", ge.ExpectColumnPairValuesAToBeGreaterThanB(column_A="discharge", column_B="admission"), [second_id]),
        ("submission_order", ge.ExpectColumnPairValuesAToBeGreaterThanB(column_A="submitted", column_B="admission"), [second_id]),
        ("length_of_stay", ge.ExpectColumnPairValuesToBeEqual(column_A="length_days", column_B="computed_days"), [second_id]),
        ("reported_amount", ge.ExpectColumnPairValuesToBeEqual(column_A="reported_total", column_B="amount"), [second_id]),
        ("charge_balance", ge.ExpectColumnPairValuesToBeEqual(column_A="bill_total", column_B="amount"), [second_id]),
        ("reimbursement_limit", ge.ExpectColumnPairValuesAToBeGreaterThanB(column_A="amount", column_B="self_pay", or_equal=True), [second_id]),
    ]


def check(snapshot, batch_id, departments, providers):
    if version("great-expectations") != "1.9.3":
        raise RuntimeError("PoC requires Great Expectations Core 1.9.3")
    first, second = snapshot
    rules = _rules(first[0], second[0], departments, providers)
    context = gx.get_context(
        mode="ephemeral",
        project_config=DataContextConfig(
            store_backend_defaults=InMemoryStoreBackendDefaults(),
            progress_bars=ProgressBarsConfig(globally=False),
            analytics_enabled=False,
        ),
    )
    source = context.data_sources.add_pandas(name="synthetic")
    definition = source.add_dataframe_asset(name="visits").add_batch_definition_whole_dataframe("batch")

    def evaluate(invalid, reverse=False):
        frame = _frame(snapshot, invalid)
        if reverse:
            frame = frame.iloc[::-1].reset_index(drop=True)
        data = definition.get_batch(batch_parameters={"dataframe": frame})
        findings = []
        for rule_id, expectation, bad_ids in rules:
            result = data.validate(
                expectation,
                result_format={
                    "result_format": "COMPLETE",
                    "unexpected_index_column_names": ["visit_id"],
                    "return_unexpected_index_query": False,
                },
            )
            observed_ids = sorted(int(row["visit_id"]) for row in result.result.get("unexpected_index_list", []))
            expected = bad_ids if invalid else []
            if observed_ids != expected or bool(result.success) != (not expected):
                raise AssertionError(f"{rule_id}: expected {expected}, got {observed_ids} (success={result.success})")
            findings.extend((batch_id, RULE_VERSION, rule_id, row_id) for row_id in observed_ids)
        return findings

    positive = evaluate(False)
    negative = evaluate(True)
    repeated = evaluate(True, reverse=True)
    distinct = sorted(set(negative + repeated))
    if positive or not negative or negative != repeated or len(distinct) != len(negative):
        raise AssertionError("Quality gate or stable finding identity failed")
    return {
        "engine": version("great-expectations"),
        "rule_version": RULE_VERSION,
        "rules": [rule_id for rule_id, _, _ in rules],
        "positive_eligible": not positive,
        "negative_eligible": not negative,
        "repeated_finding_count": len(repeated),
        "findings": [{"batch_id": batch, "rule_version": revision, "rule_id": rule, "visit_id": visit} for batch, revision, rule, visit in distinct],
    }
