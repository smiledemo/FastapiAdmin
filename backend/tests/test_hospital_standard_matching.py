from app.plugin.module_hospital.integration.standard_matching import Record, match_records


def test_detail_matching_distinguishes_split_merge_conflicts_and_invalid_identity():
    before = [
        ("same", "a"), ("single", "split"), ("old-one", "merge"), ("old-two", "merge"),
        ("replaced", "uncertain"), ("h-only", None), ("duplicate", "duplicate"), ("duplicate", "duplicate"),
    ]
    after = [
        ("same", "a"), ("split-1", "split"), ("split-2", "split"), ("merged", "merge"), ("new-id", "uncertain"),
        ("p-only", None), ("duplicate", "duplicate"), (None, "invalid"),
    ]

    def rows(values):
        return [Record(index, {"id": key, "parent": parent}, {}) for index, (key, parent) in enumerate(values, 1)]

    result = match_records(rows(before), rows(after), ["id"], ["parent"])
    assert result.totals()["groups"] == {
        "matched": 1, "split_candidate": 1, "merge_candidate": 1, "unmatchable": 2,
        "hospital_only": 1, "province_only": 1, "key_conflict": 1,
    }
    assert sum(result.hospital.values()) == len(before)
    assert sum(result.province.values()) == len(after)
    split = next(item for item in result.findings if item["kind"] == "split_candidate")
    assert split["hospital_rows"] == [2] and split["province_rows"] == [2, 3]
    matched = next(item for item in result.findings if item["kind"] == "matched")
    assert matched["hospital_rows"] == matched["province_rows"] == [1]
    assert result.totals()["finding_count"] == len(result.findings) - 1
    assert all("values" not in item for item in result.findings)
