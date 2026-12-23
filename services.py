"""Business services between the Streamlit pages and the database/engine.

Read functions are cached for a short TTL and always query ADS views.
Write functions keep batch snapshots, calculations and the run log consistent.
"""
from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Any

import pandas as pd
import streamlit as st

import config
import db
import main


class ServiceError(RuntimeError):
    """A user-facing business rule or persistence error."""


class ValidationError(ServiceError):
    """Raised when user input fails validation (nothing is written)."""


# ---------------------------------------------------------------------------
# Cache-aware reads (ADS views only)
# ---------------------------------------------------------------------------
def invalidate_cache() -> None:
    """Drop all cached reads after a write."""
    st.cache_data.clear()


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_batch_summary() -> pd.DataFrame:
    return db.fetch_batch_summary()


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_filter_options() -> dict[str, list[str]]:
    dim = db.fetch_filter_lob_dimension()
    options: dict[str, list[str]] = {}
    for _, column in config.FILTERS:
        if dim.empty or column not in dim.columns:
            options[column] = []
        else:
            values = dim[column].dropna().astype(str).unique().tolist()
            options[column] = sorted(values)
    return options


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_ods_tables() -> dict[str, pd.DataFrame]:
    return db.fetch_ods_tables()


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_assumption_detail(batch_id: int) -> pd.DataFrame:
    return db.fetch_assumption_detail(batch_id)


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_uy_result(batch_id: int) -> pd.DataFrame:
    return db.fetch_uy_result(batch_id)


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_fy_result(batch_id: int) -> pd.DataFrame:
    return db.fetch_fy_result(batch_id)


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_fy_quarterly(batch_id: int) -> pd.DataFrame:
    return db.fetch_fy_quarterly(batch_id)


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_fy_by_source(batch_id: int) -> pd.DataFrame:
    return db.fetch_fy_by_source(batch_id)


@st.cache_data(ttl=config.CACHE_TTL_SECONDS, show_spinner=False)
def get_run_log(limit: int = 100) -> pd.DataFrame:
    return db.fetch_run_log(limit)


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------
def seed_demo_if_needed() -> None:
    """First-run seed: Batch A from ODS and Batch B as a copy of Batch A."""
    if db.get_meta(config.META_SEEDED) == "1":
        return
    batches = db.list_batches_raw()
    if batches.empty:
        counts = db.ods_counts()
        # Only seed when the ODS inputs are populated; otherwise the user
        # uploads inputs first and creates batches manually.
        if counts["lob"] > 0 and counts["nb"] > 0 and counts["pattern"] > 0:
            batch_a_id, _ = create_batch(
                config.DEFAULT_BATCH_A,
                "Baseline plan — initial ODS inputs",
                source_batch_id=None,
                trigger="Seed",
            )
            create_batch(
                config.DEFAULT_BATCH_B,
                "Working scenario — copy of Batch A for assumption updates",
                source_batch_id=batch_a_id,
                trigger="Seed",
            )
    db.set_meta(config.META_SEEDED, "1")
    invalidate_cache()


# ---------------------------------------------------------------------------
# Batch administration
# ---------------------------------------------------------------------------
def create_batch(
    name: str,
    description: str | None = None,
    source_batch_id: int | None = None,
    trigger: str = "Batch Administration",
) -> tuple[int, main.BatchRunSummary]:
    """Create a batch (snapshot copied from ODS or an existing batch) and calculate it."""
    clean_name = (name or "").strip()
    clean_desc = (description or "").strip() or None
    if not clean_name:
        raise ValidationError("Batch name is required.")
    if len(clean_name) > 100:
        raise ValidationError("Batch name must be 100 characters or fewer.")
    if clean_desc and len(clean_desc) > 255:
        raise ValidationError("Description must be 255 characters or fewer.")

    batches = db.list_batches_raw()
    if not batches.empty and (batches["batch_name"].str.lower() == clean_name.lower()).any():
        raise ValidationError(f"A batch named '{clean_name}' already exists. Choose another name.")

    source_batch = None
    if source_batch_id is not None:
        match = batches.loc[batches["batch_id"] == source_batch_id]
        if match.empty:
            raise ValidationError("The selected source batch no longer exists.")
        source_batch = match.iloc[0]
        source_label = f"Copy of {source_batch['batch_name']}"
    else:
        source_label = "ODS raw inputs (current)"
        counts = db.ods_counts()
        if counts["lob"] == 0 or counts["nb"] == 0:
            raise ValidationError(
                "ODS has no LOB or new-business inputs to copy. "
                "Upload inputs on the Data Management page first."
            )

    batch_id = db.create_batch_record(clean_name, clean_desc, source_label)
    try:
        if source_batch_id is None:
            copied = db.copy_snapshot_from_ods(batch_id)
        else:
            copied = db.copy_snapshot_from_batch(batch_id, source_batch_id)
        if copied["lob"] == 0 or copied["nb"] == 0 or copied["pattern"] == 0:
            raise ValidationError(
                "The selected source contains no LOB, new-business or pattern inputs to copy. "
                "Nothing was created."
            )
        summary = main.run_batch_calculation(batch_id, trigger=trigger)
    except Exception:
        # Do not leave a half-created, input-less batch behind.
        try:
            db.delete_batch_record(batch_id)
        except Exception:
            pass
        raise
    finally:
        invalidate_cache()
    return batch_id, summary


