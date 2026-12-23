"""Unit tests for the pure calculation engine (no database required)."""
from __future__ import annotations

import pandas as pd
import pytest

import main
from lob import LOB, LOBValidationError

ATTRS = {"region": "China", "lob": "Property", "type": "Treaty", "nature": "Proportional"}


def _assumptions(rows: list[tuple[int, int, float, float, float]]) -> pd.DataFrame:
    records = []
    for uy, uq, epi, lr, acqr in rows:
        records.extend(
            [
                {"bp_code": "ABAA", "UY": uy, "UQ": uq, "assumption_type": "EPI", "in_value": epi},
                {"bp_code": "ABAA", "UY": uy, "UQ": uq, "assumption_type": "LR", "in_value": lr},
                {"bp_code": "ABAA", "UY": uy, "UQ": uq, "assumption_type": "AcqR", "in_value": acqr},
            ]
        )
    return pd.DataFrame(records)


def _pattern(points: list[tuple[int, float]], basis: str = "ALL") -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"bp_code": "ABAA", "assumption_type": "Earned Pattern", "ri_basis": basis, "DQ": dq, "in_value": val}
            for dq, val in points
        ]
    )


def _sample_lob() -> LOB:
    assumptions = _assumptions(
        [
            (2027, 1, 100.0, 0.5, 0.2),
            (2027, 2, 200.0, 0.6, 0.1),
            (2027, 4, 100.0, 0.5, 0.2),
        ]
    )
    return LOB("ABAA", ATTRS, assumptions, _pattern([(1, 0.5), (2, 0.3), (3, 0.2)]))


def test_uy_ultimates_formulas_and_totals() -> None:
    result = _sample_lob().calculate()
    uy = pd.DataFrame(result.uy_rows).set_index(["UY", "UQ"])

    assert len(uy) == 3
    # UL = EPI x LR, UAC = EPI x AcqR, UY Profit = EPI - UL - UAC
    assert uy.loc[(2027, 1), "ul"] == pytest.approx(50.0)
    assert uy.loc[(2027, 1), "uac"] == pytest.approx(20.0)
    assert uy.loc[(2027, 1), "uy_profit"] == pytest.approx(30.0)
    assert uy.loc[(2027, 2), "ul"] == pytest.approx(120.0)
    assert uy.loc[(2027, 2), "uac"] == pytest.approx(20.0)
    assert uy.loc[(2027, 2), "uy_profit"] == pytest.approx(60.0)

    assert uy["epi"].sum() == pytest.approx(400.0)
    assert uy["ul"].sum() == pytest.approx(220.0)
    assert uy["uac"].sum() == pytest.approx(60.0)
    assert uy["uy_profit"].sum() == pytest.approx(120.0)
    assert (uy["epi"] - uy["ul"] - uy["uac"]).sum() == pytest.approx(uy["uy_profit"].sum())


def test_fy_earned_spread_timing_and_reconciliation() -> None:
    result = _sample_lob().calculate()
    fy = pd.DataFrame(result.fy_rows)
    # Zero factors would produce no rows; the pattern has three nonzero points per cohort.
    assert len(fy) == 9
    assert set(fy["fy_quarter"]) == {"2027Q1", "2027Q2", "2027Q3", "2027Q4", "2028Q1", "2028Q2"}

    # Cohort 2027Q1 spreads 100 x [0.5, 0.3, 0.2] into 2027Q1..Q3.
    cohort = fy[(fy["UY"] == 2027) & (fy["UQ"] == 1)].set_index("fy_quarter")
    assert cohort.loc["2027Q1", "gep"] == pytest.approx(50.0)
    assert cohort.loc["2027Q2", "gep"] == pytest.approx(30.0)
    assert cohort.loc["2027Q3", "gep"] == pytest.approx(20.0)
    # GIL = GEP x LR, GEC = GEP x AcqR, FY Profit = GEP - GIL - GEC
    assert cohort.loc["2027Q1", "gil"] == pytest.approx(25.0)
    assert cohort.loc["2027Q1", "gec"] == pytest.approx(10.0)
    assert cohort.loc["2027Q1", "fy_profit"] == pytest.approx(15.0)

    # Cohort 2027Q4 spills into 2028: DQ2 -> 2028Q1, DQ3 -> 2028Q2.
    spill = fy[(fy["UY"] == 2027) & (fy["UQ"] == 4)].set_index("fy_quarter")
    assert spill.loc["2027Q4", "gep"] == pytest.approx(50.0)
    assert spill.loc["2028Q1", "gep"] == pytest.approx(30.0)
    assert spill.loc["2028Q2", "gep"] == pytest.approx(20.0)

    by_year = fy.groupby("fy_year")[["gep", "gil", "gec", "fy_profit"]].sum()
    assert by_year.loc[2027, "gep"] == pytest.approx(350.0)
    assert by_year.loc[2028, "gep"] == pytest.approx(50.0)
    # Earned results reconcile to ultimate results when the Earned Pattern sums to 1.
    assert fy["gep"].sum() == pytest.approx(400.0)
    assert fy["gil"].sum() == pytest.approx(220.0)
    assert fy["gec"].sum() == pytest.approx(60.0)
    assert fy["fy_profit"].sum() == pytest.approx(120.0)


