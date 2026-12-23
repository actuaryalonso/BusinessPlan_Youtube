"""Service layer for batch administration, assumption edits and uploads.

The Streamlit front end calls these functions instead of issuing SQL directly.
All multi-row writes run in a single transaction.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime
from typing import Any, Iterable

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

import config
from db import fetch_all, get_engine, read_sql, write_run_log
from excel_io import ParsedUpload

QUARTER_RE = re.compile(r"^\d{4}Q[1-4]$")
NO_COPY_LABEL = "None (empty batch)"


# ---------------------------------------------------------------------------
# Batch helpers
# ---------------------------------------------------------------------------
def batch_key(quarter: str, round_no: int) -> str:
    return f"{str(quarter).strip()}|{int(round_no)}"


def parse_batch_key(key: str) -> tuple[str, int]:
    quarter, round_text = str(key).split("|", 1)
    return quarter.strip(), int(round_text)


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        return False
    return isinstance(value, str) and not value.strip()


def format_batch_label(row: Any) -> str:
    """Human friendly batch label used across the app and selectboxes."""
    def _get(name: str) -> Any:
        if isinstance(row, dict):
            return row.get(name)
        return row[name] if name in row else None

    quarter = str(_get("valuation_quarter")).strip()
    round_no = int(_get("valuation_round"))
    label = f"{quarter} · R{round_no}"
    name = _get("batch_name")
    if not _is_blank(name):
        label += f" — {str(name).strip()}"
    return label


def validate_quarter_round(quarter: Any, round_no: Any) -> tuple[str, int]:
    q = str(quarter).strip().upper()
    if not QUARTER_RE.match(q):
        raise ValueError(
            "Valuation quarter must look like 2027Q1 (YYYYQn, where n is 1-4)."
        )
    try:
        r = int(round_no)
    except (TypeError, ValueError):
        raise ValueError("Valuation round must be a positive whole number.") from None
    if r < 1 or float(round_no) != r:
        raise ValueError("Valuation round must be a positive whole number.")
    return q, r


def get_batches() -> pd.DataFrame:
    """Batch summary from the ADS view, oldest first."""
    return read_sql(
        "SELECT * FROM ads_batch_summary ORDER BY valuation_quarter, valuation_round"
    )


def get_batch(quarter: str, round_no: int) -> dict[str, Any] | None:
    rows = fetch_all(
        "SELECT * FROM ads_batch_summary "
        "WHERE valuation_quarter = :q AND valuation_round = :r",
        {"q": quarter, "r": int(round_no)},
    )
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# ODS exports (template / editing)
# ---------------------------------------------------------------------------
def export_lob() -> pd.DataFrame:
    return read_sql(
        "SELECT bp_code, region, lob, `type`, nature FROM ods_lob ORDER BY id"
    )


def export_data_nb(quarter: str, round_no: int) -> pd.DataFrame:
    return read_sql(
        """
        SELECT valuation_quarter, valuation_round, bp_code, assumption_type,
               UY AS uy, UQ AS uq, in_value
        FROM ods_data_nb
        WHERE valuation_quarter = :q AND valuation_round = :r
        ORDER BY bp_code, UY, UQ, FIELD(assumption_type, 'EPI', 'LR', 'AcqR')
        """,
        {"q": quarter, "r": int(round_no)},
    )


def export_pattern(quarter: str, round_no: int) -> pd.DataFrame:
    return read_sql(
        """
        SELECT valuation_quarter, valuation_round, bp_code, assumption_type,
               ri_basis, DQ AS dq, in_value
        FROM ods_pattern
        WHERE valuation_quarter = :q AND valuation_round = :r
        ORDER BY bp_code,
                 FIELD(assumption_type, 'Written Pattern', 'Earned Pattern', 'Payment Pattern'),
                 ri_basis, DQ
        """,
        {"q": quarter, "r": int(round_no)},
    )


def get_editable_inputs(quarter: str, round_no: int) -> pd.DataFrame:
    """One row per bp_code / UY / UQ with editable EPI, LR and AcqR columns."""
    df = read_sql(
        """
        SELECT
            bp_code,
            UY AS uy,
            UQ AS uq,
            MAX(CASE WHEN assumption_type = 'EPI' THEN in_value END) AS EPI,
            MAX(CASE WHEN assumption_type = 'LR' THEN in_value END) AS LR,
            MAX(CASE WHEN assumption_type = 'AcqR' THEN in_value END) AS AcqR
        FROM ods_data_nb
        WHERE valuation_quarter = :q AND valuation_round = :r
        GROUP BY bp_code, UY, UQ
        ORDER BY bp_code, UY, UQ
        """,
        {"q": quarter, "r": int(round_no)},
    )
    return df


# ---------------------------------------------------------------------------
# Native-type helpers
# ---------------------------------------------------------------------------
def _native(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value.item() if hasattr(value, "item") else value


def _records(df: pd.DataFrame, columns: Iterable[str]) -> list[dict[str, Any]]:
    cols = list(columns)
    records: list[dict[str, Any]] = []
    if df.empty:
        return records
    for values in df[cols].itertuples(index=False, name=None):
        records.append({col: _native(val) for col, val in zip(cols, values)})
    return records


def _batch_exists(conn: Connection, quarter: str, round_no: int) -> bool:
    return bool(
        conn.execute(
            text(
                "SELECT 1 FROM ods_batch "
                "WHERE valuation_quarter = :q AND valuation_round = :r"
            ),
            {"q": quarter, "r": round_no},
        ).scalar()
    )


# ---------------------------------------------------------------------------
# Batch administration
# ---------------------------------------------------------------------------
def create_batch(
    valuation_quarter: Any,
    valuation_round: Any,
    copy_from: str | None = None,
    batch_name: str | None = None,
    description: str | None = None,
    created_by: str = "streamlit",
) -> dict[str, Any]:
    """Create a batch, optionally copying assumptions and patterns from another."""
    q, r = validate_quarter_round(valuation_quarter, valuation_round)
    name = None if _is_blank(batch_name) else str(batch_name).strip()[:120]
    desc = None if _is_blank(description) else str(description).strip()[:500]

    copy_q: str | None = None
    copy_r: int | None = None
    if copy_from and copy_from != NO_COPY_LABEL:
        copy_q, copy_r = parse_batch_key(copy_from)
        if copy_q == q and copy_r == r:
            raise ValueError("A new batch cannot be copied from itself.")

    started_at = datetime.now()
    started_perf = time.perf_counter()
    with get_engine().begin() as conn:
        if _batch_exists(conn, q, r):
            raise ValueError(f"Batch {q} R{r} already exists.")
        if copy_q is not None and not _batch_exists(conn, copy_q, int(copy_r)):
            raise ValueError(f"Source batch {copy_q} R{copy_r} was not found.")

        conn.execute(
            text(
                """
                INSERT INTO ods_batch (
                    valuation_quarter, valuation_round, batch_name, description,
                    copied_from_quarter, copied_from_round, created_at, created_by
                ) VALUES (
                    :q, :r, :name, :description,
                    :copy_q, :copy_r, :created_at, :created_by
                )
                """
            ),
            {
                "q": q,
                "r": r,
                "name": name,
                "description": desc,
                "copy_q": copy_q,
                "copy_r": copy_r,
                "created_at": started_at,
                "created_by": created_by,
            },
        )

        copied_data = 0
        copied_pattern = 0
        if copy_q is not None:
            res = conn.execute(
                text(
                    """
                    INSERT INTO ods_data_nb (
                        valuation_quarter, valuation_round, bp_code,
                        assumption_type, UY, UQ, in_value
                    )
                    SELECT :q, :r, bp_code, assumption_type, UY, UQ, in_value
                    FROM ods_data_nb
                    WHERE valuation_quarter = :copy_q AND valuation_round = :copy_r
                    """
                ),
                {"q": q, "r": r, "copy_q": copy_q, "copy_r": int(copy_r)},
            )
            copied_data = max(int(res.rowcount or 0), 0)

            res = conn.execute(
                text(
                    """
                    INSERT INTO ods_pattern (
                        valuation_quarter, valuation_round, bp_code,
                        assumption_type, ri_basis, DQ, in_value
                    )
                    SELECT :q, :r, bp_code, assumption_type, ri_basis, DQ, in_value
                    FROM ods_pattern
                    WHERE valuation_quarter = :copy_q AND valuation_round = :copy_r
                    """
                ),
                {"q": q, "r": r, "copy_q": copy_q, "copy_r": int(copy_r)},
            )
            copied_pattern = max(int(res.rowcount or 0), 0)

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        if copy_q is not None:
            message = (
                f"Created batch {q} R{r} copied from {copy_q} R{copy_r}: "
                f"{copied_data} assumption row(s), {copied_pattern} pattern row(s)."
            )
        else:
            message = f"Created empty batch {q} R{r}."
        run_id = write_run_log(
            conn,
            quarter=q,
            round_no=r,
            run_type="BATCH_CREATE",
            status="SUCCESS",
            started_at=started_at,
            finished_at=datetime.now(),
            duration_ms=duration_ms,
            rows_read=copied_data + copied_pattern,
            rows_written=copied_data + copied_pattern,
            message=message,
        )

    return {
        "valuation_quarter": q,
        "valuation_round": r,
        "batch_key": batch_key(q, r),
        "copied_from": copy_from if copy_q is not None else None,
        "copied_data_rows": copied_data,
        "copied_pattern_rows": copied_pattern,
        "run_id": int(run_id),
    }


def delete_batch(valuation_quarter: str, valuation_round: int) -> dict[str, Any]:
    """Delete a batch and all of its ODS rows and DWD outputs.

    Run-log rows are retained as an audit trail. At least one batch must remain.
    """
    q = str(valuation_quarter).strip().upper()
    r = int(valuation_round)
    started_at = datetime.now()
    started_perf = time.perf_counter()
    params = {"q": q, "r": r}

    with get_engine().begin() as conn:
        if not _batch_exists(conn, q, r):
            raise ValueError(f"Batch {q} R{r} does not exist.")
        total = int(conn.execute(text("SELECT COUNT(*) FROM ods_batch")).scalar() or 0)
        if total <= 1:
            raise ValueError(
                "At least one batch must remain. Create another batch before "
                "deleting this one."
            )

        deleted: dict[str, int] = {}
        for table in (
            "ods_data_nb",
            "ods_pattern",
            "dwd_uy_result",
            "dwd_fy_result",
        ):
            res = conn.execute(
                text(
                    f"DELETE FROM `{table}` "
                    "WHERE valuation_quarter = :q AND valuation_round = :r"
                ),
                params,
            )
            deleted[table] = max(int(res.rowcount or 0), 0)
        res = conn.execute(
            text(
                "DELETE FROM ods_batch "
                "WHERE valuation_quarter = :q AND valuation_round = :r"
            ),
            params,
        )
        deleted["ods_batch"] = max(int(res.rowcount or 0), 0)

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        message = (
            f"Deleted batch {q} R{r}: "
            f"{deleted['ods_data_nb']} assumption row(s), "
            f"{deleted['ods_pattern']} pattern row(s), "
            f"{deleted['dwd_uy_result']} UY result row(s), "
            f"{deleted['dwd_fy_result']} FY result row(s)."
        )
        run_id = write_run_log(
            conn,
            quarter=q,
            round_no=r,
            run_type="BATCH_DELETE",
            status="SUCCESS",
            started_at=started_at,
            finished_at=datetime.now(),
            duration_ms=duration_ms,
            rows_read=deleted["ods_data_nb"] + deleted["ods_pattern"],
            rows_written=0,
            message=message,
        )

    return {"valuation_quarter": q, "valuation_round": r, "deleted": deleted, "run_id": int(run_id)}


# ---------------------------------------------------------------------------
# Assumption updates
# ---------------------------------------------------------------------------
def update_assumptions(
    valuation_quarter: str,
    valuation_round: int,
    changes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Persist EPI/LR/AcqR cell edits for one batch.

    Each change: {bp_code, UY, UQ, assumption_type, in_value}.
    """
    if not changes:
        raise ValueError("No changes to save.")
    q = str(valuation_quarter).strip().upper()
    r = int(valuation_round)
    started_at = datetime.now()
    started_perf = time.perf_counter()

    prepared: list[dict[str, Any]] = []
    descriptions: list[str] = []
    for change in changes:
        bp_code = str(change["bp_code"]).strip()
        uy = int(change["UY"])
        uq = int(change["UQ"])
        atype = str(change["assumption_type"]).strip()
        if atype not in config.ASSUMPTION_TYPE_SET:
            raise ValueError(f"Unsupported assumption type: {atype}.")
        try:
            value = float(change["in_value"])
        except (TypeError, ValueError):
            raise ValueError(
                f"{bp_code} UY {uy} Q{uq} {atype}: value is not numeric."
            ) from None
        if not math.isfinite(value) or value < 0:
            raise ValueError(
                f"{bp_code} UY {uy} Q{uq} {atype}: value must be a finite, "
                f"non-negative number."
            )
        prepared.append(
            {
                "q": q,
                "r": r,
                "bp_code": bp_code,
                "UY": uy,
                "UQ": uq,
                "assumption_type": atype,
                "in_value": value,
            }
        )
        descriptions.append(f"{bp_code} UY{uy} Q{uq} {atype}={value:.6g}")

    with get_engine().begin() as conn:
        if not _batch_exists(conn, q, r):
            raise ValueError(f"Batch {q} R{r} does not exist.")
        for item in prepared:
            res = conn.execute(
                text(
                    """
                    UPDATE ods_data_nb
                    SET in_value = :in_value
                    WHERE valuation_quarter = :q
                      AND valuation_round = :r
                      AND bp_code = :bp_code
                      AND assumption_type = :assumption_type
                      AND UY = :UY
                      AND UQ = :UQ
                    """
                ),
                item,
            )
            if res.rowcount == 0:
                exists = conn.execute(
                    text(
                        """
                        SELECT 1 FROM ods_data_nb
                        WHERE valuation_quarter = :q AND valuation_round = :r
                          AND bp_code = :bp_code AND assumption_type = :assumption_type
                          AND UY = :UY AND UQ = :UQ
                        """
                    ),
                    item,
                ).scalar()
                if not exists:
                    raise ValueError(
                        f"Input row not found for {item['bp_code']} UY {item['UY']} "
                        f"Q{item['UQ']} {item['assumption_type']}."
                    )
        message = "Updated " + "; ".join(descriptions) + "."
        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        run_id = write_run_log(
            conn,
            quarter=q,
            round_no=r,
            run_type="ASSUMPTION_UPDATE",
            status="SUCCESS",
            started_at=started_at,
            finished_at=datetime.now(),
            duration_ms=duration_ms,
            rows_read=len(prepared),
            rows_written=len(prepared),
            message=message[:60000],
            warnings=None,
        )

    return {"batch_key": batch_key(q, r), "updated": len(prepared), "run_id": int(run_id)}


