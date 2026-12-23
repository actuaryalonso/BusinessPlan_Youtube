"""Database helpers, schema bootstrapping and run-log writer."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine, URL

import config

_engine: Engine | None = None
_engine_lock = threading.Lock()


def get_engine() -> Engine:
    """Return a process-wide SQLAlchemy engine (lazy, pooled, pre-ping)."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                missing = [
                    key
                    for key in ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME")
                    if not config.DB_CONFIG.get(key)
                ]
                if missing:
                    raise RuntimeError(
                        "Missing database configuration in .env: " + ", ".join(missing)
                    )
                url = URL.create(
                    "mysql+pymysql",
                    username=config.DB_CONFIG["DB_USER"],
                    password=config.DB_CONFIG["DB_PASSWORD"],
                    host=config.DB_CONFIG["DB_HOST"],
                    port=int(config.DB_CONFIG["DB_PORT"] or 3306),
                    database=config.DB_CONFIG["DB_NAME"],
                    query={"charset": config.DB_CHARSET},
                )
                _engine = create_engine(
                    url,
                    pool_pre_ping=True,
                    pool_recycle=1800,
                    connect_args={"connect_timeout": config.DB_CONNECT_TIMEOUT},
                    future=True,
                )
    return _engine


def dispose_engine() -> None:
    """Dispose the pooled engine (useful for scripts/tests)."""
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.dispose()
            _engine = None


@contextmanager
def transaction() -> Iterator[Connection]:
    """Transactional connection: commit on success, rollback on error."""
    with get_engine().begin() as conn:
        yield conn


def read_sql(sql: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
    """Read a query into a DataFrame."""
    with get_engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params or {})


def fetch_all(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(text(sql), params or {}).mappings().all()
        return [dict(row) for row in rows]


def fetch_one(sql: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: dict[str, Any] | None = None) -> int:
    """Execute a single statement outside an explicit transaction."""
    with get_engine().begin() as conn:
        result = conn.execute(text(sql), params or {})
        return result.rowcount


def write_run_log(
    conn: Connection,
    *,
    quarter: str | None,
    round_no: int | None,
    run_type: str,
    status: str,
    started_at: datetime,
    finished_at: datetime | None = None,
    duration_ms: int | None = None,
    rows_read: int | None = None,
    rows_written: int | None = None,
    lobs_calculated: int | None = None,
    message: str | None = None,
    warnings: str | None = None,
) -> int:
    """Insert one row into dwd_run_log inside the caller's transaction."""
    result = conn.execute(
        text(
            """
            INSERT INTO dwd_run_log (
                valuation_quarter, valuation_round, run_type, status,
                started_at, finished_at, duration_ms, rows_read, rows_written,
                lobs_calculated, message, warnings
            ) VALUES (
                :quarter, :round_no, :run_type, :status,
                :started_at, :finished_at, :duration_ms, :rows_read, :rows_written,
                :lobs_calculated, :message, :warnings
            )
            """
        ),
        {
            "quarter": quarter,
            "round_no": round_no,
            "run_type": run_type,
            "status": status,
            "started_at": started_at,
            "finished_at": finished_at,
            "duration_ms": duration_ms,
            "rows_read": rows_read,
            "rows_written": rows_written,
            "lobs_calculated": lobs_calculated,
            "message": message,
            "warnings": warnings,
        },
    )
    return int(result.lastrowid)


# ---------------------------------------------------------------------------
# Schema bootstrapping
# ---------------------------------------------------------------------------
def _split_sql(sql_text: str) -> list[str]:
    """Split the schema script into statements, ignoring full-line comments."""
    lines = [
        line for line in sql_text.splitlines() if not line.strip().startswith("--")
    ]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def _ensure_auto_increment(conn: Connection, table: str, column: str = "id") -> None:
    row = conn.execute(
        text(
            """
            SELECT EXTRA
            FROM information_schema.columns
            WHERE table_schema = DATABASE()
              AND table_name = :table_name
              AND column_name = :column_name
            """
        ),
        {"table_name": table, "column_name": column},
    ).fetchone()
    if row is None:
        return
    extra = str(row[0] or "").lower()
    if "auto_increment" not in extra:
        conn.exec_driver_sql(
            f"ALTER TABLE `{table}` MODIFY COLUMN `{column}` INT NOT NULL AUTO_INCREMENT"
        )


def _ensure_index(
    conn: Connection,
    table: str,
    index_name: str,
    ddl: str,
) -> None:
    exists = conn.execute(
        text(
            """
            SELECT 1
            FROM information_schema.statistics
            WHERE table_schema = DATABASE()
              AND table_name = :table_name
              AND index_name = :index_name
            LIMIT 1
            """
        ),
        {"table_name": table, "index_name": index_name},
    ).scalar()
    if not exists:
        conn.exec_driver_sql(ddl)


def ensure_schema() -> None:
    """Create/refresh DWD tables, ADS views and supporting ODS indexes.

    Safe to call repeatedly. Existing ODS tables (ods_lob, ods_data_nb,
    ods_pattern) are extended, never recreated.
    """
    statements = _split_sql(config.SCHEMA_FILE.read_text(encoding="utf-8"))
    with get_engine().begin() as conn:
        for stmt in statements:
            conn.exec_driver_sql(stmt)

        # ODS tables were delivered without AUTO_INCREMENT ids or useful batch
        # indexes; add them idempotently so uploads/batch copies can insert rows.
        _ensure_auto_increment(conn, "ods_lob")
        _ensure_auto_increment(conn, "ods_data_nb")
        _ensure_auto_increment(conn, "ods_pattern")
        _ensure_index(
            conn,
            "ods_lob",
            "uq_ods_lob_bp_code",
            "ALTER TABLE ods_lob ADD UNIQUE KEY uq_ods_lob_bp_code (bp_code)",
        )
        _ensure_index(
            conn,
            "ods_data_nb",
            "idx_ods_data_nb_batch",
            "ALTER TABLE ods_data_nb ADD INDEX idx_ods_data_nb_batch "
            "(valuation_quarter, valuation_round, bp_code)",
        )
        _ensure_index(
            conn,
            "ods_pattern",
            "idx_ods_pattern_batch",
            "ALTER TABLE ods_pattern ADD INDEX idx_ods_pattern_batch "
            "(valuation_quarter, valuation_round, bp_code)",
        )

        # Register any legacy ODS batch keys not yet present in ods_batch.
        conn.exec_driver_sql(
            """
            INSERT IGNORE INTO ods_batch (valuation_quarter, valuation_round, created_by)
            SELECT src.valuation_quarter, src.valuation_round, 'system'
            FROM (
                SELECT DISTINCT valuation_quarter, valuation_round
                FROM ods_data_nb
                WHERE valuation_quarter IS NOT NULL AND valuation_round IS NOT NULL
                UNION
                SELECT DISTINCT valuation_quarter, valuation_round
                FROM ods_pattern
                WHERE valuation_quarter IS NOT NULL AND valuation_round IS NOT NULL
            ) src
            """
        )