def test_calendar_quarter_arithmetic() -> None:
    assert LOB.calendar_quarter(2027, 1, 1) == (2027, 1)
    assert LOB.calendar_quarter(2027, 4, 2) == (2028, 1)
    assert LOB.calendar_quarter(2031, 4, 5) == (2032, 4)


def test_earned_pattern_must_sum_to_one() -> None:
    lob = LOB(
        "ABAA",
        ATTRS,
        _assumptions([(2027, 1, 100.0, 0.5, 0.2)]),
        _pattern([(1, 0.5), (2, 0.2)]),
    )
    assert not lob.is_calculable
    assert any("sums to" in issue for issue in lob.validation_issues())
    with pytest.raises(LOBValidationError):
        lob.calculate()


def test_incomplete_grid_and_missing_pattern_are_rejected() -> None:
    assumptions = _assumptions([(2027, 1, 100.0, 0.5, 0.2), (2027, 2, 100.0, 0.5, 0.2)])
    # Remove AcqR for 2027Q1 only: the column still exists, but the cohort grid is incomplete.
    mask = (assumptions["assumption_type"] == "AcqR") & (assumptions["UQ"] == 1)
    assumptions = assumptions[~mask].reset_index(drop=True)
    lob = LOB("ABAA", ATTRS, assumptions, _pattern([(1, 1.0)]))
    assert any("incomplete EPI / LR / AcqR grid" in issue for issue in lob.validation_issues())

    lob_missing_pattern = LOB("ABAA", ATTRS, _assumptions([(2027, 1, 100.0, 0.5, 0.2)]), None)
    assert any("missing Earned Pattern" in issue for issue in lob_missing_pattern.validation_issues())


def test_out_of_bounds_assumptions_are_rejected() -> None:
    lob = LOB("ABAA", ATTRS, _assumptions([(2027, 1, 100.0, 2.5, 0.2)]), _pattern([(1, 1.0)]))
    assert any("LR must be between" in issue for issue in lob.validation_issues())


def test_calculate_snapshot_loops_over_lobs_and_skips_without_data() -> None:
    lobs = pd.DataFrame(
        [
            {"bp_code": "ABAA", **ATTRS},
            {"bp_code": "ABAB", **ATTRS},
        ]
    )
    assumptions = _assumptions([(2027, 1, 100.0, 0.5, 0.2), (2027, 2, 100.0, 0.6, 0.2), (2027, 3, 100.0, 0.5, 0.2), (2027, 4, 100.0, 0.6, 0.2)])
    outcome = main.calculate_snapshot(lobs, assumptions, _pattern([(1, 1.0)]))

    assert outcome.ok
    assert outcome.lobs_processed == 1
    assert outcome.lobs_skipped == 1
    assert len(outcome.uy_rows) == 4
    assert len(outcome.fy_rows) == 4
    assert "ABAB" in outcome.message
    assert "Calculated 1 of 2 LOBs" in outcome.message
    assert {row["bp_code"] for row in outcome.uy_rows} == {"ABAA"}
