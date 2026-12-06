"""Binance *public* historical klines loader (no keys, no orders).

Phase 1 benchmark instrument: BTCUSDT 1-minute bars from the public
market-data endpoint. Parsing is separated from fetching so tests use a
recorded fixture payload and never need the network.
"""

from __future__ import annotations

import json
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal

from quant_lab.data.models import Bar

KLINES_URL = "https://api.binance.com/api/v3/klines"


def parse_klines(payload: bytes | str, instrument: str = "BTCUSDT") -> list[Bar]:
    """Parse Binance kline array payload into bars (UTC, Decimal)."""
    rows = json.loads(payload) if isinstance(payload, (bytes, str)) else payload
    bars: list[Bar] = []
    for row in rows:
        open_time_ms = int(row[0])
        ts = datetime.fromtimestamp(open_time_ms / 1000, tz=UTC)
        bars.append(
            Bar(
                ts=ts,
                open=Decimal(str(row[1])),
                high=Decimal(str(row[2])),
                low=Decimal(str(row[3])),
                close=Decimal(str(row[4])),
                volume=Decimal(str(row[5])),
                instrument=instrument,
                venue="binance",
            )
        )
    return bars


def fetch_klines(
    instrument: str = "BTCUSDT",
    interval: str = "1m",
    limit: int = 500,
    timeout: float = 20.0,
) -> bytes:
    """Fetch raw JSON klines (read-only public GET; no credentials)."""
    url = f"{KLINES_URL}?symbol={instrument}&interval={interval}&limit={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "quant-lab/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed public URL)
        return resp.read()
