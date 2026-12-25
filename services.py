"""Service layer between Streamlit and MySQL.

Reads for analytics go through the ADS views; batch administration, assumption
editing and uploads use the ODS tables; calculation is delegated to ``main.py``.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, text

import db
import main as engine
from config import (
    ASSUMPTION_TYPE_MAP,
    ASSUMPTION_TYPES,
    make_batch_name,
    normalize_quarter,
)
from excel_io import ParsedUpload

DIM_FILTERS: tuple[tuple[str, str], ...] = (
    ("region", "Region"),
    ("lob", "LOB"),
    ("type", "TYPE"),
    ("nature", "NATURE"),
)

_EMPTY_UY_COLUMNS = ["uy", "epi", "eac", "ul", "uy_profit", "lr", "acq_r"]
_EMPTY_FY_COLUMNS = ["fy", "gep", "gec", "gil", "fy_profit"]
_EMPTY_FY_UY_COLUMNS = ["uy", "gep", "gec", "gil", "fy_profit"]
_EMPTY_ASSUMPTION_COLUMNS = [
    "bp_code", "region", "lob", "type", "nature", "uy", "uq", "epi", "lr", "acq_r",
]


# ---------------------------------------------------------------------------
# Batches
# ---------------------------------------------------------------------------
def list_batches() -> pd.DataFrame:
    """All batches from ads_batch_summary, in chronological order."""
    return db.read_sql(
        """
        SELECT batch_id, batch_name, valuation_quarter, valuation_round,
               source_batch_id, source_batch_name, created_at, modified_at,
               data_rows, pattern_rows, last_run_at, calc_status
        FROM ads_batch_summary
        ORDER BY valuation_quarter, valuation_round
        """
    )


def _get_batch(batch_id: int) -> dict[str, Any]:
    batch = db.read_sql(
        """
        SELECT batch_id, batch_name, valuation_quarter, valuation_round
        FROM ods_batch
        WHERE batch_id = :batch_id
        """,
        {"batch_id": batch_id},
    )
    if batch.empty:
        raise ValueError("Batch not found. It may have been deleted.")
    row = batch.iloc[0]
    return {
        "batch_id": int(row["batch_id"]),
        "batch_name": str(row["batch_name"]),
        "valuation_quarter": str(row["valuation_quarter"]),
        "valuation_round": int(row["valuation_round"]),
    }


def _validate_round(value: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Valuation round must be a whole number >= 1.") from exc
    if not math.isfinite(number) or not number.is_integer() or number < 1:
        raise ValueError("Valuation round must be a whole number >= 1.")
    return int(number)


def create_batch_copy(
    source_batch_id: int, valuation_quarter: str, valuation_round: int
) -> dict[str, Any]:
    """Create a new batch by copying ODS inputs/patterns from an existing batch.

    The new batch is calculated immediately so its DWD results and ADS views are
    available for comparisons.
    """
    quarter = normalize_quarter(valuation_quarter)
    round_number = _validate_round(valuation_round)
    batch_name = make_batch_name(quarter, round_number)

    source = _get_batch(int(source_batch_id))
    with db.get_engine().begin() as conn:
        exists = conn.execute(
            text(
                "SELECT batch_id FROM ods_batch WHERE valuation_quarter = :q AND valuation_round = :r"
            ),
            {"q": quarter, "r": round_number},
        ).first()
        if exists:
            raise ValueError(
                f"Batch {batch_name} already exists. Choose another valuation quarter or round."
            )

        source_params = {"sq": source["valuation_quarter"], "sr": source["valuation_round"]}
        data_count = conn.execute(
            text(
                "SELECT COUNT(*) FROM ods_data_nb WHERE valuation_quarter = :sq AND valuation_round = :sr"
            ),
            source_params,
        ).scalar_one()
        if not data_count:
            raise ValueError(f"Source batch {source['batch_name']} has no input data to copy.")

        result = conn.execute(
            text(
                """
                INSERT INTO ods_batch
                    (valuation_quarter, valuation_round, source_batch_id, created_at, modified_at)
                VALUES
                    (:q, :r, :source_batch_id, NOW(3), NOW(3))
                """
            ),
            {"q": quarter, "r": round_number, "source_batch_id": source["batch_id"]},
        )
        new_batch_id = int(result.lastrowid)

        conn.execute(
            text(
                """
                INSERT INTO ods_data_nb
                    (valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ, in_value)
                SELECT :q, :r, bp_code, assumption_type, UY, UQ, in_value
                FROM ods_data_nb
                WHERE valuation_quarter = :sq AND valuation_round = :sr
                """
            ),
            {"q": quarter, "r": round_number, **source_params},
        )
        conn.execute(
            text(
                """
                INSERT INTO ods_pattern
                    (valuation_quarter, valuation_round, bp_code, assumption_type, ri_basis, DQ, in_value)
                SELECT :q, :r, bp_code, assumption_type, ri_basis, DQ, in_value
                FROM ods_pattern
                WHERE valuation_quarter = :sq AND valuation_round = :sr
                """
            ),
            {"q": quarter, "r": round_number, **source_params},
        )

    run_result = engine.run_batch(new_batch_id)
    return {
        "batch_id": new_batch_id,
        "batch_name": batch_name,
        "source_batch_name": source["batch_name"],
        "data_rows": int(data_count),
        "run": run_result,
    }


def delete_batch(batch_id: int) -> dict[str, Any]:
    """Delete a batch's ODS rows, DWD results and batch master entry."""
    batch = _get_batch(int(batch_id))
    params = {
        "q": batch["valuation_quarter"],
        "r": batch["valuation_round"],
        "batch_id": batch["batch_id"],
    }
    with db.get_engine().begin() as conn:
        conn.execute(
            text("DELETE FROM ods_data_nb WHERE valuation_quarter = :q AND valuation_round = :r"),
            params,
        )
        conn.execute(
            text("DELETE FROM ods_pattern WHERE valuation_quarter = :q AND valuation_round = :r"),
            params,
        )
        conn.execute(
            text("DELETE FROM dwd_uy_result WHERE batch_id = :batch_id"), params
        )
        conn.execute(
            text("DELETE FROM dwd_fy_result WHERE batch_id = :batch_id"), params
        )
        conn.execute(text("DELETE FROM ods_batch WHERE batch_id = :batch_id"), params)
    return batch


