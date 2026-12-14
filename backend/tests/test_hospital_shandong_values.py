import pytest
from openpyxl import Workbook

from app.scripts.import_shandong_2026 import checksum, prepare_values


def test_value_candidates_preserve_codes_and_require_unambiguous_sources(tmp_path):
    folder = tmp_path / "普通值域"
    folder.mkdir()
    catalog = {"document": {"sha256": "test"}, "value_sets": []}
    for name in ["等级", "重复", "多表"]:
        book = Workbook()
        sheet = book.active
        sheet.append(["值域代码", "值域含义"])
        sheet.append([1, "一级"])
        sheet["A2"].number_format = "00"
        if name == "重复":
            sheet.append(["01", "另一个含义"])
        if name == "多表":
            book.create_sheet("补充").append(["补充说明"])
        path = folder / f"{name}.xlsx"
        book.save(path)
        catalog["value_sets"].append(
            {
                "file": path.relative_to(tmp_path).as_posix(),
                "format": "xlsx",
                "sha256": checksum(path),
            }
        )

    result = prepare_values(catalog, tmp_path)
    (candidate,) = result["candidates"]
    assert candidate["entries"] == [{"code": "01", "title": "一级", "row": 2}]
    duplicate, ambiguous = result["pending"]
    assert duplicate["findings"][0]["first_row"] == 2
    assert duplicate["findings"][0]["row"] == 3
    assert ambiguous["sheets"] == ["Sheet", "补充"]

    (folder / "等级.xlsx").write_bytes(b"changed")
    with pytest.raises(ValueError, match="原件不一致"):
        prepare_values(catalog, tmp_path)
