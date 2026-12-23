"""Database access layer.

Owns the MySQL connection, schema initialisation and every read/write against
ODS / DWD tables and ADS views. No Streamlit imports live here so the module
can also be used from ``main.py`` on the command line.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Iterable

import pandas as pd
from sqlalchemy import URL, create_engine, text
from sqlalchemy.engine import Engine

import config

SCHEMA_PATH = config.ROOT_DIR / "sql" / "schema.sql"


class DatabaseError(RuntimeError):
    """A database error with connection secrets removed from the message."""


def sanitize_error(exc: BaseException) -> str:
    """Strip the configured password from an error message."""
    message = str(exc)
    try:
        password = config.get_db_config().password
    except config.ConfigError:
        password = ""
    if password:
        message = message.replace(password, "***")
    return message


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Create (once) the SQLAlchemy engine for the configured MySQL database."""
    cfg = config.get_db_config()
    url = URL.create(
        "mysql+pymysql",
        username=cfg.user,
        password=cfg.password,
        host=cfg.host,
        port=cfg.port,
        database=cfg.database,
        query={"charset": "utf8mb4"},
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=5,
        connect_args={
            "connect_timeout": 15,
            "read_timeout": 60,
            "write_timeout": 60,
        },
    )


def reset_engine() -> None:
    """Dispose of the cached engine (used after configuration changes/tests)."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()


# ---------------------------------------------------------------------------
# Schema initialisation
# ---------------------------------------------------------------------------
def _split_sql(script: str) -> list[str]:
    """Split a simple SQL script into statements, ignoring ``--`` comment lines."""
    lines = [line for line in script.splitlines() if not line.lstrip().startswith("--")]
    statements: list[str] = []
    for chunk in "\n".join(lines).split(";"):
        statement = chunk.strip()
        if statement:
            statements.append(statement)
    return statements


def ensure_database() -> None:
    """Create missing tables/views from sql/schema.sql (idempotent)."""
    script = SCHEMA_PATH.read_text(encoding="utf-8")
    try:
        engine = get_engine()
        with engine.connect() as conn:
            for statement in _split_sql(script):
                conn.exec_driver_sql(statement)
            conn.commit()
    except Exception as exc:  # pragma: no cover - requires a broken database
        raise DatabaseError(f"Database initialisation failed: {sanitize_error(exc)}") from exc


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def _read_df(sql: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
    try:
        with get_engine().connect() as conn:
            return pd.read_sql(text(sql), conn, params=params or {})
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def _execute(sql: str, params: dict[str, Any] | None = None) -> int:
    """Execute a single write statement and return the affected row count."""
    try:
        with get_engine().begin() as conn:
            result = conn.execute(text(sql), params or {})
            return int(result.rowcount or 0)
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def _execute_many(sql: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    try:
        with get_engine().begin() as conn:
            conn.execute(text(sql), rows)
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def _native(value: Any) -> Any:
    """Convert numpy/pandas scalars to plain Python values; NaN becomes None."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, AttributeError):
            return value
    return value


def _records(df: pd.DataFrame, columns: Iterable[str]) -> list[dict[str, Any]]:
    cols = list(columns)
    out: list[dict[str, Any]] = []
    for row in df[cols].itertuples(index=False, name=None):
        out.append({col: _native(val) for col, val in zip(cols, row)})
    return out


# ---------------------------------------------------------------------------
# Metadata / ODS
# ---------------------------------------------------------------------------
def get_meta(key: str) -> str | None:
    df = _read_df("SELECT meta_value FROM dwd_meta WHERE meta_key = :k", {"k": key})
    if df.empty:
        return None
    return df.iloc[0, 0]


def set_meta(key: str, value: str) -> None:
    _execute(
        """
        INSERT INTO dwd_meta (meta_key, meta_value) VALUES (:k, :v)
        ON DUPLICATE KEY UPDATE meta_value = :v
        """,
        {"k": key, "v": value},
    )


def ods_counts() -> dict[str, int]:
    """Row counts of the three raw ODS input tables."""
    df = _read_df(
        """
        SELECT
          (SELECT COUNT(*) FROM ods_lob) AS n_lob,
          (SELECT COUNT(*) FROM ods_data_nb) AS n_nb,
          (SELECT COUNT(*) FROM ods_pattern) AS n_pattern
        """
    )
    row = df.iloc[0]
    return {"lob": int(row["n_lob"]), "nb": int(row["n_nb"]), "pattern": int(row["n_pattern"])}


