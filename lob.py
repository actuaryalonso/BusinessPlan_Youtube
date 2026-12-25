"""Line-of-business (LOB) calculation engine.

``LOB`` owns the business-plan calculations for one LOB (``bp_code``) within one
batch.  It is a pure calculation object: it receives ODS-shaped DataFrames from
``main.py`` and returns DataFrames; it never talks to the database.

Underwriting-year (UY) basis, calculated at UY x UQ:
    0. EPI       = input, ultimate premium
    1. UL        = EPI x LR
    2. UAC       = EPI x AcqR
    3. UY Profit = EPI - UL - UAC

Financial-year (FY) basis, calculated at UY x UQ x DQ:
    1. GEP       = EPI x Earned Pattern[DQ]
    2. GIL       = GEP x LR
    3. GEC       = GEP x AcqR
    4. FY Profit = GEP - GIL - GEC

DQ is the development quarter of the Earned Pattern, with DQ = 1 corresponding
to the underwriting quarter itself.  An amount written in (UY, UQ) is earned in
financial year ``UY + floor((UQ - 1 + DQ - 1) / 4)``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from config import ASSUMPTION_TYPE_MAP, ASSUMPTION_TYPES


@dataclass
class LOBResult:
    """Results produced by :meth:`LOB.run`."""

    bp_code: str
    uy: pd.DataFrame
    fy: pd.DataFrame
    warnings: list[str] = field(default_factory=list)


def _normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [str(c).strip().lower() for c in out.columns]
    return out


class LOB:
    """One line of business and its business-plan calculation steps."""

    def __init__(
        self,
        bp_code: str,
        data_nb: pd.DataFrame,
        earned_pattern: pd.DataFrame,
        region: str | None = None,
        lob: str | None = None,
        type: str | None = None,
        nature: str | None = None,
    ) -> None:
        self.bp_code = str(bp_code).strip().upper()
        self.region = region
        self.lob = lob
        self.type = type
        self.nature = nature
        self.warnings: list[str] = []

        self.assumptions: pd.DataFrame = self._build_assumptions(data_nb)
        self.earned_pattern: pd.Series = self._build_earned_pattern(earned_pattern)

    # ------------------------------------------------------------------
    # Input preparation and validation
    # ------------------------------------------------------------------
    def _build_assumptions(self, data_nb: pd.DataFrame) -> pd.DataFrame:
        """Pivot long ``ods_data_nb`` rows into one row per (uy, uq)."""
        if data_nb is None or len(data_nb) == 0:
            raise ValueError(f"LOB {self.bp_code}: no assumption rows in ods_data_nb.")

        df = _normalise_columns(data_nb)
        required = {"assumption_type", "uy", "uq", "in_value"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(
                f"LOB {self.bp_code}: data_nb is missing column(s): {', '.join(sorted(missing))}."
            )

        df = df[["assumption_type", "uy", "uq", "in_value"]].copy()

        raw_type = df["assumption_type"].astype(str).str.strip()
        canonical = raw_type.str.lower().map(ASSUMPTION_TYPE_MAP)
        unknown = sorted(set(raw_type[canonical.isna()]))
        if unknown:
            raise ValueError(
                f"LOB {self.bp_code}: unknown assumption_type value(s): {', '.join(unknown)}. "
                f"Expected {', '.join(ASSUMPTION_TYPES)}."
            )
        df["assumption_type"] = canonical

        for col in ("uy", "uq", "in_value"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        if df[["uy", "uq", "in_value"]].isna().any().any():
            raise ValueError(
                f"LOB {self.bp_code}: UY, UQ and in_value must be numeric and non-blank."
            )
        if not np.isfinite(df["in_value"].to_numpy(dtype=float)).all():
            raise ValueError(f"LOB {self.bp_code}: in_value must be finite.")
        if ((df["uy"] % 1) != 0).any() or ((df["uq"] % 1) != 0).any():
            raise ValueError(f"LOB {self.bp_code}: UY and UQ must be whole numbers.")
        df["uy"] = df["uy"].astype(int)
        df["uq"] = df["uq"].astype(int)
        if (df["uy"] <= 0).any():
            raise ValueError(f"LOB {self.bp_code}: UY must be positive.")
        if ((df["uq"] < 1) | (df["uq"] > 4)).any():
            raise ValueError(f"LOB {self.bp_code}: UQ must be between 1 and 4.")

        duplicated = df.duplicated(["assumption_type", "uy", "uq"], keep=False)
        if duplicated.any():
            sample = (
                df.loc[duplicated, ["assumption_type", "uy", "uq"]]
                .drop_duplicates()
                .head(3)
                .to_dict("records")
            )
            raise ValueError(
                f"LOB {self.bp_code}: duplicate assumption rows for {sample}."
            )

        wide = df.pivot(index=["uy", "uq"], columns="assumption_type", values="in_value")
        missing_types = [t for t in ASSUMPTION_TYPES if t not in wide.columns]
        if missing_types:
            raise ValueError(
                f"LOB {self.bp_code}: missing assumption type(s): {', '.join(missing_types)}. "
                "Every (UY, UQ) needs EPI, LR and AcqR."
            )

        wide = wide[list(ASSUMPTION_TYPES)].rename(
            columns={"EPI": "epi", "LR": "lr", "AcqR": "acq_r"}
        )
        for col, label in (("epi", "EPI"), ("lr", "LR"), ("acq_r", "AcqR")):
            negative = wide[col] < 0
            if negative.any():
                sample = wide.index[negative].tolist()[:3]
                raise ValueError(
                    f"LOB {self.bp_code}: {label} must be non-negative (check {sample})."
                )

        wide = wide.astype(float).sort_index()
        wide.columns.name = None
        wide.index = pd.MultiIndex.from_tuples(
            [(int(uy), int(uq)) for uy, uq in wide.index], names=["uy", "uq"]
        )
        if wide.isna().any().any():
            raise ValueError(
                f"LOB {self.bp_code}: every (UY, UQ) must have EPI, LR and AcqR."
            )
        return wide

    def _build_earned_pattern(self, earned_pattern: pd.DataFrame) -> pd.Series:
        """Validate the Earned Pattern and return a sorted Series indexed by DQ."""
        if earned_pattern is None or len(earned_pattern) == 0:
            raise ValueError(f"LOB {self.bp_code}: Earned Pattern has no rows.")

        df = _normalise_columns(earned_pattern)
        required = {"dq", "in_value"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(
                f"LOB {self.bp_code}: earned_pattern is missing column(s): "
                f"{', '.join(sorted(missing))}."
            )

        df = df[["dq", "in_value"]].copy()
        for col in ("dq", "in_value"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        if df.isna().any().any() or not np.isfinite(df["in_value"].to_numpy(dtype=float)).all():
            raise ValueError(
                f"LOB {self.bp_code}: Earned Pattern DQ and in_value must be numeric and non-blank."
            )
        if ((df["dq"] % 1) != 0).any():
            raise ValueError(f"LOB {self.bp_code}: Earned Pattern DQ must be whole numbers.")
        df["dq"] = df["dq"].astype(int)
        if (df["dq"] < 1).any():
            raise ValueError(f"LOB {self.bp_code}: Earned Pattern DQ must be >= 1.")
        if (df["in_value"] < 0).any():
            raise ValueError(f"LOB {self.bp_code}: Earned Pattern weights must be non-negative.")

        duplicated = df["dq"].duplicated(keep=False)
        if duplicated.any():
            sample = sorted(df.loc[duplicated, "dq"].unique().tolist())[:5]
            raise ValueError(
                f"LOB {self.bp_code}: duplicate Earned Pattern DQ(s): {sample}."
            )

        series = df.set_index("dq")["in_value"].astype(float).sort_index()
        series.name = "earned_pattern"

        if (series == 0).all():
            raise ValueError(f"LOB {self.bp_code}: Earned Pattern has no non-zero weights.")

        total = float(series.sum())
        if abs(total - 1.0) > 1e-6:
            self.warnings.append(
                f"{self.bp_code}: Earned Pattern sums to {total:.6f} (expected 1.0)."
            )
        return series

    # ------------------------------------------------------------------
    # Underwriting-year basis
    # ------------------------------------------------------------------
    @staticmethod
    def _calc_ultimate_loss(epi: pd.Series, lr: pd.Series) -> pd.Series:
        """UL = EPI x LR."""
        return epi * lr

    @staticmethod
    def _calc_ultimate_acquisition_cost(epi: pd.Series, acq_r: pd.Series) -> pd.Series:
        """UAC = EPI x AcqR."""
        return epi * acq_r

    @staticmethod
    def _calc_uy_profit(epi: pd.Series, ul: pd.Series, uac: pd.Series) -> pd.Series:
        """UY Profit = EPI - UL - UAC."""
        return epi - ul - uac

    def calc_uy_basis(self) -> pd.DataFrame:
        """Calculate UY-basis results at (uy, uq) grain."""
        df = self.assumptions.reset_index()
        df.insert(0, "bp_code", self.bp_code)

        df["ul"] = self._calc_ultimate_loss(df["epi"], df["lr"])
        df["uac"] = self._calc_ultimate_acquisition_cost(df["epi"], df["acq_r"])
        df["uy_profit"] = self._calc_uy_profit(df["epi"], df["ul"], df["uac"])

        columns = [
            "bp_code", "uy", "uq", "epi", "lr", "acq_r", "ul", "uac", "uy_profit",
        ]
        return df[columns].sort_values(["uy", "uq"]).reset_index(drop=True)

    # ------------------------------------------------------------------
    # Financial-year basis
    # ------------------------------------------------------------------
    @staticmethod
    def _calc_gross_earned_premium(epi: pd.Series, earned_pattern: pd.Series) -> pd.Series:
        """GEP = EPI x Earned Pattern."""
        return epi * earned_pattern

    @staticmethod
    def _calc_gross_incurred_loss(gep: pd.Series, lr: pd.Series) -> pd.Series:
        """GIL = GEP x LR."""
        return gep * lr

    @staticmethod
    def _calc_gross_earned_commission(gep: pd.Series, acq_r: pd.Series) -> pd.Series:
        """GEC = GEP x AcqR."""
        return gep * acq_r

    @staticmethod
    def _calc_fy_profit(gep: pd.Series, gil: pd.Series, gec: pd.Series) -> pd.Series:
        """FY Profit = GEP - GIL - GEC."""
        return gep - gil - gec

    def calc_fy_basis(self) -> pd.DataFrame:
        """Calculate FY-basis results at (uy, uq, dq) grain for non-zero pattern weights."""
        assumptions = self.assumptions.reset_index()
        pattern = self.earned_pattern.rename("earned_pattern").reset_index()
        pattern = pattern[pattern["earned_pattern"] != 0]

        # Cross join every underwriting quarter with every non-zero development quarter.
        df = assumptions.merge(pattern, how="cross")
        df.insert(0, "bp_code", self.bp_code)

        # DQ 1 = underwriting quarter; four quarters per financial year.
        df["fy"] = df["uy"] + (df["uq"] - 1 + df["dq"] - 1) // 4

        df["gep"] = self._calc_gross_earned_premium(df["epi"], df["earned_pattern"])
        df["gil"] = self._calc_gross_incurred_loss(df["gep"], df["lr"])
        df["gec"] = self._calc_gross_earned_commission(df["gep"], df["acq_r"])
        df["fy_profit"] = self._calc_fy_profit(df["gep"], df["gil"], df["gec"])

        columns = [
            "bp_code", "uy", "uq", "fy", "dq", "epi", "lr", "acq_r",
            "earned_pattern", "gep", "gil", "gec", "fy_profit",
        ]
        return (
            df[columns]
            .sort_values(["uy", "uq", "dq"])
            .reset_index(drop=True)
        )

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------
    def run(self) -> LOBResult:
        """Run both bases and return the LOB's results."""
        uy = self.calc_uy_basis()
        fy = self.calc_fy_basis()
        return LOBResult(bp_code=self.bp_code, uy=uy, fy=fy, warnings=list(self.warnings))
