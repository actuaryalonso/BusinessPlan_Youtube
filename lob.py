"""Line-of-business calculation engine.

``LOB`` owns the calculation steps for one line of business. ``main.py``
creates one instance per LOB in the batch snapshot and asks it to calculate.

Formulas (all monetary values in USD 000):

Underwriting-year (ultimate) basis, per UY/UQ cohort:
    UL        = EPI x LR
    UAC       = EPI x AcqR
    UY Profit = EPI - UL - UAC

Financial-year (earned) basis, per cohort UY/UQ and development quarter DQ:
    GEP       = EPI x Earned Pattern[DQ]
    GIL       = GEP x LR
    GEC       = GEP x AcqR
    FY Profit = GEP - GIL - GEC

The earned pattern is applied from the cohort's own quarter: DQ 1 lands in
(UY, UQ), DQ 2 in the following calendar quarter, and so on.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

import config


class LOBValidationError(ValueError):
    """Raised when a LOB's inputs are not sufficient or not valid to calculate."""


@dataclass
class LOBResult:
    """Output of one LOB calculation (rows are ready to persist)."""

    bp_code: str
    uy_rows: list[dict[str, Any]] = field(default_factory=list)
    fy_rows: list[dict[str, Any]] = field(default_factory=list)


class LOB:
    """Calculates ultimate and earned results for a single line of business."""

    ASSUMPTION_COLUMNS = ("bp_code", "UY", "UQ", "assumption_type", "in_value")
    PATTERN_COLUMNS = ("bp_code", "assumption_type", "ri_basis", "DQ", "in_value")

    def __init__(
        self,
        bp_code: str,
        attributes: dict[str, Any],
        assumptions: pd.DataFrame | None = None,
        patterns: pd.DataFrame | None = None,
    ) -> None:
        self.bp_code = str(bp_code)
        self.attributes = {
            "region": attributes.get("region"),
            "lob": attributes.get("lob"),
            "type": attributes.get("type"),
            "nature": attributes.get("nature"),
        }
        self.assumptions = assumptions.copy() if assumptions is not None else pd.DataFrame()
        self.patterns = patterns.copy() if patterns is not None else pd.DataFrame()
        self._issues: list[str] | None = None

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def validation_issues(self) -> list[str]:
        """Return a list of reasons the LOB cannot be calculated (empty = ok)."""
        if self._issues is None:
            self._issues = self._validate()
        return list(self._issues)

    @property
    def is_calculable(self) -> bool:
        return not self.validation_issues()

    def validate_or_raise(self) -> None:
        issues = self.validation_issues()
        if issues:
            raise LOBValidationError("; ".join(issues))

    def _validate(self) -> list[str]:
        issues: list[str] = []
        grid = self._extract_grid(issues)
        if grid is None:
            return issues

        # New-business assumption bounds.
        for _, row in grid.iterrows():
            label = f"{int(row['UY'])}Q{int(row['UQ'])}"
            for measure in config.ASSUMPTION_TYPES:
                value = float(row[measure])
                if not math.isfinite(value):
                    issues.append(f"{label} {measure} is not a finite number")
                    continue
                low, high = config.BOUNDS[measure]
                if value < low or (high is not None and value > high):
                    if high is None:
                        issues.append(f"{label} {measure} must be >= {low:g}")
                    else:
                        issues.append(f"{label} {measure} must be between {low:g} and {high:g}")
            if len(issues) >= 8:
                break

        # Earned pattern validation.
        try:
            pattern = self._earned_pattern_series()
        except LOBValidationError as exc:
            issues.append(str(exc))
            return issues
        if pattern is None or pattern.empty:
            issues.append(
                f"missing {config.EARNED_PATTERN_TYPE} "
                f"(ri_basis = '{config.USED_PATTERN_BASIS}')"
            )
            return issues
        if pattern["DQ"].duplicated().any():
            issues.append("duplicate DQ values in Earned Pattern")
        if (pattern["DQ"] <= 0).any():
            issues.append("Earned Pattern DQ values must be positive integers")
        if not all(math.isfinite(float(v)) for v in pattern["in_value"]):
            issues.append("Earned Pattern contains non-finite values")
        elif (pattern["in_value"] < 0).any():
            issues.append("Earned Pattern factors must be non-negative")
        total = float(pattern["in_value"].sum())
        if abs(total - 1.0) > config.ENGINE_PATTERN_TOLERANCE:
            issues.append(
                f"Earned Pattern sums to {total:.6f} (must equal 1.0 so that "
                "ultimate and earned results reconcile)"
            )
        return issues

    def _extract_grid(self, issues: list[str]) -> pd.DataFrame | None:
        """Validate the raw assumptions and pivot them into one row per UY/UQ."""
        if self.assumptions is None or self.assumptions.empty:
            issues.append("no new-business assumptions (EPI / LR / AcqR)")
            return None
        missing_cols = [c for c in self.ASSUMPTION_COLUMNS if c not in self.assumptions.columns]
        if missing_cols:
            issues.append("assumption data is missing columns: " + ", ".join(missing_cols))
            return None

        df = self.assumptions.loc[
            self.assumptions["assumption_type"].isin(config.ASSUMPTION_TYPES)
        ].copy()
        if df.empty:
            issues.append("no new-business assumptions (EPI / LR / AcqR)")
            return None

        try:
            df["UY"] = df["UY"].astype(int)
            df["UQ"] = df["UQ"].astype(int)
            df["in_value"] = df["in_value"].astype(float)
        except (TypeError, ValueError):
            issues.append("assumption data contains non-numeric values")
            return None

        unknown_types = sorted(
            set(self.assumptions["assumption_type"].dropna().astype(str))
            - set(config.ASSUMPTION_TYPES)
        )
        if unknown_types:
            issues.append(
                "unsupported assumption type(s) for new business: " + ", ".join(unknown_types)
            )

        bad_uq = df.loc[~df["UQ"].isin(range(1, config.QUARTERS_PER_YEAR + 1))]
        if not bad_uq.empty:
            issues.append("UQ must be between 1 and 4")
        bad_uy = df.loc[(df["UY"] < config.MIN_UY) | (df["UY"] > config.MAX_UY)]
        if not bad_uy.empty:
            issues.append(f"UY must be between {config.MIN_UY} and {config.MAX_UY}")
        if df.duplicated(subset=["UY", "UQ", "assumption_type"]).any():
            issues.append("duplicate UY/UQ/assumption_type rows")
        if issues:
            return None

        grid = (
            df.pivot(index=["UY", "UQ"], columns="assumption_type", values="in_value")
            .reset_index()
            .sort_values(["UY", "UQ"])
            .reset_index(drop=True)
        )
        for measure in config.ASSUMPTION_TYPES:
            if measure not in grid.columns:
                issues.append(f"missing {measure} assumptions")
        if issues:
            return None

        # Every cohort quarter must carry EPI, LR and AcqR.
        incomplete = grid[list(config.ASSUMPTION_TYPES)].isna().any(axis=1)
        if incomplete.any():
            first = grid.loc[incomplete].iloc[0]
            missing = [m for m in config.ASSUMPTION_TYPES if pd.isna(first[m])]
            issues.append(
                f"incomplete EPI / LR / AcqR grid for {int(first['UY'])}Q{int(first['UQ'])} "
                f"(missing {', '.join(missing)})"
            )
            return None
        grid = grid[["UY", "UQ", *config.ASSUMPTION_TYPES]].copy()
        return grid

    def _earned_pattern_series(self) -> pd.DataFrame | None:
        """Return Earned Pattern rows for this LOB on the supported basis."""
        if self.patterns is None or self.patterns.empty:
            return None
        missing_cols = [c for c in self.PATTERN_COLUMNS if c not in self.patterns.columns]
        if missing_cols:
            raise LOBValidationError(
                "pattern data is missing columns: " + ", ".join(missing_cols)
            )
        mask = (
            (self.patterns["assumption_type"].astype(str) == config.EARNED_PATTERN_TYPE)
            & (self.patterns["ri_basis"].astype(str) == config.USED_PATTERN_BASIS)
        )
        subset = self.patterns.loc[mask, ["DQ", "in_value"]].copy()
        if subset.empty:
            return subset
        try:
            subset["DQ"] = subset["DQ"].astype(int)
            subset["in_value"] = subset["in_value"].astype(float)
        except (TypeError, ValueError) as exc:
            raise LOBValidationError("Earned Pattern contains non-numeric values") from exc
        return subset.sort_values("DQ").reset_index(drop=True)

    # ------------------------------------------------------------------
    # Calculation steps
    # ------------------------------------------------------------------
    def calculate(self) -> LOBResult:
        """Run all calculation steps for this LOB."""
        self.validate_or_raise()
        grid = self._pivot_assumptions()
        pattern = self._earned_pattern_series()
        assert pattern is not None  # guaranteed by validation
        pattern = pattern.loc[pattern["in_value"] != 0.0].sort_values("DQ")

        uy_rows = self._calculate_uy(grid)
        fy_rows = self._calculate_fy(grid, pattern)
        return LOBResult(bp_code=self.bp_code, uy_rows=uy_rows, fy_rows=fy_rows)

    def _pivot_assumptions(self) -> pd.DataFrame:
        """Step 1 - shape new-business assumptions as one row per UY/UQ cohort."""
        df = self.assumptions.loc[
            self.assumptions["assumption_type"].isin(config.ASSUMPTION_TYPES)
        ].copy()
        df["UY"] = df["UY"].astype(int)
        df["UQ"] = df["UQ"].astype(int)
        df["in_value"] = df["in_value"].astype(float)
        grid = (
            df.pivot(index=["UY", "UQ"], columns="assumption_type", values="in_value")
            .reset_index()
            .sort_values(["UY", "UQ"])
            .reset_index(drop=True)
        )
        return grid[["UY", "UQ", *config.ASSUMPTION_TYPES]]

    def _calculate_uy(self, grid: pd.DataFrame) -> list[dict[str, Any]]:
        """Step 2 - UY-basis ultimates: EPI, LR, AcqR, UL, EAC (UAC), UY Profit."""
        rows: list[dict[str, Any]] = []
        for rec in grid.itertuples(index=False):
            epi = float(rec.EPI)
            lr = float(rec.LR)
            acq_r = float(rec.AcqR)
            ul = epi * lr
            uac = epi * acq_r
            uy_profit = epi - ul - uac
            rows.append(
                {
                    "bp_code": self.bp_code,
                    **self.attributes,
                    "UY": int(rec.UY),
                    "UQ": int(rec.UQ),
                    "epi": epi,
                    "lr": lr,
                    "acq_r": acq_r,
                    "ul": ul,
                    "uac": uac,
                    "uy_profit": uy_profit,
                }
            )
        return rows

    def _calculate_fy(self, grid: pd.DataFrame, pattern: pd.DataFrame) -> list[dict[str, Any]]:
        """Step 3 - spread each cohort by the Earned Pattern into calendar quarters."""
        rows: list[dict[str, Any]] = []
        pattern_points = [(int(dq), float(factor)) for dq, factor in zip(pattern["DQ"], pattern["in_value"])]
        for rec in grid.itertuples(index=False):
            epi = float(rec.EPI)
            lr = float(rec.LR)
            acq_r = float(rec.AcqR)
            for dq, factor in pattern_points:
                fy_year, fy_q = self.calendar_quarter(int(rec.UY), int(rec.UQ), dq)
                gep = epi * factor
                gec = gep * acq_r
                gil = gep * lr
                fy_profit = gep - gil - gec
                rows.append(
                    {
                        "bp_code": self.bp_code,
                        **self.attributes,
                        "UY": int(rec.UY),
                        "UQ": int(rec.UQ),
                        "dq": dq,
                        "fy_year": fy_year,
                        "fy_q": fy_q,
                        "fy_quarter": f"{fy_year}Q{fy_q}",
                        "epi": epi,
                        "lr": lr,
                        "acq_r": acq_r,
                        "earn_factor": factor,
                        "gep": gep,
                        "gec": gec,
                        "gil": gil,
                        "fy_profit": fy_profit,
                    }
                )
        rows.sort(key=lambda r: (r["fy_year"], r["fy_q"], r["UY"], r["UQ"], r["dq"]))
        return rows

    @staticmethod
    def calendar_quarter(UY: int, UQ: int, dq: int) -> tuple[int, int]:
        """Calendar (year, quarter) reached ``dq`` development quarters after UY/UQ."""
        start = UY * config.QUARTERS_PER_YEAR + (UQ - 1)
        fy_year, fy_q0 = divmod(start + (dq - 1), config.QUARTERS_PER_YEAR)
        return int(fy_year), int(fy_q0 + 1)
