"""Binance *public* historical klines loader (no keys, no orders).

Phase 1 benchmark instrument: BTCUSDT 1-minute bars from the public
market-data endpoint. Parsing is separated from fetching so tests use a
recorded fixture payload and never need the network.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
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


def fetch_klines_page(
    instrument: str = "BTCUSDT",
    interval: str = "1m",
    limit: int = 1000,
    start_time_ms: int | None = None,
    end_time_ms: int | None = None,
    timeout: float = 20.0,
) -> bytes:
    """One public klines page (read-only GET; no credentials)."""
    params = {"symbol": instrument, "interval": interval, "limit": limit}
    if start_time_ms is not None:
        params["startTime"] = start_time_ms
    if end_time_ms is not None:
        params["endTime"] = end_time_ms
    url = f"{KLINES_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "quant-lab/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed public URL)
        return resp.read()


def fetch_klines(
    instrument: str = "BTCUSDT",
    interval: str = "1m",
    limit: int = 500,
    timeout: float = 20.0,
) -> bytes:
    """Fetch raw JSON klines (read-only public GET; no credentials)."""
    return fetch_klines_page(instrument, interval, limit=limit, timeout=timeout)


_INTERVAL_MS = {"1m": 60_000}


def fetch_bars_range(
    instrument: str,
    interval: str,
    start: datetime,
    end: datetime,
    *,
    page_limit: int = 1000,
    page_fetcher: Callable[..., bytes] = fetch_klines_page,
    sleep: Callable[[float], None] = time.sleep,
    delay_seconds: float = 0.25,
    max_pages: int = 10_000,
) -> list[Bar]:
    """Fetch [start, end) closed bars by cursor pagination.

    The cursor advances to last_open + interval each page; pages are
    merged and deduplicated by timestamp and sorted. Raises RuntimeError
    if the endpoint stops advancing (protects against silent truncation
    or an infinite loop). Downstream validation remains responsible for
    gap/outlier reporting.
    """
    if interval not in _INTERVAL_MS:
        raise ValueError(f"unsupported interval {interval!r}; supported: {list(_INTERVAL_MS)}")
    if not start < end:
        raise ValueError("require start < end")
    step_ms = _INTERVAL_MS[interval]
    by_ts: dict[datetime, Bar] = {}
    cursor_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    for _page in range(max_pages):
        payload = page_fetcher(
            instrument,
            interval,
            limit=page_limit,
            start_time_ms=cursor_ms,
            end_time_ms=end_ms,
        )
        bars = parse_klines(payload, instrument)
        bars = [b for b in bars if start <= b.ts < end]
        if not bars:
            break
        for bar in bars:
            by_ts[bar.ts] = bar
        last_ms = int(bars[-1].ts.timestamp() * 1000)
        next_cursor = last_ms + step_ms
        if next_cursor <= cursor_ms:
            raise RuntimeError(f"pagination not advancing at cursor {cursor_ms}")
        cursor_ms = next_cursor
        if last_ms + step_ms >= end_ms:
            break
        sleep(delay_seconds)
    else:
        raise RuntimeError(f"exceeded max_pages={max_pages} during pagination")
    return [by_ts[ts] for ts in sorted(by_ts)]
