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

    @property
    def close_float(self) -> float:
        return float(self.close)
