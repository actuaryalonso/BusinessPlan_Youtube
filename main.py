"""Calculation engine entry point.

``calculate_snapshot`` loops over every LOB in a batch snapshot, instantiates
one :class:`lob.LOB` per line of business and collects the UY/FY result rows.
``run_batch_calculation`` wraps that in persistence + run logging, and the
same file doubles as a command-line runner::

    python main.py                 # recalculate every batch
    python main.py --batch "Batch B"
    python main.py --batch 2
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pandas as pd

import config
import db
from lob import LOB, LOBValidationError


@dataclass
class CalculationOutcome:
    """In-memory result of calculating one batch snapshot."""

    uy_rows: list[dict[str, Any]] = field(default_factory=list)
    fy_rows: list[dict[str, Any]] = field(default_factory=list)
    lobs_processed: int = 0
    lobs_skipped: int = 0
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.lobs_processed > 0


@dataclass
class BatchRunSummary:
    """Result of one persisted batch calculation (also written to the run log)."""

    batch_id: int
    batch_name: str
    status: str
    run_id: int | None
    ok: bool
    lobs_processed: int
    lobs_skipped: int
    n_rows_uy: int
    n_rows_fy: int
    duration_ms: int
    message: str
    started_at: datetime
    finished_at: datetime


def _short_list(items: list[str], max_items: int = 8) -> str:
    if len(items) <= max_items:
        return ", ".join(items)
    return ", ".join(items[:max_items]) + f", … (+{len(items) - max_items} more)"


def calculate_snapshot(
    lobs: pd.DataFrame,
    assumptions: pd.DataFrame,
    patterns: pd.DataFrame,
) -> CalculationOutcome:
    """Loop over the LOB master and calculate each LOB from snapshot inputs."""
    outcome = CalculationOutcome()
    if lobs is None or lobs.empty:
        outcome.message = "Batch snapshot contains no LOB master rows."
        return outcome

    nb_groups: dict[str, pd.DataFrame] = {}
    if assumptions is not None and not assumptions.empty:
        nb_groups = {str(code): grp for code, grp in assumptions.groupby("bp_code", sort=False)}
    pattern_groups: dict[str, pd.DataFrame] = {}
    if patterns is not None and not patterns.empty:
        pattern_groups = {str(code): grp for code, grp in patterns.groupby("bp_code", sort=False)}

    no_data: list[str] = []
    invalid: list[str] = []

    for rec in lobs.itertuples(index=False):
        bp_code = str(rec.bp_code)
        attributes = {
            "region": rec.region,
            "lob": rec.lob,
            "type": rec.type,
            "nature": rec.nature,
        }
        lob = LOB(
            bp_code=bp_code,
            attributes=attributes,
            assumptions=nb_groups.get(bp_code),
            patterns=pattern_groups.get(bp_code),
        )
        try:
            issues = lob.validation_issues()
            if issues:
                outcome.lobs_skipped += 1
                if issues[0].startswith("no new-business assumptions"):
                    no_data.append(bp_code)
                else:
                    invalid.append(f"{bp_code} ({'; '.join(issues[:2])})")
                continue
            result = lob.calculate()
        except LOBValidationError as exc:
            outcome.lobs_skipped += 1
            invalid.append(f"{bp_code} ({exc})")
            continue
        except Exception as exc:  # defensive: one bad LOB must not stop the batch
            outcome.lobs_skipped += 1
            invalid.append(f"{bp_code} ({type(exc).__name__}: {exc})")
            continue

        outcome.lobs_processed += 1
        outcome.uy_rows.extend(result.uy_rows)
        outcome.fy_rows.extend(result.fy_rows)

    total = len(lobs)
    parts = [f"Calculated {outcome.lobs_processed} of {total} LOBs."]
    if no_data:
        parts.append(f"No new-business assumptions ({len(no_data)}): {_short_list(no_data)}.")
    if invalid:
        parts.append("Skipped with issues: " + "; ".join(invalid[:4]))
        if len(invalid) > 4:
            parts.append(f"… (+{len(invalid) - 4} more)")
    if not outcome.ok:
        parts.append("No LOB produced results; check inputs or create a batch from populated ODS data.")
    outcome.message = " ".join(parts)
    return outcome


def run_batch_calculation(batch_id: int, trigger: str = "Manual") -> BatchRunSummary:
    """Clear, calculate and persist results for one batch, then write a run-log row."""
    batch = db.get_batch(batch_id)
    if batch is None:
        raise ValueError(f"Batch {batch_id} does not exist.")
    batch_name = batch["batch_name"]

    started_at = datetime.now()
    t0 = time.perf_counter()
    status = config.RUN_FAILED
    processed = skipped = n_uy = n_fy = 0
    message = ""

    try:
        db.set_batch_status(batch_id, config.BATCH_RUNNING)
        db.clear_batch_results(batch_id)
        snapshot = db.load_snapshot(batch_id)
        outcome = calculate_snapshot(snapshot["lobs"], snapshot["nb"], snapshot["patterns"])
        processed = outcome.lobs_processed
        skipped = outcome.lobs_skipped
        message = outcome.message
        if outcome.ok:
            db.insert_batch_results(batch_id, outcome.uy_rows, outcome.fy_rows)
            n_uy, n_fy = len(outcome.uy_rows), len(outcome.fy_rows)
            db.set_batch_status(batch_id, config.BATCH_READY)
            status = config.RUN_SUCCESS
        else:
            db.set_batch_status(batch_id, config.BATCH_FAILED)
            status = config.RUN_FAILED
    except Exception as exc:
        status = config.RUN_FAILED
        message = f"Calculation failed: {db.sanitize_error(exc)}"
        processed = skipped = n_uy = n_fy = 0
        try:
            db.clear_batch_results(batch_id)
            db.set_batch_status(batch_id, config.BATCH_FAILED)
        except Exception:
            pass

    finished_at = datetime.now()
    duration_ms = int((time.perf_counter() - t0) * 1000)
    run_id = db.insert_run_log(
        run_type=config.RUN_TYPE_CALC,
        batch_id=batch_id,
        batch_name=batch_name,
        trigger_source=trigger,
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        duration_ms=duration_ms,
        lobs_processed=processed,
        lobs_skipped=skipped,
        n_rows_uy=n_uy,
        n_rows_fy=n_fy,
        message=message,
    )
    return BatchRunSummary(
        batch_id=batch_id,
        batch_name=batch_name,
        status=status,
        run_id=run_id,
        ok=status == config.RUN_SUCCESS,
        lobs_processed=processed,
        lobs_skipped=skipped,
        n_rows_uy=n_uy,
        n_rows_fy=n_fy,
        duration_ms=duration_ms,
        message=message,
        started_at=started_at,
        finished_at=finished_at,
    )


def run_all_batches(trigger: str = "Manual") -> list[BatchRunSummary]:
    """Recalculate every batch that exists."""
    batches = db.list_batches_raw()
    return [run_batch_calculation(int(row.batch_id), trigger=trigger) for row in batches.itertuples(index=False)]


def _resolve_batch_ids(selector: str | None) -> list[int]:
    batches = db.list_batches_raw()
    if selector is None:
        return [int(v) for v in batches["batch_id"].tolist()]
    text = selector.strip()
    by_id = batches.loc[batches["batch_id"].astype(str) == text]
    if not by_id.empty:
        return [int(by_id.iloc[0]["batch_id"])]
    by_name = batches.loc[batches["batch_name"].str.lower() == text.lower()]
    if not by_name.empty:
        return [int(by_name.iloc[0]["batch_id"])]
    raise ValueError(f"No batch matches '{selector}'.")


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the reinsurance business plan calculation engine.")
    parser.add_argument("--batch", help="Batch name or numeric id. Omit to recalculate all batches.")
    parser.add_argument("--trigger", default="CLI", help="Label stored in the run log (default: CLI).")
    args = parser.parse_args(argv)
    try:
        db.ensure_database()
        batch_ids = _resolve_batch_ids(args.batch)
        if not batch_ids:
            print("No batches found. Create a batch from the Batch Administration page first.")
            return 0
        summaries = [run_batch_calculation(bid, trigger=args.trigger) for bid in batch_ids]
    except (ValueError, db.DatabaseError, config.ConfigError) as exc:
        print(f"ERROR: {exc}")
        return 1

    print(f"Recalculated {len(summaries)} batch(es):")
    for s in summaries:
        print(
            f"  [{s.status}] {s.batch_name} (id={s.batch_id}) — "
            f"LOBs {s.lobs_processed}/{s.lobs_processed + s.lobs_skipped}, "
            f"UY rows {s.n_rows_uy}, FY rows {s.n_rows_fy}, {s.duration_ms} ms, run #{s.run_id}"
        )
        print(f"      {s.message}")
    return 0 if all(s.ok for s in summaries) else 1


if __name__ == "__main__":
    sys.exit(_cli())
