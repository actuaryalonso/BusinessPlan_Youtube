"""Unit tests for Excel template generation and ODS upload validation."""
from __future__ import annotations

import io

import openpyxl
import pandas as pd

import excel_io


def _valid_tables():
    lobs = pd.DataFrame(
        [
            {"bp_code": "ABAA", "region": "China", "lob": "Property", "type": "Treaty", "nature": "Proportional"},
            {"bp_code": "ABAB", "region": "China", "lob": "Property", "type": "Treaty", "nature": "Non Proportional"},
        ]
    )
    nb_rows = []
    for uy in (2027, 2028):
        for uq in (1, 2, 3, 4):
            nb_rows.extend(
                [
                    {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ABAA",
                     "assumption_type": "EPI", "UY": uy, "UQ": uq, "in_value": 100.0},
                    {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ABAA",
                     "assumption_type": "LR", "UY": uy, "UQ": uq, "in_value": 0.5},
                    {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ABAA",
                     "assumption_type": "AcqR", "UY": uy, "UQ": uq, "in_value": 0.2},
                ]
            )
    nb = pd.DataFrame(nb_rows)
    patterns = pd.DataFrame(
        [
            {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ABAA",
             "assumption_type": "Earned Pattern", "ri_basis": "ALL", "DQ": 1, "in_value": 0.6},
            {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ABAA",
             "assumption_type": "Earned Pattern", "ri_basis": "ALL", "DQ": 2, "in_value": 0.4},
            {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ABAA",
             "assumption_type": "Written Pattern", "ri_basis": "ALL", "DQ": 1, "in_value": 1.0},
        ]
    )
    return lobs, nb, patterns


def _roundtrip(lobs: pd.DataFrame, nb: pd.DataFrame, patterns: pd.DataFrame) -> bytes:
    return excel_io.build_current_data_workbook(lobs, nb, patterns)


def _mutate_workbook(data: bytes, sheet: str, mutate) -> bytes:
    wb = openpyxl.load_workbook(io.BytesIO(data))
    mutate(wb[sheet])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_blank_template_has_expected_sheets_and_headers() -> None:
    data = excel_io.build_template_workbook()
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Instructions", "ods_lob", "ods_data_nb", "ods_pattern"]
    assert [c.value for c in wb["ods_lob"][1]] == excel_io.HEADERS["ods_lob"]
    assert [c.value for c in wb["ods_data_nb"][1]] == excel_io.HEADERS["ods_data_nb"]
    assert [c.value for c in wb["ods_pattern"][1]] == excel_io.HEADERS["ods_pattern"]


def test_blank_template_is_rejected_as_empty() -> None:
    parsed = excel_io.parse_upload(excel_io.build_template_workbook())
    assert not parsed.ok
    assert any("at least one LOB row" in e for e in parsed.errors)


def test_valid_workbook_roundtrip() -> None:
    lobs, nb, patterns = _valid_tables()
    parsed = excel_io.parse_upload(_roundtrip(lobs, nb, patterns))
    assert parsed.ok, parsed.errors
    assert parsed.counts() == {"lob": 2, "nb": 24, "pattern": 3}
    assert list(parsed.nb.columns) == excel_io.HEADERS["ods_data_nb"]
    assert parsed.nb["in_value"].sum() == 8 * 100.0 + 8 * 0.5 + 8 * 0.2
    assert parsed.patterns["DQ"].tolist() == [1, 2, 1]  # Earned DQ1, Earned DQ2, Written DQ1


def test_earned_pattern_must_sum_to_one() -> None:
    lobs, nb, patterns = _valid_tables()
    data = _roundtrip(lobs, nb, patterns)

    def halve_earned(ws):
        for row in range(2, ws.max_row + 1):
            if ws.cell(row=row, column=4).value == "Earned Pattern":
                ws.cell(row=row, column=7).value = float(ws.cell(row=row, column=7).value) * 0.5

    parsed = excel_io.parse_upload(_mutate_workbook(data, "ods_pattern", halve_earned))
    assert not parsed.ok
    assert any("sums to" in e and "must equal 1.0" in e for e in parsed.errors)


def test_incomplete_grid_unknown_lob_and_unknown_type_are_reported() -> None:
    lobs, nb, patterns = _valid_tables()
    bad_nb = nb.copy()
    # Remove one AcqR row -> incomplete grid.
    drop_idx = bad_nb[(bad_nb["assumption_type"] == "AcqR")].index[0]
    bad_nb = bad_nb.drop(drop_idx)
    # Add a row for an unknown bp_code and a bad assumption type.
    extra = pd.DataFrame(
        [
            {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ZZZZ",
             "assumption_type": "EPI", "UY": 2027, "UQ": 1, "in_value": 10.0},
            {"valuation_quarter": "2026Q4", "valuation_round": 1, "bp_code": "ABAA",
             "assumption_type": "XYZ", "UY": 2027, "UQ": 1, "in_value": 1.0},
        ]
    )
    bad_nb = pd.concat([bad_nb, extra], ignore_index=True)
    parsed = excel_io.parse_upload(_roundtrip(lobs, bad_nb, patterns))
    assert not parsed.ok
    assert any("not defined in ods_lob" in e for e in parsed.errors)
    assert any("must be one of EPI, LR or AcqR" in e for e in parsed.errors)
    assert any("incomplete assumption grid" in e for e in parsed.errors)


def test_single_valuation_basis_and_bounds_validation() -> None:
    lobs, nb, patterns = _valid_tables()
    bad_nb = nb.copy()
    bad_nb.loc[0, "valuation_quarter"] = "2027Q1"  # second valuation basis in the same sheet
    bad_nb.loc[1, "in_value"] = -5.0  # LR negative
    parsed = excel_io.parse_upload(_roundtrip(lobs, bad_nb, patterns))
    assert not parsed.ok
    assert any("share one valuation_quarter" in e for e in parsed.errors)
    assert any("must be between" in e or "must be >=" in e for e in parsed.errors)


def test_non_workbook_bytes_are_rejected_cleanly() -> None:
    parsed = excel_io.parse_upload(b"not an xlsx file")
    assert not parsed.ok
    assert "Could not read the file" in parsed.errors[0]