# ---------------------------------------------------------------------------
# LOB dimension and sidebar filters
# ---------------------------------------------------------------------------
def get_lob_dim() -> pd.DataFrame:
    return db.read_sql(
        """
        SELECT bp_code, region, lob, `type` AS `type`, nature
        FROM ads_lob_dim
        ORDER BY bp_code
        """
    )


def get_filter_options() -> dict[str, list[str]]:
    lobs = get_lob_dim()
    options: dict[str, list[str]] = {}
    for col, _ in DIM_FILTERS:
        if lobs.empty or col not in lobs.columns:
            options[col] = []
        else:
            values = lobs[col].dropna().astype(str).str.strip()
            options[col] = sorted(v for v in values.unique().tolist() if v)
    return options


def filter_by_dims(df: pd.DataFrame, filters: dict[str, list[str]] | None) -> pd.DataFrame:
    """Apply sidebar filters (empty selection = All) to an ADS result frame."""
    if df is None or df.empty or not filters:
        return df
    out = df
    for col, _ in DIM_FILTERS:
        selected = filters.get(col) or []
        if selected:
            if col not in out.columns:
                return out.iloc[0:0]
            out = out[out[col].isin(selected)]
    return out


def describe_filters(filters: dict[str, list[str]] | None) -> str:
    if not filters:
        return "All LOBs"
    parts = []
    for col, label in DIM_FILTERS:
        selected = filters.get(col) or []
        if selected:
            parts.append(f"{label}: {', '.join(selected)}")
    return " · ".join(parts) if parts else "All LOBs"


