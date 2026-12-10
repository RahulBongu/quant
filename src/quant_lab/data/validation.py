"""Data-quality validation (Phase 1).

Checks duplicates, monotonicity, missing intervals, OHLC validity,
negative volume and outlier close-to-close jumps. Pure functions over
an in-memory bar list; no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from quant_lab.data.models import Bar


@dataclass(frozen=True)
class ValidationReport:
    row_count: int
    duplicate_timestamps: int
    non_monotonic_steps: int
    missing_intervals: int
    missing_timestamps: tuple  # tuple[datetime, ...] capped by caller via slice
    invalid_ohlc: int
    negative_volume: int
    outlier_jumps: int
    is_monotonic: bool
    details: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return (
            self.duplicate_timestamps == 0
            and self.non_monotonic_steps == 0
            and self.missing_intervals == 0
            and self.invalid_ohlc == 0
            and self.negative_volume == 0
            and self.outlier_jumps == 0
        )

    def to_dict(self) -> dict:
        return {
            "row_count": self.row_count,
            "duplicate_timestamps": self.duplicate_timestamps,
            "non_monotonic_steps": self.non_monotonic_steps,
            "missing_intervals": self.missing_intervals,
            "missing_timestamps": [t.isoformat() for t in self.missing_timestamps],
            "invalid_ohlc": self.invalid_ohlc,
            "negative_volume": self.negative_volume,
            "outlier_jumps": self.outlier_jumps,
            "is_monotonic": self.is_monotonic,
            "ok": self.ok,
        }


def _ohlc_valid(bar: Bar) -> bool:
    if bar.open <= 0 or bar.high <= 0 or bar.low <= 0 or bar.close <= 0:
        return False
    return (
        bar.high >= max(bar.open, bar.close)
        and bar.low <= min(bar.open, bar.close)
        and bar.high >= bar.low
    )


def validate_bars(
    bars: list[Bar],
    interval: timedelta,
    outlier_pct: Decimal = Decimal("0.20"),
    max_missing_listed: int = 1000,
) -> ValidationReport:
    if interval <= timedelta(0):
        raise ValueError("interval must be positive")
    if not isinstance(outlier_pct, Decimal) or not outlier_pct.is_finite() or outlier_pct < 0:
        raise ValueError("outlier_pct must be a finite non-negative Decimal")
    if max_missing_listed < 0:
        raise ValueError("max_missing_listed must be >= 0")
    seen: set = set()
    duplicates = 0
    non_monotonic = 0
    missing: list = []
    missing_count = 0
    invalid = 0
    neg_vol = 0
    outliers = 0
    prev: Bar | None = None
    for bar in bars:
        if bar.ts in seen:
            duplicates += 1
        seen.add(bar.ts)
        if not _ohlc_valid(bar):
            invalid += 1
        if bar.volume < 0:
            neg_vol += 1
        if prev is not None:
            delta = bar.ts - prev.ts
            if delta <= timedelta(0):
                non_monotonic += 1
            elif delta > interval:
                steps = int(delta / interval)
                missing_count += steps - 1
                for k in range(1, steps):
                    if len(missing) < max_missing_listed:
                        missing.append(prev.ts + interval * k)
            if prev.close != 0:
                jump = abs((bar.close - prev.close) / prev.close)
                if jump > outlier_pct:
                    outliers += 1
        prev = bar
    return ValidationReport(
        row_count=len(bars),
        duplicate_timestamps=duplicates,
        non_monotonic_steps=non_monotonic,
        missing_intervals=missing_count,
        missing_timestamps=tuple(missing),
        invalid_ohlc=invalid,
        negative_volume=neg_vol,
        outlier_jumps=outliers,
        is_monotonic=non_monotonic == 0 and duplicates == 0,
    )
