"""Line-of-business calculation class.

`LOB` is the single calculation class for a line of business. `main.py` creates
one `LOB` instance per row in `ods_lob` and loops over all instances for each
valuation batch. Each instance implements the same business plan formulas for
its bp_code:

    UL  = EPI * LR
    UAC = EPI * AcqR
    GEP = EPI * Earned Pattern[DQ]
    GIL = GEP * LR
    GEC = GEP * AcqR
    UY Profit = EPI - UL - UAC
    FY Profit = GEP - GIL - GEC

Retro recoveries, ULAE, discounting, risk margin, written premium and claim
payments are deliberately out of scope for this demo.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import config


class CalculationError(ValueError):
    """Raised when a batch's inputs fail business validation."""


@dataclass
class LOBResult:
    """Rows produced by one LOB instance for one valuation batch."""

    bp_code: str
    uy_rows: list[dict[str, Any]] = field(default_factory=list)
    fy_rows: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _to_float(value: Any, context: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise CalculationError(f"{context}: value {value!r} is not numeric.") from None
    if not math.isfinite(number):
        raise CalculationError(f"{context}: value {value!r} is not finite.")
    return number


def _to_int(value: Any, context: str) -> int:
    number = _to_float(value, context)
    if not number.is_integer():
        raise CalculationError(f"{context}: value {value!r} must be a whole number.")
    return int(number)


class LOB:
    """Calculation class for one line of business (bp_code).

    Attributes
    ----------
    bp_code:
        Business plan code, e.g. ``"ABAA"``.
    valuation_quarter / valuation_round:
        The valuation batch this instance is calculated for.
    inputs:
        Rows from ``ods_data_nb`` for this bp_code and batch.
    patterns:
        Rows from ``ods_pattern`` for this bp_code and batch.
    dimension:
        Optional ``ods_lob`` metadata (region, lob, type, nature).
    """

    def __init__(
        self,
        bp_code: str,
        valuation_quarter: str,
        valuation_round: int,
        inputs: list[dict[str, Any]] | None = None,
        patterns: list[dict[str, Any]] | None = None,
        dimension: dict[str, Any] | None = None,
    ) -> None:
        self.bp_code = str(bp_code).strip()
        self.valuation_quarter = str(valuation_quarter)
        self.valuation_round = int(valuation_round)
        self.inputs = list(inputs or [])
        self.patterns = list(patterns or [])
        self.dimension = dict(dimension or {})

    # ------------------------------------------------------------------
    # Input preparation / validation
    # ------------------------------------------------------------------
    def _assumptions(self) -> list[tuple[int, int, float, float, float]]:
        """Pivot ods_data_nb rows to (UY, UQ) -> (EPI, LR, AcqR)."""
        buckets: dict[tuple[int, int], dict[str, float]] = {}
        for row in self.inputs:
            assumption_type = str(row.get("assumption_type", "")).strip()
            if assumption_type not in config.ASSUMPTION_TYPE_SET:
                raise CalculationError(
                    f"{self.bp_code}: unexpected assumption_type "
                    f"'{assumption_type}' in ods_data_nb."
                )
            uy = _to_int(row.get("UY"), f"{self.bp_code} ods_data_nb UY")
            uq = _to_int(row.get("UQ"), f"{self.bp_code} UY {uy} ods_data_nb UQ")
            if uq not in (1, 2, 3, 4):
                raise CalculationError(
                    f"{self.bp_code}: UQ must be between 1 and 4 (found {uq})."
                )
            if not (config.MIN_UY <= uy <= config.MAX_UY):
                raise CalculationError(
                    f"{self.bp_code}: UY {uy} is outside the allowed range "
                    f"{config.MIN_UY}-{config.MAX_UY}."
                )
            context = f"{self.bp_code} UY {uy} UQ {uq} {assumption_type}"
            value = _to_float(row.get("in_value"), context)
            bucket = buckets.setdefault((uy, uq), {})
            if assumption_type in bucket:
                raise CalculationError(
                    f"{self.bp_code}: duplicate {assumption_type} input for "
                    f"UY {uy} UQ {uq}."
                )
            bucket[assumption_type] = value

        prepared: list[tuple[int, int, float, float, float]] = []
        for uy, uq in sorted(buckets):
            values = buckets[(uy, uq)]
            missing = [t for t in config.ASSUMPTION_TYPES if t not in values]
            if missing:
                raise CalculationError(
                    f"{self.bp_code}: UY {uy} UQ {uq} is missing input(s): "
                    f"{', '.join(missing)}."
                )
            epi, lr, acq_r = values["EPI"], values["LR"], values["AcqR"]
            if epi < 0:
                raise CalculationError(
                    f"{self.bp_code}: UY {uy} UQ {uq} EPI cannot be negative."
                )
            if lr < 0:
                raise CalculationError(
                    f"{self.bp_code}: UY {uy} UQ {uq} LR cannot be negative."
                )
            if acq_r < 0:
                raise CalculationError(
                    f"{self.bp_code}: UY {uy} UQ {uq} AcqR cannot be negative."
                )
            prepared.append((uy, uq, epi, lr, acq_r))
        return prepared

    def _earned_pattern(self) -> tuple[list[tuple[int, float]], list[str]]:
        """Return [(DQ, weight)] for the earned pattern used in GEP.

        A pattern that does not sum to 1.0 is rescaled proportionally when
        config.NORMALIZE_EARNED_PATTERN is enabled; the raw sum and the scaling
        factor are returned as a warning so the run log records the adjustment.
        """
        eligible: list[dict[str, Any]] = []
        for row in self.patterns:
            assumption_type = str(row.get("assumption_type", "")).strip()
            if assumption_type != config.EARNED_PATTERN:
                continue
            basis = str(row.get("ri_basis") or config.PATTERN_RI_BASIS).strip().upper()
            if basis == config.PATTERN_RI_BASIS:
                eligible.append(row)

        if not eligible:
            raise CalculationError(
                f"{self.bp_code}: no '{config.EARNED_PATTERN}' rows found for "
                f"ri_basis '{config.PATTERN_RI_BASIS}'."
            )

        raw: dict[int, float] = {}
        for row in eligible:
            dq = _to_int(row.get("DQ"), f"{self.bp_code} ods_pattern DQ")
            if dq < 1:
                raise CalculationError(
                    f"{self.bp_code}: Earned Pattern DQ must be >= 1 (found {dq})."
                )
            if dq in raw:
                raise CalculationError(
                    f"{self.bp_code}: duplicate Earned Pattern row for DQ {dq}."
                )
            value = _to_float(
                row.get("in_value"), f"{self.bp_code} Earned Pattern DQ {dq}"
            )
            if value < 0:
                raise CalculationError(
                    f"{self.bp_code}: Earned Pattern DQ {dq} cannot be negative."
                )
            raw[dq] = value

        raw_sum = sum(raw.values())
        if raw_sum <= 0:
            raise CalculationError(
                f"{self.bp_code}: Earned Pattern has no positive weight."
            )

        warnings: list[str] = []
        weights = dict(raw)
        if abs(raw_sum - 1.0) > config.PATTERN_SUM_TOLERANCE:
            if config.NORMALIZE_EARNED_PATTERN:
                factor = 1.0 / raw_sum
                weights = {dq: value * factor for dq, value in raw.items()}
                warnings.append(
                    f"{self.bp_code}: Earned Pattern sums to {raw_sum:.6g} instead "
                    f"of 1.0; rescaled by factor {factor:.6g} so that 100% of EPI "
                    f"is earned."
                )
            else:
                raise CalculationError(
                    f"{self.bp_code}: Earned Pattern sums to {raw_sum:.6g}, "
                    f"expected 1.0 (tolerance {config.PATTERN_SUM_TOLERANCE})."
                )

        schedule = sorted((dq, weight) for dq, weight in weights.items() if weight > 0)
        if not schedule:
            raise CalculationError(
                f"{self.bp_code}: Earned Pattern has no positive weight after "
                f"normalisation."
            )
        return schedule, warnings

    # ------------------------------------------------------------------
    # Calculation
    # ------------------------------------------------------------------
    def calculate(self) -> LOBResult:
        """Calculate DWD-grain UY and FY rows for this LOB instance."""
        if not self.inputs:
            return LOBResult(self.bp_code)

        result = LOBResult(self.bp_code)
        assumptions = self._assumptions()
        schedule, pattern_warnings = self._earned_pattern()
        result.warnings.extend(pattern_warnings)

        for uy, uq, epi, lr, acq_r in assumptions:
            # ---- Underwriting year basis --------------------------------
            ul = epi * lr
            uac = epi * acq_r
            uy_profit = epi - ul - uac
            result.uy_rows.append(
                {
                    "valuation_quarter": self.valuation_quarter,
                    "valuation_round": self.valuation_round,
                    "bp_code": self.bp_code,
                    "UY": uy,
                    "UQ": uq,
                    "epi": epi,
                    "lr": lr,
                    "acq_r": acq_r,
                    "ul": ul,
                    "uac": uac,
                    "uy_profit": uy_profit,
                }
            )

            # ---- Financial year basis -----------------------------------
            # DQ 1 is the calendar quarter in which the underwriting quarter
            # starts: calendar_index = UY*4 + (UQ-1) + (DQ-1).
            for dq, weight in schedule:
                calendar_index = uy * 4 + (uq - 1) + (dq - 1)
                fy = calendar_index // 4
                fq = calendar_index % 4 + 1
                gep = epi * weight
                gil = gep * lr
                gec = gep * acq_r
                fy_profit = gep - gil - gec
                result.fy_rows.append(
                    {
                        "valuation_quarter": self.valuation_quarter,
                        "valuation_round": self.valuation_round,
                        "bp_code": self.bp_code,
                        "UY": uy,
                        "UQ": uq,
                        "DQ": dq,
                        "FY": fy,
                        "FQ": fq,
                        "epi": epi,
                        "earned_pattern": weight,
                        "gep": gep,
                        "lr": lr,
                        "gil": gil,
                        "acq_r": acq_r,
                        "gec": gec,
                        "fy_profit": fy_profit,
                    }
                )

        return result