# ---------------------------------------------------------------------------
# Assumptions (Business Plan page)
# ---------------------------------------------------------------------------
def get_batch_assumptions(batch_id: int) -> pd.DataFrame:
    """Batch inputs pivoted to one row per bp_code / UY / UQ with EPI, LR, AcqR."""
    rows = db.read_sql(
        """
        SELECT
            d.bp_code,
            l.region,
            l.lob,
            l.`type` AS `type`,
            l.nature,
            d.UY AS uy,
            d.UQ AS uq,
            d.assumption_type,
            d.in_value
        FROM ods_data_nb d
        JOIN ods_batch b
          ON b.valuation_quarter = d.valuation_quarter
         AND b.valuation_round = d.valuation_round
        LEFT JOIN ads_lob_dim l
               ON l.bp_code = d.bp_code
        WHERE b.batch_id = :batch_id
        """,
        {"batch_id": batch_id},
    )
    if rows.empty:
        return pd.DataFrame(columns=_EMPTY_ASSUMPTION_COLUMNS)

    df = rows.copy()
    df["assumption_type"] = (
        df["assumption_type"].astype(str).str.strip().str.lower().map(ASSUMPTION_TYPE_MAP)
    )
    df = df[df["assumption_type"].notna()].copy()

    index_cols = ["bp_code", "region", "lob", "type", "nature", "uy", "uq"]
    wide = df.pivot_table(
        index=index_cols,
        columns="assumption_type",
        values="in_value",
        aggfunc="first",
        dropna=False,
    ).reset_index()

    for assumption in ASSUMPTION_TYPES:
        if assumption not in wide.columns:
            wide[assumption] = np.nan

    wide = wide.rename(columns={"EPI": "epi", "LR": "lr", "AcqR": "acq_r"})
    wide = wide[_EMPTY_ASSUMPTION_COLUMNS].copy()
    wide.columns.name = None
    wide.index.name = None
    wide["uy"] = wide["uy"].astype(int)
    wide["uq"] = wide["uq"].astype(int)
    for col in ("epi", "lr", "acq_r"):
        wide[col] = pd.to_numeric(wide[col], errors="coerce")
    return wide.sort_values(["bp_code", "uy", "uq"]).reset_index(drop=True)


