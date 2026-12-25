"""Calculation engine entry point.

``main.py`` loops the calculations over each LOB in a batch and writes the
results to the DWD tables ``dwd_uy_result`` and ``dwd_fy_result``.  Every run
(including failures) is recorded in ``dwd_run_log``.

The Streamlit app imports :func:`run_batch` and :func:`run_all_batches`; the
module can also be used from the command line:

    python main.py                  # calculate every batch
    python main.py --batch-id 1     # calculate one batch
    python main.py --init-db        # create tables / views only
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd
from sqlalchemy import text

import db
from lob import LOB

RUN_TYPE_CALC = "CALC"
MESSAGE_MAX_LEN = 1000

_INSERT_UY_SQL = """
INSERT INTO dwd_uy_result
    (batch_id, bp_code, uy, uq, epi, lr, acq_r, ul, uac, uy_profit)
VALUES
    (:batch_id, :bp_code, :uy, :uq, :epi, :lr, :acq_r, :ul, :uac, :uy_profit)
"""

_INSERT_FY_SQL = """
INSERT INTO dwd_fy_result
    (batch_id, bp_code, uy, uq, fy, dq, epi, lr, acq_r, earned_pattern,
     gep, gil, gec, fy_profit)
VALUES
    (:batch_id, :bp_code, :uy, :uq, :fy, :dq, :epi, :lr, :acq_r, :earned_pattern,
     :gep, :gil, :gec, :fy_profit)