def fetch_ods_tables() -> dict[str, pd.DataFrame]:
    """Return the raw ODS inputs in template shape (no surrogate ids)."""
    return {
        "lob": _read_df(
            """
            SELECT bp_code, region, lob, type, nature
            FROM ods_lob ORDER BY id
            """
        ),
        "nb": _read_df(
            """
            SELECT valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ, in_value
            FROM ods_data_nb ORDER BY id
            """
        ),
        "pattern": _read_df(
            """
            SELECT valuation_quarter, valuation_round, bp_code, assumption_type, ri_basis, DQ, in_value
            FROM ods_pattern ORDER BY id
            """
        ),
    }


def replace_ods(lobs: pd.DataFrame, nb: pd.DataFrame, patterns: pd.DataFrame) -> dict[str, int]:
    """Replace the three ODS tables transactionally with validated uploads."""
    lob_cols = ["bp_code", "region", "lob", "type", "nature"]
    nb_cols = ["valuation_quarter", "valuation_round", "bp_code", "assumption_type", "UY", "UQ", "in_value"]
    pattern_cols = ["valuation_quarter", "valuation_round", "bp_code", "assumption_type", "ri_basis", "DQ", "in_value"]

    lob_rows = []
    for idx, rec in enumerate(_records(lobs, lob_cols), start=1):
        lob_rows.append({"id": idx, **rec})
    nb_rows = []
    for idx, rec in enumerate(_records(nb, nb_cols), start=1):
        nb_rows.append({"id": idx, **rec})
    pattern_rows = []
    for idx, rec in enumerate(_records(patterns, pattern_cols), start=1):
        pattern_rows.append({"id": idx, **rec})

    try:
        with get_engine().begin() as conn:
            for table in ("ods_pattern", "ods_data_nb", "ods_lob"):
                conn.execute(text(f"DELETE FROM {table}"))
            if lob_rows:
                conn.execute(
                    text(
                        """
                        INSERT INTO ods_lob (id, bp_code, region, lob, type, nature)
                        VALUES (:id, :bp_code, :region, :lob, :type, :nature)
                        """
                    ),
                    lob_rows,
                )
            if nb_rows:
                conn.execute(
                    text(
                        """
                        INSERT INTO ods_data_nb
                          (id, valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ, in_value)
                        VALUES
                          (:id, :valuation_quarter, :valuation_round, :bp_code, :assumption_type, :UY, :UQ, :in_value)
                        """
                    ),
                    nb_rows,
                )
            if pattern_rows:
                conn.execute(
                    text(
                        """
                        INSERT INTO ods_pattern
                          (id, valuation_quarter, valuation_round, bp_code, assumption_type, ri_basis, DQ, in_value)
                        VALUES
                          (:id, :valuation_quarter, :valuation_round, :bp_code, :assumption_type, :ri_basis, :DQ, :in_value)
                        """
                    ),
                    pattern_rows,
                )
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc
    return {"lob": len(lob_rows), "nb": len(nb_rows), "pattern": len(pattern_rows)}


# ---------------------------------------------------------------------------
# Batch registry and snapshots
# ---------------------------------------------------------------------------
def list_batches_raw() -> pd.DataFrame:
    return _read_df(
        """
        SELECT batch_id, batch_name, description, source_label, status, created_at, updated_at
        FROM dwd_batch ORDER BY batch_id
        """
    )


def get_batch(batch_id: int) -> dict[str, Any] | None:
    df = _read_df(
        """
        SELECT batch_id, batch_name, description, source_label, status, created_at, updated_at
        FROM dwd_batch WHERE batch_id = :bid
        """,
        {"bid": batch_id},
    )
    if df.empty:
        return None
    return {k: _native(v) for k, v in df.iloc[0].to_dict().items()}