def update_batch_assumptions(batch_id: int, updated: pd.DataFrame) -> dict[str, Any]:
    """Replace Batch B's assumptions for the bp_codes present in ``updated``.

    ``updated`` must contain every UY/UQ row for each bp_code it includes
    (the Business Plan editor always shows whole bp_codes).  Existing
    ods_data_nb rows for those bp_codes in this batch are replaced, the batch's
    modified timestamp is bumped and the batch is recalculated.
    """
    batch = _get_batch(int(batch_id))
    required = ["bp_code", "uy", "uq", "epi", "lr", "acq_r"]
    missing = [c for c in required if c not in updated.columns]
    if missing:
        raise ValueError(f"Edited assumptions are missing column(s): {', '.join(missing)}.")

    df = updated[required].copy()
    if df.empty:
        raise ValueError("No assumption rows to save.")

    df["bp_code"] = df["bp_code"].astype(str).str.strip().str.upper()
    if (df["bp_code"] == "").any():
        raise ValueError("bp_code cannot be blank.")

    labels = {"uy": "UY", "uq": "UQ", "epi": "EPI", "lr": "LR", "acq_r": "AcqR"}
    for col, label in labels.items():
        df[col] = pd.to_numeric(df[col], errors="coerce")
        bad = df[col].isna() | ~np.isfinite(df[col].astype(float))
        if bad.any():
            raise ValueError(f"{label} must be numeric for every edited row.")
    if ((df["uy"] % 1) != 0).any() or (df["uy"] <= 0).any():
        raise ValueError("UY must be a positive whole number.")
    if ((df["uq"] % 1) != 0).any() or ((df["uq"] < 1) | (df["uq"] > 4)).any():
        raise ValueError("UQ must be 1, 2, 3 or 4.")
    for col, label in (("epi", "EPI"), ("lr", "LR"), ("acq_r", "AcqR")):
        if (df[col] < 0).any():
            raise ValueError(f"{label} must be non-negative.")

    df["uy"] = df["uy"].astype(int)
    df["uq"] = df["uq"].astype(int)
    duplicated = df.duplicated(["bp_code", "uy", "uq"], keep=False)
    if duplicated.any():
        raise ValueError("Duplicate rows for the same bp_code, UY and UQ in the edited table.")

    bp_codes = sorted(df["bp_code"].unique().tolist())
    q, r = batch["valuation_quarter"], batch["valuation_round"]
    params = {"q": q, "r": r}

    records: list[dict[str, Any]] = []
    for row in df.itertuples(index=False):
        for assumption_type, value in (
            ("EPI", row.epi),
            ("LR", row.lr),
            ("AcqR", row.acq_r),
        ):
            records.append(
                {
                    "q": q,
                    "r": r,
                    "bp_code": row.bp_code,
                    "assumption_type": assumption_type,
                    "uy": int(row.uy),
                    "uq": int(row.uq),
                    "in_value": float(value),
                }
            )

    with db.get_engine().begin() as conn:
        conn.execute(
            text(
                """
                DELETE FROM ods_data_nb
                WHERE valuation_quarter = :q
                  AND valuation_round = :r
                  AND bp_code IN :bp_codes
                """
            ).bindparams(bindparam("bp_codes", expanding=True)),
            {**params, "bp_codes": bp_codes},
        )
        conn.execute(
            text(
                """
                INSERT INTO ods_data_nb
                    (valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ, in_value)
                VALUES
                    (:q, :r, :bp_code, :assumption_type, :uy, :uq, :in_value)
                """
            ),
            records,
        )
        conn.execute(
            text("UPDATE ods_batch SET modified_at = NOW(3) WHERE batch_id = :batch_id"),
            {"batch_id": batch["batch_id"]},
        )

    run_result = engine.run_batch(batch["batch_id"])
    return {
        "batch_id": batch["batch_id"],
        "batch_name": batch["batch_name"],
        "saved_rows": int(len(df)),
        "saved_bp_codes": bp_codes,
        "run": run_result,
    }