"""


@dataclass
class RunResult:
    """Outcome of one calculation run."""

    run_id: int | None
    batch_id: int
    batch_name: str
    status: str  # SUCCESS or FAILED
    lobs_processed: int = 0
    uy_rows: int = 0
    fy_rows: int = 0
    rows_written: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    message: str = ""

    @property
    def duration_s(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


def _truncate(message: str) -> str:
    return message if len(message) <= MESSAGE_MAX_LEN else message[: MESSAGE_MAX_LEN - 3] + "..."


def _fetch_batch(batch_id: int) -> dict[str, Any]:
    batch = db.read_sql(
        """
        SELECT batch_id, batch_name, valuation_quarter, valuation_round
        FROM ods_batch
        WHERE batch_id = :batch_id
        """,
        {"batch_id": batch_id},
    )
    if batch.empty:
        raise ValueError(f"Batch {batch_id} does not exist.")
    row = batch.iloc[0]
    return {
        "batch_id": int(row["batch_id"]),
        "batch_name": str(row["batch_name"]),
        "valuation_quarter": str(row["valuation_quarter"]),
        "valuation_round": int(row["valuation_round"]),
    }


def _calculate_batch(
    quarter: str, valuation_round: int
) -> tuple[pd.DataFrame, pd.DataFrame, list[str], list[str]]:
    """Calculate every LOB present in a batch's ODS inputs.

    Returns ``(uy_df, fy_df, lob_codes, warnings)``.
    """
    params = {"q": quarter, "r": valuation_round}

    data = db.read_sql(
        """
        SELECT bp_code, assumption_type, UY AS uy, UQ AS uq, in_value
        FROM ods_data_nb
        WHERE valuation_quarter = :q AND valuation_round = :r
        ORDER BY bp_code, UY, UQ, assumption_type
        """,
        params,
    )
    if data.empty:
        raise ValueError(
            f"Batch {quarter} R{valuation_round} has no input rows in ods_data_nb."
        )
    if data["bp_code"].isna().any() or (
        data["bp_code"].astype(str).str.strip() == ""
    ).any():
        raise ValueError("ods_data_nb contains rows with a blank bp_code.")

    pattern = db.read_sql(
        """
        SELECT bp_code, DQ AS dq, in_value
        FROM ods_pattern
        WHERE valuation_quarter = :q
          AND valuation_round = :r
          AND LOWER(TRIM(assumption_type)) = 'earned pattern'
        ORDER BY bp_code, DQ
        """,
        params,
    )
    if pattern.empty:
        raise ValueError(
            f"Batch {quarter} R{valuation_round} has no Earned Pattern rows in ods_pattern."
        )
    if pattern["bp_code"].isna().any():
        raise ValueError("ods_pattern contains Earned Pattern rows with a blank bp_code.")

    lobs = db.read_sql(
        """
        SELECT bp_code, region, lob, `type` AS `type`, nature
        FROM ads_lob_dim
        """
    )
    lob_master: dict[str, dict[str, Any]] = {}
    for _, row in lobs.iterrows():
        code = str(row["bp_code"]).strip().upper()
        lob_master[code] = {
            "region": row["region"],
            "lob": row["lob"],
            "type": row["type"],
            "nature": row["nature"],
        }

    data = data.copy()
    data["bp_code"] = data["bp_code"].astype(str).str.strip().str.upper()
    pattern = pattern.copy()
    pattern["bp_code"] = pattern["bp_code"].astype(str).str.strip().str.upper()

    bp_codes = sorted(data["bp_code"].unique().tolist())
    unknown = [bp for bp in bp_codes if bp not in lob_master]
    if unknown:
        raise ValueError(
            "LOB code(s) not found in ods_lob: " + ", ".join(unknown) + "."
        )

    uy_parts: list[pd.DataFrame] = []
    fy_parts: list[pd.DataFrame] = []
    warnings: list[str] = []

    for bp_code in bp_codes:
        info = lob_master[bp_code]
        lob = LOB(
            bp_code=bp_code,
            data_nb=data[data["bp_code"] == bp_code],
            earned_pattern=pattern[pattern["bp_code"] == bp_code],
            region=info["region"],
            lob=info["lob"],
            type=info["type"],
            nature=info["nature"],
        )
        result = lob.run()
        if result.fy.empty:
            raise ValueError(f"LOB {bp_code}: FY calculation produced no rows.")
        uy_parts.append(result.uy)
        fy_parts.append(result.fy)
        warnings.extend(result.warnings)

    uy_df = pd.concat(uy_parts, ignore_index=True)
    fy_df = pd.concat(fy_parts, ignore_index=True)
    return uy_df, fy_df, bp_codes, warnings


def _uy_records(batch_id: int, df: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {
            "batch_id": int(batch_id),
            "bp_code": str(r.bp_code),
            "uy": int(r.uy),
            "uq": int(r.uq),
            "epi": float(r.epi),
            "lr": float(r.lr),
            "acq_r": float(r.acq_r),
            "ul": float(r.ul),
            "uac": float(r.uac),
            "uy_profit": float(r.uy_profit),
        }
        for r in df.itertuples(index=False)
    ]


def _fy_records(batch_id: int, df: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {
            "batch_id": int(batch_id),
            "bp_code": str(r.bp_code),
            "uy": int(r.uy),
            "uq": int(r.uq),
            "fy": int(r.fy),
            "dq": int(r.dq),
            "epi": float(r.epi),
            "lr": float(r.lr),
            "acq_r": float(r.acq_r),
            "earned_pattern": float(r.earned_pattern),
            "gep": float(r.gep),
            "gil": float(r.gil),
            "gec": float(r.gec),
            "fy_profit": float(r.fy_profit),
        }
        for r in df.itertuples(index=False)
    ]


def _read_log_times(run_id: int) -> tuple[datetime | None, datetime | None]:
    log = db.read_sql(
        "SELECT started_at, finished_at FROM dwd_run_log WHERE run_id = :run_id",
        {"run_id": run_id},
    )
    if log.empty:
        return None, None
    started = log.iloc[0]["started_at"]
    finished = log.iloc[0]["finished_at"]
    return (
        started.to_pydatetime() if pd.notna(started) else None,
        finished.to_pydatetime() if pd.notna(finished) else None,
    )


def run_batch(batch_id: int) -> RunResult:
    """Calculate one batch, overwrite its DWD results and write a run log entry.

    Calculation errors are caught, logged as FAILED and returned in the
    :class:`RunResult`; they do not raise.  An unknown ``batch_id`` raises
    ``ValueError``.
    """
    batch = _fetch_batch(batch_id)

    with db.get_engine().begin() as conn:
        res = conn.execute(
            text(
                """
                INSERT INTO dwd_run_log
                    (batch_id, batch_name, run_type, status, started_at)
                VALUES
                    (:batch_id, :batch_name, :run_type, 'RUNNING', NOW(3))
                """
            ),
            {
                "batch_id": batch["batch_id"],
                "batch_name": batch["batch_name"],
                "run_type": RUN_TYPE_CALC,
            },
        )
        run_id = int(res.lastrowid)

    status = "FAILED"
    lobs_processed = 0
    uy_rows = 0
    fy_rows = 0
    message = ""

    try:
        uy_df, fy_df, bp_codes, warnings = _calculate_batch(
            batch["valuation_quarter"], batch["valuation_round"]
        )
        lobs_processed = len(bp_codes)
        uy_rows = len(uy_df)
        fy_rows = len(fy_df)
        rows_written = uy_rows + fy_rows

        message = (
            f"Calculated {lobs_processed} LOB(s) ({', '.join(bp_codes)}). "
            f"Wrote {uy_rows} UY rows and {fy_rows} FY rows to DWD."
        )
        if warnings:
            message += " Warnings: " + " | ".join(warnings)
        message = _truncate(message)

        uy_records = _uy_records(batch_id, uy_df)
        fy_records = _fy_records(batch_id, fy_df)

        with db.get_engine().begin() as conn:
            conn.execute(
                text("DELETE FROM dwd_uy_result WHERE batch_id = :batch_id"),
                {"batch_id": batch_id},
            )
            conn.execute(
                text("DELETE FROM dwd_fy_result WHERE batch_id = :batch_id"),
                {"batch_id": batch_id},
            )
            if uy_records:
                conn.execute(text(_INSERT_UY_SQL), uy_records)
            if fy_records:
                conn.execute(text(_INSERT_FY_SQL), fy_records)
            conn.execute(
                text(
                    """
                    UPDATE dwd_run_log
                    SET status = 'SUCCESS',
                        finished_at = NOW(3),
                        lobs_processed = :lobs,
                        rows_written = :rows,
                        message = :message
                    WHERE run_id = :run_id
                    """
                ),
                {
                    "lobs": lobs_processed,
                    "rows": rows_written,
                    "message": message,
                    "run_id": run_id,
                },
            )
        status = "SUCCESS"
    except Exception as exc:  # calculation / write failure -> log and return
        message = _truncate(f"{type(exc).__name__}: {exc}")
        lobs_processed = 0
        uy_rows = 0
        fy_rows = 0
        with db.get_engine().begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE dwd_run_log
                    SET status = 'FAILED',
                        finished_at = NOW(3),
                        lobs_processed = 0,
                        rows_written = 0,
                        message = :message
                    WHERE run_id = :run_id
                    """
                ),
                {"message": message, "run_id": run_id},
            )

    started_at, finished_at = _read_log_times(run_id)
    return RunResult(
        run_id=run_id,
        batch_id=batch["batch_id"],
        batch_name=batch["batch_name"],
        status=status,
        lobs_processed=lobs_processed,
        uy_rows=uy_rows,
        fy_rows=fy_rows,
        rows_written=uy_rows + fy_rows,
        started_at=started_at,
        finished_at=finished_at,
        message=message,
    )


def run_all_batches() -> list[RunResult]:
    """Calculate every batch in chronological order."""
    batches = db.read_sql(
        """
        SELECT batch_id
        FROM ods_batch
        ORDER BY valuation_quarter, valuation_round
        """
    )
    return [run_batch(int(batch_id)) for batch_id in batches["batch_id"].tolist()]


def _print_result(result: RunResult) -> None:
    print(f"[{result.status}] {result.batch_name} (batch_id={result.batch_id}) - {result.message}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Calculate business-plan results for one or all batches."
    )
    parser.add_argument(
        "--init-db",
        action="store_true",
        help="Create/refresh DWD tables and ADS views (idempotent).",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--batch-id", type=int, help="Calculate one batch by batch_id.")
    group.add_argument("--all", action="store_true", help="Calculate all batches (default).")
    args = parser.parse_args(argv)

    if args.init_db:
        db.init_schema()
        print("Schema initialised.")
        if args.batch_id is None and not args.all:
            return 0

    if args.batch_id is not None:
        results = [run_batch(args.batch_id)]
    else:
        results = run_all_batches()

    if not results:
        print("No batches found.")
        return 0

    for result in results:
        _print_result(result)
    return 1 if any(result.status != "SUCCESS" for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