def create_batch_record(name: str, description: str | None, source_label: str | None) -> int:
    try:
        with get_engine().begin() as conn:
            result = conn.execute(
                text(
                    """
                    INSERT INTO dwd_batch (batch_name, description, source_label, status)
                    VALUES (:name, :description, :source_label, :status)
                    """
                ),
                {
                    "name": name,
                    "description": description,
                    "source_label": source_label,
                    "status": config.BATCH_PENDING,
                },
            )
            return int(result.lastrowid)
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def copy_snapshot_from_ods(batch_id: int) -> dict[str, int]:
    """Copy the current ODS inputs into a batch's private snapshot tables."""
    try:
        with get_engine().begin() as conn:
            lob_res = conn.execute(
                text(
                    """
                    INSERT INTO dwd_batch_lob (batch_id, bp_code, region, lob, type, nature)
                    SELECT :bid, bp_code, region, lob, type, nature
                    FROM ods_lob
                    WHERE bp_code IS NOT NULL
                    ORDER BY id
                    """
                ),
                {"bid": batch_id},
            )
            nb_res = conn.execute(
                text(
                    """
                    INSERT INTO dwd_batch_nb (batch_id, bp_code, UY, UQ, assumption_type, in_value)
                    SELECT :bid, bp_code, UY, UQ, assumption_type, in_value
                    FROM ods_data_nb
                    WHERE bp_code IS NOT NULL AND UY IS NOT NULL AND UQ IS NOT NULL
                      AND assumption_type IS NOT NULL AND in_value IS NOT NULL
                    ORDER BY id
                    """
                ),
                {"bid": batch_id},
            )
            pattern_res = conn.execute(
                text(
                    """
                    INSERT INTO dwd_batch_pattern (batch_id, bp_code, assumption_type, ri_basis, DQ, in_value)
                    SELECT :bid, bp_code, assumption_type, ri_basis, DQ, in_value
                    FROM ods_pattern
                    WHERE bp_code IS NOT NULL AND assumption_type IS NOT NULL
                      AND ri_basis IS NOT NULL AND DQ IS NOT NULL AND in_value IS NOT NULL
                    ORDER BY id
                    """
                ),
                {"bid": batch_id},
            )
            return {
                "lob": int(lob_res.rowcount or 0),
                "nb": int(nb_res.rowcount or 0),
                "pattern": int(pattern_res.rowcount or 0),
            }
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def copy_snapshot_from_batch(new_batch_id: int, source_batch_id: int) -> dict[str, int]:
    """Copy an existing batch snapshot into a new batch (inputs are immutable per batch)."""
    try:
        with get_engine().begin() as conn:
            lob_res = conn.execute(
                text(
                    """
                    INSERT INTO dwd_batch_lob (batch_id, bp_code, region, lob, type, nature)
                    SELECT :new_bid, bp_code, region, lob, type, nature
                    FROM dwd_batch_lob WHERE batch_id = :src_bid
                    """
                ),
                {"new_bid": new_batch_id, "src_bid": source_batch_id},
            )
            nb_res = conn.execute(
                text(
                    """
                    INSERT INTO dwd_batch_nb (batch_id, bp_code, UY, UQ, assumption_type, in_value)
                    SELECT :new_bid, bp_code, UY, UQ, assumption_type, in_value
                    FROM dwd_batch_nb WHERE batch_id = :src_bid
                    """
                ),
                {"new_bid": new_batch_id, "src_bid": source_batch_id},
            )
            pattern_res = conn.execute(
                text(
                    """
                    INSERT INTO dwd_batch_pattern (batch_id, bp_code, assumption_type, ri_basis, DQ, in_value)
                    SELECT :new_bid, bp_code, assumption_type, ri_basis, DQ, in_value
                    FROM dwd_batch_pattern WHERE batch_id = :src_bid
                    """
                ),
                {"new_bid": new_batch_id, "src_bid": source_batch_id},
            )
            return {
                "lob": int(lob_res.rowcount or 0),
                "nb": int(nb_res.rowcount or 0),
                "pattern": int(pattern_res.rowcount or 0),
            }
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def delete_batch_record(batch_id: int) -> bool:
    """Delete a batch; snapshot and result rows cascade, run log is retained."""
    affected = _execute("DELETE FROM dwd_batch WHERE batch_id = :bid", {"bid": batch_id})
    return affected > 0


