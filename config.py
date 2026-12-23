"""Central configuration for the reinsurance business plan demo.

Everything tunable lives here: connection settings (read from .env), model
conventions, naming constants and presentation labels.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class DBConfig:
    host: str
    port: int
    user: str
    password: str
    database: str


def get_db_config() -> DBConfig:
    """Read MySQL connection details from environment variables (.env)."""
    missing = [
        name
        for name in ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME")
        if not os.environ.get(name)
    ]
    if missing:
        raise ConfigError(
            "Missing database configuration: " + ", ".join(missing)
            + ". Copy .env.example to .env and fill it in."
        )
    try:
        port = int(os.environ["DB_PORT"])
    except ValueError as exc:
        raise ConfigError("DB_PORT must be an integer.") from exc
    return DBConfig(
        host=os.environ["DB_HOST"],
        port=port,
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ["DB_NAME"],
    )


# ---------------------------------------------------------------------------
# Application identity
# ---------------------------------------------------------------------------
APP_TITLE = "Reinsurance Business Plan"
APP_SUBTITLE = "Demo model · ODS → Python engine → DWD → ADS"
CURRENCY_UNIT = "USD 000"

# Pages are rendered by app.py in this order.
PAGES: list[dict] = [
    {"key": "batch_admin", "number": 1, "label": "Batch Administration",
     "module": "page_batch_admin",
     "subtitle": "Create, delete and monitor calculation batches."},
    {"key": "business_plan", "number": 2, "label": "Business Plan",
     "module": "page_business_plan",
     "subtitle": "Update Batch B assumptions and compare them with Batch A."},
    {"key": "data_management", "number": 3, "label": "Data Management",
     "module": "page_data_management",
     "subtitle": "Download templates, upload ODS inputs, run the engine and inspect the run log."},
    {"key": "underwriting_year", "number": 4, "label": "Underwriting Year",
     "module": "page_underwriting_year",
     "subtitle": "Ultimate results on an underwriting-year basis and batch comparison."},
    {"key": "financial_year", "number": 5, "label": "Financial Year",
     "module": "page_financial_year",
     "subtitle": "Earned results on a financial-year basis, batch comparison and UY source of profit."},
]
PAGE_BY_KEY = {p["key"]: p for p in PAGES}

# ---------------------------------------------------------------------------
# Model conventions
# ---------------------------------------------------------------------------
DEFAULT_BATCH_A = "Batch A"
DEFAULT_BATCH_B = "Batch B"

ASSUMPTION_TYPES = ("EPI", "LR", "AcqR")
VALIDATION_ASSUMPTION_TYPES = {"EPI", "LR", "AcqR"}

EARNED_PATTERN_TYPE = "Earned Pattern"
PATTERN_TYPES = ("Written Pattern", "Earned Pattern", "Payment Pattern")
USED_PATTERN_BASIS = "ALL"          # ri_basis used by the engine for the earned pattern

# Input acceptance ranges (new-business assumptions).
BOUNDS: dict[str, tuple[float, float | None]] = {
    "EPI": (0.0, None),   # non-negative
    "LR": (0.0, 2.0),
    "AcqR": (0.0, 1.0),
}
PATTERN_SUM_TOLERANCE = 1e-4        # upload validation tolerance for the earned pattern sum
ENGINE_PATTERN_TOLERANCE = 1e-6     # engine tolerance for the earned pattern sum
QUARTERS_PER_YEAR = 4
MIN_UY, MAX_UY = 1990, 2100
MAX_UPLOAD_ROWS = 20000
VALUATION_QUARTER_PATTERN = r"^\d{4}Q[1-4]$"

# Run log vocabulary
RUN_TYPE_CALC = "BATCH_CALC"
RUN_TYPE_ODS_LOAD = "ODS_LOAD"
RUN_TYPE_LABELS = {
    RUN_TYPE_CALC: "Batch calculation",
    RUN_TYPE_ODS_LOAD: "ODS input load",
}

# Batch lifecycle
BATCH_PENDING = "PENDING"
BATCH_RUNNING = "RUNNING"
BATCH_READY = "READY"
BATCH_FAILED = "FAILED"
RUN_SUCCESS = "SUCCESS"
RUN_FAILED = "FAILED"
RUN_RUNNING = "RUNNING"

# Seed metadata key
META_SEEDED = "seeded"

# Read cache
CACHE_TTL_SECONDS = 30

# Presentation labels for comparison columns
LABEL_A = "Batch A"
LABEL_B = "Batch B"
LABEL_DELTA = "Delta (B−A)"

# Sidebar filter definitions: (label, column)
FILTERS = [
    ("Region", "region"),
    ("LOB", "lob"),
    ("TYPE", "type"),
    ("NATURE", "nature"),
]
