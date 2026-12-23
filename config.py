"""Configuration for the reinsurance business plan model.

Connection details are read from .env (never committed). Business rules that an
actuary may want to tune live here so the engine and the front end stay in sync.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
DB_CONFIG = {
    "DB_HOST": os.getenv("DB_HOST", "").strip(),
    "DB_PORT": os.getenv("DB_PORT", "3306").strip(),
    "DB_USER": os.getenv("DB_USER", "").strip(),
    "DB_PASSWORD": os.getenv("DB_PASSWORD", ""),
    "DB_NAME": os.getenv("DB_NAME", "demo_youtube").strip(),
}
DB_CONNECT_TIMEOUT = 15
DB_CHARSET = "utf8mb4"

SCHEMA_FILE = BASE_DIR / "sql" / "schema.sql"

# ---------------------------------------------------------------------------
# Model constants
# ---------------------------------------------------------------------------
ASSUMPTION_TYPES = ("EPI", "LR", "AcqR")
ASSUMPTION_TYPE_SET = set(ASSUMPTION_TYPES)

PATTERN_TYPES = ("Written Pattern", "Earned Pattern", "Payment Pattern")
EARNED_PATTERN = "Earned Pattern"
PATTERN_RI_BASIS = "ALL"

# Earned pattern is a distribution of premium over duration quarters and should
# sum to 1.0. If it does not, the engine rescales it proportionally (and logs a
# warning) when NORMALIZE_EARNED_PATTERN is True; otherwise the run fails.
PATTERN_SUM_TOLERANCE = 1e-4
NORMALIZE_EARNED_PATTERN = True

MIN_UY = 1900
MAX_UY = 2200

# ---------------------------------------------------------------------------
# Front end
# ---------------------------------------------------------------------------
PAGES = [
    "Batch Administration",
    "Business Plan",
    "Data Management",
    "Underwriting Year",
    "Financial Year",
]
APP_TITLE = "Reinsurance Business Plan"
APP_ICON = "📊"