def load_snapshot(batch_id: int) -> dict[str, pd.DataFrame]:
    """Load the batch's private copy of the three input tables."""
    lobs = _read_df(
        """
        SELECT bp_code, region, lob, type, nature
        FROM dwd_batch_lob WHERE batch_id = :bid ORDER BY bp_code
        """,
        {"bid": batch_id},
    )
    nb = _read_df(
        """
        SELECT bp_code, UY, UQ, assumption_type, in_value
        FROM dwd_batch_nb WHERE batch_id = :bid ORDER BY bp_code, UY, UQ, assumption_type
        """,
        {"bid": batch_id},
    )
    patterns = _read_df(
        """
        SELECT bp_code, assumption_type, ri_basis, DQ, in_value
        FROM dwd_batch_pattern WHERE batch_id = :bid ORDER BY bp_code, assumption_type, ri_basis, DQ
        """,
        {"bid": batch_id},
    )
    return {"lobs": lobs, "nb": nb, "patterns": patterns}


def update_batch_assumptions(rows: list[dict[str, Any]]) -> None:
    """Upsert a batch's new-business assumptions (EPI / LR / AcqR)."""
    if not rows:
        return
    _execute_many(
        """
        INSERT INTO dwd_batch_nb (batch_id, bp_code, UY, UQ, assumption_type, in_value)
        VALUES (:batch_id, :bp_code, :UY, :UQ, :assumption_type, :in_value)
        ON DUPLICATE KEY UPDATE in_value = VALUES(in_value)
        """,
        rows,
    )


def set_batch_status(batch_id: int, status: str) -> None:
    _execute("UPDATE dwd_batch SET status = :status WHERE batch_id = :bid", {"status": status, "bid": batch_id})


# ---------------------------------------------------------------------------
# Results and run log
# ---------------------------------------------------------------------------
def clear_batch_results(batch_id: int) -> None:
    try:
        with get_engine().begin() as conn:
            conn.execute(text("DELETE FROM dwd_fy_result WHERE batch_id = :bid"), {"bid": batch_id})
            conn.execute(text("DELETE FROM dwd_uy_result WHERE batch_id = :bid"), {"bid": batch_id})
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def insert_batch_results(batch_id: int, uy_rows: list[dict[str, Any]], fy_rows: list[dict[str, Any]]) -> None:
    """Insert calculated UY and FY rows for a batch in one transaction."""
    uy_cols = [
        "batch_id", "bp_code", "region", "lob", "type", "nature", "UY", "UQ",
        "epi", "lr", "acq_r", "ul", "uac", "uy_profit",
    ]
    fy_cols = [
        "batch_id", "bp_code", "region", "lob", "type", "nature", "UY", "UQ",
        "dq", "fy_year", "fy_q", "fy_quarter", "epi", "lr", "acq_r",
        "earn_factor", "gep", "gec", "gil", "fy_profit",
    ]
    uy_payload = [{**{c: row.get(c) for c in uy_cols if c != "batch_id"}, "batch_id": batch_id} for row in uy_rows]
    fy_payload = [{**{c: row.get(c) for c in fy_cols if c != "batch_id"}, "batch_id": batch_id} for row in fy_rows]
    uy_sql = (
        f"INSERT INTO dwd_uy_result ({', '.join(uy_cols)}) VALUES ({', '.join(':' + c for c in uy_cols)})"
    )
    fy_sql = (
        f"INSERT INTO dwd_fy_result ({', '.join(fy_cols)}) VALUES ({', '.join(':' + c for c in fy_cols)})"
    )
    try:
        with get_engine().begin() as conn:
            if uy_payload:
                conn.execute(text(uy_sql), uy_payload)
            if fy_payload:
                conn.execute(text(fy_sql), fy_payload)
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


