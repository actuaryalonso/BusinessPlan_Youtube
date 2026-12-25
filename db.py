"""MySQL connection helpers (SQLAlchemy + PyMySQL).

All modules go through :func:`get_engine` so connection pooling and
``.env`` loading live in one place.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from config import db_settings

ROOT_DIR = Path(__file__).resolve().parent
SCHEMA_FILE = ROOT_DIR / "sql" / "schema.sql"


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Create (once per process) the SQLAlchemy engine for demo_youtube."""
    cfg = db_settings()
    url = (
        f"mysql+pymysql://{quote_plus(str(cfg['user']))}:{quote_plus(str(cfg['password']))}"
        f"@{cfg['host']}:{cfg['port']}/{cfg['database']}?charset=utf8mb4"
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=3600,
        pool_size=5,
        max_overflow=5,
    )


def read_sql(sql, params: dict | None = None) -> pd.DataFrame:
    """Run a SELECT and return a DataFrame. ``sql`` may be a string or TextClause."""
    stmt = text(sql) if isinstance(sql, str) else sql
    with get_engine().connect() as conn:
        return pd.read_sql(stmt, conn, params=params or {})


def _split_sql_statements(script: str) -> list[str]:
    """Split a simple DDL script into statements (no procedures/delimiters)."""
    lines: list[str] = []
    for line in script.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        lines.append(line)
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]


def init_schema() -> None:
    """Apply sql/schema.sql (idempotent: tables IF NOT EXISTS, OR REPLACE views)."""
    script = SCHEMA_FILE.read_text(encoding="utf-8")
    statements = _split_sql_statements(script)
    with get_engine().begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))


if __name__ == "__main__":
    init_schema()
    print("Schema initialised successfully.")