# ---------------------------------------------------------------------------
# Uploads (Data Management page)
# ---------------------------------------------------------------------------
def upload_inputs(parsed: ParsedUpload) -> dict[str, Any]:
    """Write a validated workbook into the ODS tables (transactional).

    * LOB rows present in the file are inserted or updated by bp_code.
    * The target batch is created if needed and its modified_at is bumped.
    * All ods_data_nb rows for the batch are replaced by the upload.
    * All Earned Pattern rows for the batch are replaced by the upload.
    """
    q, r = parsed.quarter, parsed.valuation_round
    params = {"q": q, "r": r}

    with db.get_engine().begin() as conn:
        # --- LOB master upsert (by bp_code) ---
        lob_rows_upserted = 0
        if not parsed.lob_df.empty:
            existing_rows = conn.execute(text("SELECT id, bp_code FROM ods_lob")).all()
            existing_ids = {
                str(row.bp_code).strip().upper(): int(row.id) for row in existing_rows
            }
            updates: list[dict[str, Any]] = []
            inserts: list[dict[str, Any]] = []
            for rec in parsed.lob_df.to_dict("records"):
                payload = {
                    "bp_code": rec["bp_code"],
                    "region": rec["region"],
                    "lob": rec["lob"],
                    "type": rec["type"],
                    "nature": rec["nature"],
                }
                if rec["bp_code"] in existing_ids:
                    updates.append({**payload, "id": existing_ids[rec["bp_code"]]})
                else:
                    inserts.append(payload)
            if updates:
                conn.execute(
                    text(
                        """
                        UPDATE ods_lob
                        SET region = :region,
                            lob = :lob,
                            `type` = :type,
                            nature = :nature
                        WHERE id = :id
                        """
                    ),
                    updates,
                )
            if inserts:
                conn.execute(
                    text(
                        """
                        INSERT INTO ods_lob (bp_code, region, lob, `type`, nature)
                        VALUES (:bp_code, :region, :lob, :type, :nature)
                        """
                    ),
                    inserts,
                )
            lob_rows_upserted = len(updates) + len(inserts)

        # --- Batch master: create or touch ---
        batch_row = conn.execute(
            text(
                "SELECT batch_id FROM ods_batch WHERE valuation_quarter = :q AND valuation_round = :r"
            ),
            params,
        ).first()
        if batch_row:
            batch_id = int(batch_row.batch_id)
            created = False
            conn.execute(
                text("UPDATE ods_batch SET modified_at = NOW(3) WHERE batch_id = :batch_id"),
                {"batch_id": batch_id},
            )
        else:
            res = conn.execute(
                text(
                    """
                    INSERT INTO ods_batch
                        (valuation_quarter, valuation_round, created_at, modified_at)
                    VALUES
                        (:q, :r, NOW(3), NOW(3))
                    """
                ),
                params,
            )
            batch_id = int(res.lastrowid)
            created = True

        # --- Replace ods_data_nb rows for the batch ---
        conn.execute(
            text("DELETE FROM ods_data_nb WHERE valuation_quarter = :q AND valuation_round = :r"),
            params,
        )
        data_records = [
            {
                "q": q,
                "r": r,
                "bp_code": rec["bp_code"],
                "assumption_type": rec["assumption_type"],
                "uy": int(rec["uy"]),
                "uq": int(rec["uq"]),
                "in_value": float(rec["in_value"]),
            }
            for rec in parsed.data_nb_df.to_dict("records")
        ]
        conn.execute(
            text(
                """
                INSERT INTO ods_data_nb
                    (valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ, in_value)
                VALUES
                    (:q, :r, :bp_code, :assumption_type, :uy, :uq, :in_value)
                """
            ),
            data_records,
        )

        # --- Replace Earned Pattern rows for the batch (ignore other types) ---
        conn.execute(
            text(
                """
                DELETE FROM ods_pattern
                WHERE valuation_quarter = :q
                  AND valuation_round = :r
                  AND LOWER(TRIM(assumption_type)) = 'earned pattern'
                """
            ),
            params,
        )
        pattern_records = [
            {
                "q": q,
                "r": r,
                "bp_code": rec["bp_code"],
                "assumption_type": rec["assumption_type"],
                "ri_basis": rec["ri_basis"],
                "dq": int(rec["dq"]),
                "in_value": float(rec["in_value"]),
            }
            for rec in parsed.pattern_df.to_dict("records")
        ]
        conn.execute(
            text(
                """
                INSERT INTO ods_pattern
                    (valuation_quarter, valuation_round, bp_code, assumption_type, ri_basis, DQ, in_value)
                VALUES
                    (:q, :r, :bp_code, :assumption_type, :ri_basis, :dq, :in_value)
                """
            ),
            pattern_records,
        )

    return {
        "batch_id": batch_id,
        "batch_name": make_batch_name(q, r),
        "created": created,
        "data_rows": len(data_records),
        "pattern_rows": len(pattern_records),
        "lob_rows_upserted": lob_rows_upserted,
    }


# ---------------------------------------------------------------------------
# Calculation and run log
# ---------------------------------------------------------------------------
def run_calculation(batch_id: int | None = None) -> list[engine.RunResult]:
    """Run the engine for one batch, or for all batches when batch_id is None."""
    if batch_id is None:
        return engine.run_all_batches()
    return [engine.run_batch(int(batch_id))]


def get_run_log(limit: int = 50) -> pd.DataFrame:
    safe_limit = max(1, min(int(limit), 500))
    return db.read_sql(
        f"""
        SELECT
            run_id,
            batch_id,
            batch_name,
            run_type,
            status,
            started_at,
            finished_at,
            CASE
                WHEN finished_at IS NULL THEN NULL
                ELSE TIMESTAMPDIFF(MICROSECOND, started_at, finished_at) / 1000000.0
            END AS duration_s,
            lobs_processed,
            rows_written,
            message
        FROM dwd_run_log
        ORDER BY run_id DESC
        LIMIT {safe_limit}
        """
    )