def delete_batch(batch_id: int) -> str:
    """Delete a batch and its inputs/results. Run-log history is retained."""
    batch = db.get_batch(batch_id)
    if batch is None:
        raise ValidationError("The selected batch no longer exists.")
    deleted = db.delete_batch_record(batch_id)
    if not deleted:
        raise ValidationError("The selected batch no longer exists.")
    invalidate_cache()
    return str(batch["batch_name"])


# ---------------------------------------------------------------------------
# Business plan: assumption update + recalculation
# ---------------------------------------------------------------------------
def update_batch_assumptions(
    batch_id: int,
    updates: pd.DataFrame,
    trigger: str = "Business Plan",
) -> main.BatchRunSummary:
    """Validate and save wide assumption edits for one batch, then recalculate it.

    ``updates`` must contain ``bp_code, UY, UQ, EPI, LR, AcqR`` (LR and AcqR as
    decimals). Every key must already exist in the batch snapshot.
    """
    required = {"bp_code", "UY", "UQ", "EPI", "LR", "AcqR"}
    missing = required - set(updates.columns)
    if missing:
        raise ValidationError("Assumption update is missing columns: " + ", ".join(sorted(missing)))
    if updates.empty:
        raise ValidationError("There are no assumptions to update.")
    if db.get_batch(batch_id) is None:
        raise ValidationError("The selected batch no longer exists.")

    existing = db.fetch_assumption_detail(batch_id)
    existing_keys = {
        (str(r.bp_code), int(r.UY), int(r.UQ), str(r.assumption_type))
        for r in existing.itertuples(index=False)
    }

    rows: list[dict[str, Any]] = []
    for rec in updates.itertuples(index=False):
        try:
            bp_code = str(rec.bp_code)
            uy = int(rec.UY)
            uq = int(rec.UQ)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Assumption rows contain invalid keys.") from exc
        for measure in config.ASSUMPTION_TYPES:
            try:
                value = float(getattr(rec, measure))
            except (TypeError, ValueError) as exc:
                raise ValidationError(f"{uy}Q{uq} {measure} must be numeric.") from exc
            if not math.isfinite(value):
                raise ValidationError(f"{uy}Q{uq} {measure} must be a number.")
            low, high = config.BOUNDS[measure]
            if value < low or (high is not None and value > high):
                if high is None:
                    raise ValidationError(f"{uy}Q{uq} {measure} must be >= {low:g}.")
                raise ValidationError(
                    f"{uy}Q{uq} {measure} must be between {low:g} and {high:g}."
                )
            if (bp_code, uy, uq, measure) not in existing_keys:
                raise ValidationError(
                    f"{uy}Q{uq} {measure} does not exist in this batch and cannot be added here."
                )
            rows.append(
                {
                    "batch_id": batch_id,
                    "bp_code": bp_code,
                    "UY": uy,
                    "UQ": uq,
                    "assumption_type": measure,
                    "in_value": value,
                }
            )

    db.update_batch_assumptions(rows)
    try:
        summary = main.run_batch_calculation(batch_id, trigger=trigger)
    finally:
        invalidate_cache()
    return summary


# ---------------------------------------------------------------------------
# Data management: run engine, load ODS inputs
# ---------------------------------------------------------------------------
def run_calculation(batch_id: int | None = None, trigger: str = "Data Management") -> list[main.BatchRunSummary]:
    """Recalculate one batch or all batches."""
    try:
        if batch_id is None:
            return main.run_all_batches(trigger=trigger)
        return [main.run_batch_calculation(batch_id, trigger=trigger)]
    finally:
        invalidate_cache()


def load_ods_inputs(lobs: pd.DataFrame, nb: pd.DataFrame, patterns: pd.DataFrame, trigger: str = "Data Management") -> dict[str, int]:
    """Replace the ODS raw input tables with a validated upload and log the load."""
    started_at = datetime.now()
    t0 = time.perf_counter()
    status = config.RUN_SUCCESS
    message = ""
    try:
        counts = db.replace_ods(lobs, nb, patterns)
        message = (
            f"Loaded ODS inputs — ods_lob: {counts['lob']} rows, ods_data_nb: {counts['nb']} rows, "
            f"ods_pattern: {counts['pattern']} rows. Existing batches keep their input snapshots; "
            "create a new batch from ODS to use this upload."
        )
    except Exception as exc:
        status = config.RUN_FAILED
        message = f"ODS load failed: {db.sanitize_error(exc)}"
        finished_at = datetime.now()
        try:
            db.insert_run_log(
                run_type=config.RUN_TYPE_ODS_LOAD,
                batch_id=None,
                batch_name=None,
                trigger_source=trigger,
                status=status,
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=int((time.perf_counter() - t0) * 1000),
                message=message,
            )
        except Exception:
            pass
        invalidate_cache()
        raise ServiceError(message) from exc

    finished_at = datetime.now()
    db.insert_run_log(
        run_type=config.RUN_TYPE_ODS_LOAD,
        batch_id=None,
        batch_name=None,
        trigger_source=trigger,
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        duration_ms=int((time.perf_counter() - t0) * 1000),
        message=message,
    )
    invalidate_cache()
    return counts