# ---------------------------------------------------------------------------
# Upload application
# ---------------------------------------------------------------------------
def apply_upload(
    upload: ParsedUpload,
    valuation_quarter: str,
    valuation_round: int,
    actor: str = "streamlit",
) -> dict[str, Any]:
    """Write a validated upload to ODS for the target batch.

    ods_lob rows are upserted by bp_code. ods_data_nb and ods_pattern rows
    replace the target batch's rows for each sheet present in the workbook.
    """
    if not upload.ok:
        raise ValueError("The workbook has validation errors; fix them before applying.")
    if not (upload.has_lob or upload.has_data or upload.has_pattern):
        raise ValueError("The workbook contains no ODS sheets to apply.")

    q = str(valuation_quarter).strip().upper()
    r = int(valuation_round)
    started_at = datetime.now()
    started_perf = time.perf_counter()

    lob_count = data_count = pattern_count = 0
    with get_engine().begin() as conn:
        if not _batch_exists(conn, q, r):
            raise ValueError(f"Target batch {q} R{r} does not exist.")

        if upload.has_lob and not upload.lob.empty:
            lob_records = _records(upload.lob, ["bp_code", "region", "lob", "type", "nature"])
            conn.execute(
                text(
                    """
                    INSERT INTO ods_lob (bp_code, region, lob, `type`, nature)
                    VALUES (:bp_code, :region, :lob, :type, :nature)
                    ON DUPLICATE KEY UPDATE
                        region = VALUES(region),
                        lob = VALUES(lob),
                        `type` = VALUES(`type`),
                        nature = VALUES(nature)
                    """
                ),
                lob_records,
            )
            lob_count = len(lob_records)

        if upload.has_data and not upload.data_nb.empty:
            conn.execute(
                text(
                    "DELETE FROM ods_data_nb "
                    "WHERE valuation_quarter = :q AND valuation_round = :r"
                ),
                {"q": q, "r": r},
            )
            data_records = []
            for record in _records(upload.data_nb, [*_data_cols()]):
                data_records.append(
                    {
                        "valuation_quarter": q,
                        "valuation_round": r,
                        "bp_code": record["bp_code"],
                        "assumption_type": record["assumption_type"],
                        "UY": int(record["uy"]),
                        "UQ": int(record["uq"]),
                        "in_value": float(record["in_value"]),
                    }
                )
            conn.execute(
                text(
                    """
                    INSERT INTO ods_data_nb (
                        valuation_quarter, valuation_round, bp_code,
                        assumption_type, UY, UQ, in_value
                    ) VALUES (
                        :valuation_quarter, :valuation_round, :bp_code,
                        :assumption_type, :UY, :UQ, :in_value
                    )
                    """
                ),
                data_records,
            )
            data_count = len(data_records)

        if upload.has_pattern and not upload.pattern.empty:
            conn.execute(
                text(
                    "DELETE FROM ods_pattern "
                    "WHERE valuation_quarter = :q AND valuation_round = :r"
                ),
                {"q": q, "r": r},
            )
            pattern_records = []
            for record in _records(upload.pattern, [*_pattern_cols()]):
                pattern_records.append(
                    {
                        "valuation_quarter": q,
                        "valuation_round": r,
                        "bp_code": record["bp_code"],
                        "assumption_type": record["assumption_type"],
                        "ri_basis": record["ri_basis"],
                        "DQ": int(record["dq"]),
                        "in_value": float(record["in_value"]),
                    }
                )
            conn.execute(
                text(
                    """
                    INSERT INTO ods_pattern (
                        valuation_quarter, valuation_round, bp_code,
                        assumption_type, ri_basis, DQ, in_value
                    ) VALUES (
                        :valuation_quarter, :valuation_round, :bp_code,
                        :assumption_type, :ri_basis, :DQ, :in_value
                    )
                    """
                ),
                pattern_records,
            )
            pattern_count = len(pattern_records)

        message = (
            f"Uploaded inputs to batch {q} R{r}: {lob_count} LOB dimension row(s), "
            f"{data_count} assumption row(s), {pattern_count} pattern row(s)."
        )
        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        run_id = write_run_log(
            conn,
            quarter=q,
            round_no=r,
            run_type="UPLOAD",
            status="SUCCESS",
            started_at=started_at,
            finished_at=datetime.now(),
            duration_ms=duration_ms,
            rows_read=data_count + pattern_count + lob_count,
            rows_written=data_count + pattern_count + lob_count,
            message=message,
            warnings="\n".join(upload.warnings) if upload.warnings else None,
        )

    return {
        "batch_key": batch_key(q, r),
        "lob_rows": lob_count,
        "data_rows": data_count,
        "pattern_rows": pattern_count,
        "run_id": int(run_id),
        "warnings": list(upload.warnings),
    }


def _data_cols() -> tuple[str, ...]:
    return (
        "valuation_quarter",
        "valuation_round",
        "bp_code",
        "assumption_type",
        "uy",
        "uq",
        "in_value",
    )


def _pattern_cols() -> tuple[str, ...]:
    return (
        "valuation_quarter",
        "valuation_round",
        "bp_code",
        "assumption_type",
        "ri_basis",
        "dq",
        "in_value",
    )