# ---------------------------------------------------------------------------
# ADS result reads and aggregations
# ---------------------------------------------------------------------------
def get_ads_uy(batch_ids: list[int]) -> pd.DataFrame:
    ids = sorted({int(b) for b in batch_ids})
    if not ids:
        return pd.DataFrame()
    return db.read_sql(
        text(
            """
            SELECT
                batch_id, batch_name, bp_code, region, lob, `type` AS `type`, nature,
                uy, epi, eac, ul, uy_profit, lr, acq_r
            FROM ads_uy_result
            WHERE batch_id IN :batch_ids
            ORDER BY uy, bp_code
            """
        ).bindparams(bindparam("batch_ids", expanding=True)),
        {"batch_ids": ids},
    )


def get_ads_fy_summary(batch_ids: list[int]) -> pd.DataFrame:
    ids = sorted({int(b) for b in batch_ids})
    if not ids:
        return pd.DataFrame()
    return db.read_sql(
        text(
            """
            SELECT
                batch_id, batch_name, bp_code, region, lob, `type` AS `type`, nature,
                fy, gep, gec, gil, fy_profit
            FROM ads_fy_summary
            WHERE batch_id IN :batch_ids
            ORDER BY fy, bp_code
            """
        ).bindparams(bindparam("batch_ids", expanding=True)),
        {"batch_ids": ids},
    )


def get_ads_fy_by_uy(batch_ids: list[int]) -> pd.DataFrame:
    ids = sorted({int(b) for b in batch_ids})
    if not ids:
        return pd.DataFrame()
    return db.read_sql(
        text(
            """
            SELECT
                batch_id, batch_name, bp_code, region, lob, `type` AS `type`, nature,
                uy, fy, gep, gec, gil, fy_profit
            FROM ads_fy_result
            WHERE batch_id IN :batch_ids
            ORDER BY fy, uy, bp_code
            """
        ).bindparams(bindparam("batch_ids", expanding=True)),
        {"batch_ids": ids},
    )


def aggregate_uy_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Roll ads_uy_result rows up to UY; LR and AcqR are EPI-weighted."""
    if df is None or df.empty:
        return pd.DataFrame(columns=_EMPTY_UY_COLUMNS)
    grouped = df.groupby("uy", as_index=False)[["epi", "eac", "ul", "uy_profit"]].sum()
    safe_epi = grouped["epi"].where(grouped["epi"] != 0)
    grouped["lr"] = grouped["ul"] / safe_epi
    grouped["acq_r"] = grouped["eac"] / safe_epi
    grouped["uy"] = grouped["uy"].astype(int)
    return grouped.sort_values("uy").reset_index(drop=True)[_EMPTY_UY_COLUMNS]


def aggregate_fy_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Roll ads_fy_summary rows up to FY."""
    if df is None or df.empty:
        return pd.DataFrame(columns=_EMPTY_FY_COLUMNS)
    grouped = df.groupby("fy", as_index=False)[["gep", "gec", "gil", "fy_profit"]].sum()
    grouped["fy"] = grouped["fy"].astype(int)
    return grouped.sort_values("fy").reset_index(drop=True)[_EMPTY_FY_COLUMNS]


def aggregate_fy_by_uy(df: pd.DataFrame) -> pd.DataFrame:
    """Roll ads_fy_result rows (already restricted to one FY) up to UY."""
    if df is None or df.empty:
        return pd.DataFrame(columns=_EMPTY_FY_UY_COLUMNS)
    grouped = df.groupby("uy", as_index=False)[["gep", "gec", "gil", "fy_profit"]].sum()
    grouped["uy"] = grouped["uy"].astype(int)
    return grouped.sort_values("uy").reset_index(drop=True)[_EMPTY_FY_UY_COLUMNS]
