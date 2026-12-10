"""Deterministic synthetic bars for tests/demos. NOT market data."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from quant_lab.data.models import Bar


def synthetic_bars(
    n: int = 200,
    seed: int = 42,
    interval: timedelta = timedelta(minutes=1),
    start: datetime | None = None,
    start_price: Decimal = Decimal("100"),
    instrument: str = "BTCUSDT",
    venue: str = "synthetic",
) -> list[Bar]:
    if n < 0:
        raise ValueError("n must be >= 0")
    if interval <= timedelta(0):
        raise ValueError("interval must be positive")
    if not isinstance(start_price, Decimal) or not start_price.is_finite() or start_price <= 0:
        raise ValueError("start_price must be a finite positive Decimal")
    if not instrument.strip() or not venue.strip():
        raise ValueError("instrument and venue must be non-empty")
    rng = random.Random(seed)
    ts = start or datetime(2024, 1, 1, tzinfo=UTC)
    price = float(start_price)
    bars: list[Bar] = []
    drift = 0.0
    for i in range(n):
        drift += rng.gauss(0, 0.0005)
        change = rng.gauss(drift * 0.01, 0.004)
        open_ = price
        close = max(open_ * (1 + change), 0.01)
        high = max(open_, close) * (1 + abs(rng.gauss(0, 0.0015)))
        low = min(open_, close) * (1 - abs(rng.gauss(0, 0.0015)))
        bars.append(
            Bar(
                ts=ts + interval * i,
                open=Decimal(str(round(open_, 6))),
                high=Decimal(str(round(high, 6))),
                low=Decimal(str(round(low, 6))),
                close=Decimal(str(round(close, 6))),
                volume=Decimal(str(round(rng.uniform(10, 100), 4))),
                instrument=instrument,
                venue=venue,
            )
        )
        price = close
    return bars
