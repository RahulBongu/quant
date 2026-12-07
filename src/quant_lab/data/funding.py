"""Binance USD-M perpetual funding-rate history (public, no keys).

Funding is paid every 8h; each record carries fundingTime (ms) and
fundingRate (fraction, e.g. 0.0001 = 0.01%). Fetching paginates by a
startTime cursor; pages merge/dedupe/sort regardless of endpoint order.
This is market *positioning* data — information the price-only baselines
never saw.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

FUNDING_URL = "https://fapi.binance.com/fapi/v1/fundingRate"


def parse_funding(payload: bytes | str) -> list[tuple[datetime, float]]:
    """Parse funding-rate rows into sorted (time, rate) pairs."""
    rows = json.loads(payload) if isinstance(payload, (bytes, str)) else payload
    out: list[tuple[datetime, float]] = []
    for row in rows:
        ts = datetime.fromtimestamp(int(row["fundingTime"]) / 1000, tz=UTC)
        out.append((ts, float(row["fundingRate"])))
    return sorted(out)


def fetch_funding_page(
    symbol: str = "BTCUSDT",
    limit: int = 1000,
    start_time_ms: int | None = None,
    end_time_ms: int | None = None,
    timeout: float = 20.0,
) -> bytes:
    """One public funding-history page (read-only GET; no credentials)."""
    params = {"symbol": symbol, "limit": limit}
    if start_time_ms is not None:
        params["startTime"] = start_time_ms
    if end_time_ms is not None:
        params["endTime"] = end_time_ms
    url = f"{FUNDING_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "quant-lab/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed public URL)
        return resp.read()


def fetch_funding_range(
    symbol: str,
    start: datetime,
    end: datetime,
    *,
    page_limit: int = 1000,
    page_fetcher: Callable[..., bytes] = fetch_funding_page,
    sleep: Callable[[float], None] = time.sleep,
    delay_seconds: float = 0.25,
    max_pages: int = 10_000,
) -> list[tuple[datetime, float]]:
    """Fetch funding records in [start, end) via cursor pagination.

    Assumes pages return oldest-first from startTime (klines-style);
    records are merged/deduped/sorted regardless of within-page order.
    """
    if not start < end:
        raise ValueError("require start < end")
    by_time: dict[datetime, float] = {}
    cursor_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    for _page in range(max_pages):
        payload = page_fetcher(
            symbol, limit=page_limit, start_time_ms=cursor_ms, end_time_ms=end_ms
        )
        records = [(t, r) for t, r in parse_funding(payload) if start <= t < end]
        if not records:
            break
        for ts, rate in records:
            by_time[ts] = rate
        last_ms = int(max(by_time).timestamp() * 1000)
        next_cursor = last_ms + 1
        if next_cursor <= cursor_ms:
            raise RuntimeError(f"funding pagination not advancing at cursor {cursor_ms}")
        cursor_ms = next_cursor
        if last_ms >= end_ms:
            break
        sleep(delay_seconds)
    else:
        raise RuntimeError(f"exceeded max_pages={max_pages} during funding pagination")
    return sorted(by_time.items())


def funding_to_records(rows: list[tuple[datetime, float]]) -> list[dict]:
    return [
        {"funding_time": ts.isoformat(), "funding_rate": repr(rate)} for ts, rate in rows
    ]


def load_funding(path: Path) -> tuple[list[datetime], list[float]]:
    """Load a processed funding JSON written by fetch_funding_history."""
    raw = json.loads(path.read_text())
    times = [datetime.fromisoformat(r["funding_time"]) for r in raw]
    rates = [float(r["funding_rate"]) for r in raw]
    order = sorted(range(len(times)), key=lambda i: times[i])
    return [times[i] for i in order], [rates[i] for i in order]
