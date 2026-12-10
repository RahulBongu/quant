"""Core market-data types. All timestamps are timezone-aware UTC."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal


def ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware (UTC)")
    return ts.astimezone(UTC)


@dataclass(frozen=True)
class Bar:
    ts: datetime  # bar start / event time, UTC
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    instrument: str = "BTCUSDT"
    venue: str = "binance"

    def __post_init__(self) -> None:
        object.__setattr__(self, "ts", ensure_utc(self.ts))
        prices = (self.open, self.high, self.low, self.close)
        if any((not isinstance(p, Decimal)) or (not p.is_finite()) or p <= 0 for p in prices):
            raise ValueError("bar prices must be finite positive Decimals")
        if not isinstance(self.volume, Decimal) or not self.volume.is_finite() or self.volume < 0:
            raise ValueError("bar volume must be a finite non-negative Decimal")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError("bar OHLC violates high/low envelope")
        if not self.instrument or not self.venue:
            raise ValueError("bar instrument and venue must be non-empty")

    @property
    def close_float(self) -> float:
        return float(self.close)
