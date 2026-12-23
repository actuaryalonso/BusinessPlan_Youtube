"""Business plan calculation engine.

Reads ODS inputs for a valuation batch, creates one LOB instance per ods_lob
row, loops the calculation over all instances, and writes
DWD results (dwd_uy_result, dwd_fy_result) and records an audit row in
dwd_run_log.

Usage:
    python main.py                          # calculate all batches
    python main.py --all                    # calculate all batches
    python main.py --batch 2026Q4 1         # calculate one batch
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Sequence

import pandas as pd
from sqlalchemy import text

from db import ensure_schema, fetch_all, get_engine, write_run_log
from lob import CalculationError, LOB

UY_COLUMNS = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "UY",
    "UQ",
    "epi",
    "lr",
    "acq_r",
    "ul",
    "uac",
    "uy_profit",
]
FY_COLUMNS = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "UY",
    "UQ",
    "DQ",
    "FY",
    "FQ",
    "epi",
    "earned_pattern",
    "gep",
    "lr",
    "gil",
    "acq_r",
    "gec",
    "fy_profit",
]

_INSERT_UY = """
    INSERT INTO dwd_uy_result (
        valuation_quarter, valuation_round, bp_code, UY, UQ,
        epi, lr, acq_r, ul, uac, uy_profit
    ) VALUES (
        :valuation_quarter, :valuation_round, :bp_code, :UY, :UQ,
        :epi, :lr, :acq_r, :ul, :uac, :uy_profit
    )
"""
_INSERT_FY = """
    INSERT INTO dwd_fy_result (
        valuation_quarter, valuation_round, bp_code, UY, UQ, DQ, FY, FQ,
        epi, earned_pattern, gep, lr, gil, acq_r, gec, fy_profit
    ) VALUES (
        :valuation_quarter, :valuation_round, :bp_code, :UY, :UQ, :DQ, :FY, :FQ,
        :epi, :earned_pattern, :gep, :lr, :gil, :acq_r, :gec, :fy_profit
    )