def insert_run_log(
    *,
    run_type: str,
    status: str,
    started_at,
    finished_at=None,
    duration_ms: int | None = None,
    batch_id: int | None = None,
    batch_name: str | None = None,
    trigger_source: str | None = None,
    lobs_processed: int = 0,
    lobs_skipped: int = 0,
    n_rows_uy: int = 0,
    n_rows_fy: int = 0,
    message: str | None = None,
) -> int:
    try:
        with get_engine().begin() as conn:
            result = conn.execute(
                text(
                    """
                    INSERT INTO dwd_run_log
                      (run_type, batch_id, batch_name, trigger_source, status, started_at, finished_at,
                       duration_ms, lobs_processed, lobs_skipped, n_rows_uy, n_rows_fy, message)
                    VALUES
                      (:run_type, :batch_id, :batch_name, :trigger_source, :status, :started_at, :finished_at,
                       :duration_ms, :lobs_processed, :lobs_skipped, :n_rows_uy, :n_rows_fy, :message)
                    """
                ),
                {
                    "run_type": run_type,
                    "batch_id": batch_id,
                    "batch_name": batch_name,
                    "trigger_source": trigger_source,
                    "status": status,
                    "started_at": started_at,
                    "finished_at": finished_at,
                    "duration_ms": duration_ms,
                    "lobs_processed": int(lobs_processed),
                    "lobs_skipped": int(lobs_skipped),
                    "n_rows_uy": int(n_rows_uy),
                    "n_rows_fy": int(n_rows_fy),
                    "message": message,
                },
            )
            return int(result.lastrowid)
    except Exception as exc:
        raise DatabaseError(sanitize_error(exc)) from exc


# ---------------------------------------------------------------------------
# ADS view reads (the front end only reads from ads_* views)
# ---------------------------------------------------------------------------
def fetch_batch_summary() -> pd.DataFrame:
    return _read_df(
        """
        SELECT batch_id, batch_name, description, source_label, status, created_at, updated_at,
               n_assumptions, n_rows_uy, n_rows_fy,
               total_epi, total_ul, total_uac, total_uy_profit,
               total_gep, total_gil, total_gec, total_fy_profit,
               last_run_id, last_run_at, last_run_status
        FROM ads_batch_summary
        ORDER BY batch_id
        """
    )


def fetch_filter_lob_dimension() -> pd.DataFrame:
    return _read_df(
        """
        SELECT region, lob, type, nature
        FROM ads_lob_dimension
        ORDER BY region, lob, type, nature
        """
    )


def fetch_assumption_detail(batch_id: int) -> pd.DataFrame:
    return _read_df(
        """
        SELECT batch_id, batch_name, bp_code, region, lob, type, nature,
               UY, UQ, assumption_type, in_value
        FROM ads_assumption_detail
        WHERE batch_id = :bid
        ORDER BY UY, UQ, bp_code, assumption_type
        """,
        {"bid": batch_id},
    )


def fetch_uy_result(batch_id: int) -> pd.DataFrame:
    return _read_df(
        """
        SELECT batch_id, batch_name, bp_code, region, lob, type, nature,
               UY, UQ, epi, lr, acq_r, ul, uac, eac, uy_profit
        FROM ads_uy_result
        WHERE batch_id = :bid
        ORDER BY UY, UQ, bp_code
        """,
        {"bid": batch_id},
    )


def fetch_fy_result(batch_id: int) -> pd.DataFrame:
    return _read_df(
        """
        SELECT batch_id, batch_name, bp_code, region, lob, type, nature,
               fy_year, gep, gil, gec, fy_profit
        FROM ads_fy_result
        WHERE batch_id = :bid
        ORDER BY fy_year, bp_code
        """,
        {"bid": batch_id},
    )


def fetch_fy_quarterly(batch_id: int) -> pd.DataFrame:
    return _read_df(
        """
        SELECT batch_id, batch_name, bp_code, region, lob, type, nature,
               fy_year, fy_q, fy_quarter, gep, gil, gec, fy_profit
        FROM ads_fy_quarterly
        WHERE batch_id = :bid
        ORDER BY fy_year, fy_q, bp_code
        """,
        {"bid": batch_id},
    )


def fetch_fy_by_source(batch_id: int) -> pd.DataFrame:
    return _read_df(
        """
        SELECT batch_id, batch_name, bp_code, region, lob, type, nature,
               UY, fy_year, gep, gil, gec, fy_profit
        FROM ads_fy_by_source
        WHERE batch_id = :bid
        ORDER BY fy_year, UY, bp_code
        """,
        {"bid": batch_id},
    )


def fetch_run_log(limit: int = 100) -> pd.DataFrame:
    limit = max(1, min(int(limit), 1000))
    return _read_df(
        """
        SELECT run_id, run_type, batch_id, batch_name, trigger_source, status,
               started_at, finished_at, duration_ms,
               lobs_processed, lobs_skipped, n_rows_uy, n_rows_fy, message
        FROM ads_run_log
        ORDER BY run_id DESC
        LIMIT :limit
        """,
        {"limit": limit},
    )
