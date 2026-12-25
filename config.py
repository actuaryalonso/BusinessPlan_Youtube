"""Application configuration and shared constants.

Connection settings are read from the project-level ``.env`` file, which is
git-ignored.  Nothing in this module ever logs or returns the password.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")

# ---------------------------------------------------------------------------
# Database connection (.env)
# ---------------------------------------------------------------------------
_REQUIRED_ENV_VARS = ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME")


def db_settings() -> dict[str, object]:
    """Return MySQL connection settings, raising a clear error if incomplete."""
    missing = [key for key in _REQUIRED_ENV_VARS if not os.getenv(key)]
    if missing:
        raise RuntimeError(
            "Missing database configuration in .env: " + ", ".join(missing)
        )
    return {
        "host": os.environ["DB_HOST"],
        "port": int(os.environ["DB_PORT"]),
        "user": os.environ["DB_USER"],
        "password": os.environ["DB_PASSWORD"],
        "database": os.environ["DB_NAME"],
    }


# ---------------------------------------------------------------------------
# Business-plan constants
# ---------------------------------------------------------------------------
ASSUMPTION_TYPES: tuple[str, ...] = ("EPI", "LR", "AcqR")
ASSUMPTION_TYPE_MAP: dict[str, str] = {
    "epi": "EPI",
    "lr": "LR",
    "acqr": "AcqR",
}

EARNED_PATTERN = "Earned Pattern"
WRITTEN_PATTERN = "Written Pattern"
PAYMENT_PATTERN = "Payment Pattern"
IGNORED_PATTERN_TYPES: tuple[str, ...] = (WRITTEN_PATTERN, PAYMENT_PATTERN)
DEFAULT_RI_BASIS = "ALL"

QUARTER_REGEX = re.compile(r"^\d{4}Q[1-4]$")

# Sheet names in the Excel upload/download template
SHEET_INSTRUCTIONS = "Instructions"
SHEET_LOB = "ods_lob"
SHEET_DATA_NB = "ods_data_nb"
SHEET_PATTERN = "ods_pattern"

LOB_COLUMNS: list[str] = ["bp_code", "region", "lob", "type", "nature"]
DATA_NB_COLUMNS: list[str] = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "assumption_type",
    "uy",
    "uq",
    "in_value",
]
PATTERN_COLUMNS: list[str] = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "assumption_type",
    "ri_basis",
    "dq",
    "in_value",
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def normalize_quarter(value: object) -> str:
    """Normalise and validate a valuation quarter such as ``2026Q4``."""
    quarter = str(value).strip().upper()
    if not QUARTER_REGEX.fullmatch(quarter):
        raise ValueError(
            f"Invalid valuation quarter '{value}'. Use the format YYYYQn, e.g. 2026Q4."
        )
    return quarter


def next_quarter(quarter: str) -> str:
    """Return the quarter immediately after ``quarter`` (e.g. 2026Q4 -> 2027Q1)."""
    quarter = normalize_quarter(quarter)
    year, q = int(quarter[:4]), int(quarter[-1])
    if q == 4:
        return f"{year + 1}Q1"
    return f"{year}Q{q + 1}"


def make_batch_name(quarter: str, valuation_round: int) -> str:
    """Batch label shown in the UI, e.g. ``2026Q4 R1``."""
    return f"{normalize_quarter(quarter)} R{int(valuation_round)}"