"""


@dataclass
class RunOutcome:
    """Result of one engine run (also serialised into session state by app.py)."""

    valuation_quarter: str
    valuation_round: int
    status: str
    run_id: int | None = None
    rows_read: int = 0
    rows_written: int = 0
    uy_rows: int = 0
    fy_rows: int = 0
    lobs_calculated: int = 0
    warnings: list[str] = field(default_factory=list)
    message: str = ""
    duration_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _records(df: pd.DataFrame, columns: Sequence[str]) -> list[dict[str, Any]]:
    """Convert a DataFrame into py-native dict records for executemany."""
    records: list[dict[str, Any]] = []
    if df.empty:
        return records
    for values in df[list(columns)].itertuples(index=False, name=None):
        record: dict[str, Any] = {}
        for column, value in zip(columns, values):
            if hasattr(value, "item"):
                value = value.item()
            record[column] = value
        records.append(record)
    return records


def calculate_batch(
    valuation_quarter: str,
    valuation_round: int,
) -> dict[str, Any]:
    """Run the pure calculation for one batch without writing to the DWD.

    Raises CalculationError for input/business validation problems.
    """
    quarter = str(valuation_quarter).strip().upper()
    round_no = int(valuation_round)

    lobs = fetch_all(
        "SELECT bp_code, region, lob, `type`, nature FROM ods_lob ORDER BY id"
    )
    if not lobs:
        raise CalculationError("ods_lob is empty; cannot map line-of-business dimensions.")
    known_codes = {str(row["bp_code"]).strip() for row in lobs}

    inputs = fetch_all(
        """
        SELECT valuation_quarter, valuation_round, bp_code, assumption_type,
               UY, UQ, in_value
        FROM ods_data_nb
        WHERE valuation_quarter = :quarter AND valuation_round = :round_no
        ORDER BY bp_code, UY, UQ, assumption_type
        """,
        {"quarter": quarter, "round_no": round_no},
    )
    patterns = fetch_all(
        """
        SELECT valuation_quarter, valuation_round, bp_code, assumption_type,
               ri_basis, DQ, in_value
        FROM ods_pattern
        WHERE valuation_quarter = :quarter AND valuation_round = :round_no
        ORDER BY bp_code, assumption_type, DQ
        """,
        {"quarter": quarter, "round_no": round_no},
    )
    if not inputs:
        raise CalculationError(
            f"Batch {quarter} R{round_no} has no input rows in ods_data_nb; "
            f"nothing to calculate."
        )

    unknown = sorted(
        {
            str(row["bp_code"]).strip()
            for row in [*inputs, *patterns]
            if str(row["bp_code"]).strip() not in known_codes
        }
    )
    if unknown:
        raise CalculationError(
            "bp_code(s) not found in ods_lob: " + ", ".join(unknown) + "."
        )

    inputs_by_lob: dict[str, list[dict[str, Any]]] = defaultdict(list)
    patterns_by_lob: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in inputs:
        inputs_by_lob[str(row["bp_code"]).strip()].append(row)
    for row in patterns:
        patterns_by_lob[str(row["bp_code"]).strip()].append(row)

    uy_rows: list[dict[str, Any]] = []
    fy_rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    calculated_codes: list[str] = []
    skipped_codes: list[str] = []

    # Create one LOB instance per ods_lob row, then loop over all instances.
    # A LOB instance with no input rows is reported as skipped.
    lob_instances: list[LOB] = []
    for row in lobs:
        code = str(row["bp_code"]).strip()
        lob_instances.append(
            LOB(
                bp_code=code,
                valuation_quarter=quarter,
                valuation_round=round_no,
                inputs=inputs_by_lob.get(code, []),
                patterns=patterns_by_lob.get(code, []),
                dimension={
                    "region": row.get("region"),
                    "lob": row.get("lob"),
                    "type": row.get("type"),
                    "nature": row.get("nature"),
                },
            )
        )
    for lob in lob_instances:
        if not lob.inputs:
            skipped_codes.append(lob.bp_code)
            continue
        result = lob.calculate()
        if not result.uy_rows:
            skipped_codes.append(lob.bp_code)
            continue
        calculated_codes.append(lob.bp_code)
        warnings.extend(result.warnings)
        uy_rows.extend(result.uy_rows)
        fy_rows.extend(result.fy_rows)

    if not uy_rows:
        raise CalculationError(
            f"Batch {quarter} R{round_no} produced no results; check inputs."
        )

    uy_df = pd.DataFrame(uy_rows, columns=UY_COLUMNS)
    fy_df = pd.DataFrame(fy_rows, columns=FY_COLUMNS)

    # Invariant: once the earned pattern covers 100% of EPI, total FY profit
    # must equal total UY profit. Flag any difference (e.g. a very short
    # earned pattern) instead of failing silently.
    uy_total = float(uy_df["uy_profit"].sum())
    fy_total = float(fy_df["fy_profit"].sum())
    if abs(fy_total - uy_total) > 1e-6 * max(1.0, abs(uy_total)):
        warnings.append(
            f"Reconciliation: total FY profit ({fy_total:,.2f}) differs from "
            f"total UY profit ({uy_total:,.2f}); check the Earned Pattern."
        )

    message = (
        f"Calculated {len(calculated_codes)} LOB(s): "
        f"{', '.join(calculated_codes)}. Skipped {len(skipped_codes)} LOB(s) "
        f"without inputs."
    )
    return {
        "uy_df": uy_df,
        "fy_df": fy_df,
        "warnings": warnings,
        "rows_read": len(inputs) + len(patterns),
        "lobs_calculated": len(calculated_codes),
        "message": message,
    }


def _log_failure(
    quarter: str,
    round_no: int,
    started_at: datetime,
    started_perf: float,
    message: str,
) -> int | None:
    finished_at = datetime.now()
    duration_ms = int((time.perf_counter() - started_perf) * 1000)
    try:
        with get_engine().begin() as conn:
            run_id = write_run_log(
                conn,
                quarter=quarter,
                round_no=round_no,
                run_type="CALCULATION",
                status="FAILED",
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=duration_ms,
                message=message,
            )
        return run_id
    except Exception:  # pragma: no cover - logging must never mask the error
        return None


def run_batch(valuation_quarter: str, valuation_round: int) -> RunOutcome:
    """Calculate one batch, replace its DWD rows and write the run log.

    Never raises for input/calculation errors: failures are logged and returned
    as RunOutcome(status='FAILED') so the front end can show them.
    """
    quarter = str(valuation_quarter).strip().upper()
    round_no = int(valuation_round)
    started_at = datetime.now()
    started_perf = time.perf_counter()

    try:
        calc = calculate_batch(quarter, round_no)
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        message = str(exc) or exc.__class__.__name__
        run_id = _log_failure(quarter, round_no, started_at, started_perf, message)
        return RunOutcome(
            valuation_quarter=quarter,
            valuation_round=round_no,
            status="FAILED",
            run_id=run_id,
            message=message,
            duration_ms=duration_ms,
        )

    uy_records = _records(calc["uy_df"], UY_COLUMNS)
    fy_records = _records(calc["fy_df"], FY_COLUMNS)
    warnings: list[str] = calc["warnings"]
    warnings_text = "\n".join(warnings) if warnings else None

    try:
        with get_engine().begin() as conn:
            conn.execute(
                text(
                    "DELETE FROM dwd_uy_result "
                    "WHERE valuation_quarter = :q AND valuation_round = :r"
                ),
                {"q": quarter, "r": round_no},
            )
            conn.execute(
                text(
                    "DELETE FROM dwd_fy_result "
                    "WHERE valuation_quarter = :q AND valuation_round = :r"
                ),
                {"q": quarter, "r": round_no},
            )
            if uy_records:
                conn.execute(text(_INSERT_UY), uy_records)
            if fy_records:
                conn.execute(text(_INSERT_FY), fy_records)

            finished_at = datetime.now()
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            run_id = write_run_log(
                conn,
                quarter=quarter,
                round_no=round_no,
                run_type="CALCULATION",
                status="SUCCESS",
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=duration_ms,
                rows_read=int(calc["rows_read"]),
                rows_written=len(uy_records) + len(fy_records),
                lobs_calculated=int(calc["lobs_calculated"]),
                message=calc["message"],
                warnings=warnings_text,
            )
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        message = f"Failed to write DWD results: {exc}"
        run_id = _log_failure(quarter, round_no, started_at, started_perf, message)
        return RunOutcome(
            valuation_quarter=quarter,
            valuation_round=round_no,
            status="FAILED",
            run_id=run_id,
            message=message,
            duration_ms=duration_ms,
        )

    return RunOutcome(
        valuation_quarter=quarter,
        valuation_round=round_no,
        status="SUCCESS",
        run_id=int(run_id),
        rows_read=int(calc["rows_read"]),
        rows_written=len(uy_records) + len(fy_records),
        uy_rows=len(uy_records),
        fy_rows=len(fy_records),
        lobs_calculated=int(calc["lobs_calculated"]),
        warnings=warnings,
        message=calc["message"],
        duration_ms=duration_ms,
    )


def list_batches() -> list[tuple[str, int]]:
    rows = fetch_all(
        "SELECT valuation_quarter, valuation_round FROM ods_batch "
        "ORDER BY valuation_quarter, valuation_round"
    )
    return [(str(row["valuation_quarter"]), int(row["valuation_round"])) for row in rows]


def run_all() -> list[RunOutcome]:
    """Run the engine for every batch, oldest first."""
    outcomes: list[RunOutcome] = []
    for quarter, round_no in list_batches():
        outcomes.append(run_batch(quarter, round_no))
    return outcomes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reinsurance business plan calculation engine."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--all",
        action="store_true",
        help="Calculate every batch (default when --batch is omitted).",
    )
    group.add_argument(
        "--batch",
        nargs=2,
        metavar=("QUARTER", "ROUND"),
        help="Calculate one batch, e.g. --batch 2026Q4 1.",
    )
    return parser


def cli(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    ensure_schema()

    if args.batch:
        quarter, round_text = args.batch
        try:
            round_no = int(round_text)
        except ValueError:
            print(f"Invalid round '{round_text}'; expected an integer.", file=sys.stderr)
            return 2
        outcomes = [run_batch(quarter, round_no)]
    else:
        outcomes = run_all()

    if not outcomes:
        print("No batches found. Create a batch in the app first.")
        return 0

    exit_code = 0
    for outcome in outcomes:
        label = f"{outcome.valuation_quarter} R{outcome.valuation_round}"
        if outcome.status == "SUCCESS":
            print(
                f"[SUCCESS] {label} (run {outcome.run_id}): {outcome.message} "
                f"Rows read={outcome.rows_read}, written={outcome.rows_written}, "
                f"duration={outcome.duration_ms} ms"
            )
        else:
            exit_code = 1
            print(
                f"[FAILED]  {label} (run {outcome.run_id}): {outcome.message}"
            )
        for warning in outcome.warnings:
            print(f"          WARNING: {warning}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(cli())
