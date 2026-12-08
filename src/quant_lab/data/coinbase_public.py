"""Coinbase Exchange public candles loader (no keys, no orders).

Used ONLY for the attempt-#2 external-venue transfer run
(docs/ATTEMPT2_PROTOCOL.md Appendix A). Parsing is separated from
fetching so tests never need the network.

Coinbase returns candles newest-first as
[time, low, high, open, close, volume] arrays (time = bar start,
epoch seconds, UTC); hourly granularity is 3600.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from decimal import Decimal

from quant_lab.data.models import Bar

CANDLES_URL = "https://api.exchange.coinbase.com/products/{product}/candles"
GRANULARITY_1H = 3600
GRANULARITY_1M = 60


def parse_coinbase_candles(
    payload: bytes | str, product: str = "BTC-USD"
) -> list[Bar]:
    """Parse Coinbase candle arrays into ascending Bar list (UTC, Decimal)."""
    rows = json.loads(payload) if isinstance(payload, (bytes, str)) else payload
    bars: list[Bar] = []
    for row in rows:
        ts = datetime.fromtimestamp(int(row[0]), tz=UTC)
        low, high, open_, close, volume = (Decimal(str(row[i])) for i in range(1, 6))
        bars.append(
            Bar(
                ts=ts,
                open=open_,
                high=high,
                low=low,
                close=close,
                volume=volume,
                instrument=product,
                venue="coinbase",
            )
        )
    bars.sort(key=lambda b: b.ts)
    return bars


def fetch_candles_page(
    product: str = "BTC-USD",
    granularity: int = GRANULARITY_1H,
    start: datetime | None = None,
    end: datetime | None = None,
    timeout: float = 30.0,
) -> bytes:
    """One public candles page (read-only GET; no credentials)."""
    params: dict[str, str] = {"granularity": str(granularity)}
    if start is not None:
        params["start"] = start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if end is not None:
        params["end"] = end.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = CANDLES_URL.format(product=product) + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "quant-lab/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed public URL)
        return resp.read()
