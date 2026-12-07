"""Bounded public-feed polling bar source (Phase 6 paper runtime).

Polls the public Binance klines endpoint (read-only, no credentials, no
orders), emits ONLY closed bars (never the in-progress candle),
deduplicates by timestamp, and raises FeedIntegrityError on gaps or
staleness so the paper runtime stops opening new risk instead of trading
on uncertain state (execution flowchart: "fail / stale / uncertain").
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from quant_lab.data.binance_public import (
    fetch_bars_range,
    fetch_klines,
    fetch_klines_page,
    parse_klines,
)
from quant_lab.data.models import Bar

_INTERVALS = {"1m": timedelta(minutes=1)}


class FeedIntegrityError(RuntimeError):
    """Gap, stale feed or malformed payload: stop new risk."""


@dataclass
class PollingFeedConfig:
    instrument: str = "BTCUSDT"
    interval: str = "1m"
    poll_seconds: float = 60.0
    max_polls: int = 60
    warmup_bars: int = 300
    max_idle_polls: int = 5
    max_fetch_retries: int = 3

    def __post_init__(self) -> None:
        if self.interval not in _INTERVALS:
            supported = list(_INTERVALS)
            raise ValueError(f"unsupported interval {self.interval!r}; supported: {supported}")
        if self.poll_seconds <= 0 or self.max_polls < 0 or self.warmup_bars < 0:
            raise ValueError("poll_seconds must be > 0 and counts >= 0")
        if self.max_fetch_retries < 0:
            raise ValueError("max_fetch_retries must be >= 0")


@dataclass
class PollingBarSource:
    """Yields closed bars: warmup history once, then new bars per poll.

    Injected `fetcher`/`sleep`/`now` keep tests deterministic and offline.
    `poll_latencies` records fetch wall-times for p50/p95/p99 reporting.
    """

    config: PollingFeedConfig = field(default_factory=PollingFeedConfig)
    fetcher: Callable[..., bytes] = fetch_klines
    page_fetcher: Callable[..., bytes] = fetch_klines_page
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    poll_latencies: list[float] = field(default_factory=list)
    incidents: list[str] = field(default_factory=list)

    @property
    def interval(self) -> timedelta:
        return _INTERVALS[self.config.interval]

    def _closed(self, bars: list[Bar]) -> list[Bar]:
        cutoff = self.now()
        return [b for b in bars if b.ts + self.interval <= cutoff]

    def _fetch(self, limit: int) -> list[Bar]:
        started = time.perf_counter()
        if limit > 1000:
            # Single klines calls cap at 1000 rows; paginate the warmup.
            end = self.now()
            start = end - self.interval * (limit + 2)
            bars = fetch_bars_range(
                self.config.instrument,
                self.config.interval,
                start,
                end,
                page_limit=1000,
                page_fetcher=self.page_fetcher,
            )
            self.poll_latencies.append(time.perf_counter() - started)
            return self._closed(bars)
        payload = self.fetcher(
            instrument=self.config.instrument, interval=self.config.interval, limit=limit
        )
        self.poll_latencies.append(time.perf_counter() - started)
        try:
            parsed = parse_klines(payload, self.config.instrument)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise FeedIntegrityError(f"malformed feed payload: {exc}") from exc
        return self._closed(parsed)

    def _fetch_poll(self, limit: int) -> list[Bar]:
        """Poll fetch with bounded retries on transient network failures.

        Each failure is logged as an incident; after max_fetch_retries the
        feed is declared unreachable (FeedIntegrityError) so the runtime
        stops opening risk — fail-closed, never blind.
        """
        attempts = 1 + self.config.max_fetch_retries
        for attempt in range(attempts):
            try:
                return self._fetch(limit)
            except OSError as exc:
                if attempt == attempts - 1:
                    msg = f"feed unreachable after {attempts} attempts: {exc}"
                    self.incidents.append(msg)
                    raise FeedIntegrityError(msg) from exc
                self.incidents.append(f"poll fetch failed (attempt {attempt + 1}): {exc}")
                self.sleep(min(30.0, 5.0 * (attempt + 1)))
        raise AssertionError("unreachable")  # pragma: no cover

    def __iter__(self) -> Iterator[Bar]:
        cfg = self.config
        # Always anchor on at least the newest closed bar (warmup 0 is legal).
        keep = max(cfg.warmup_bars, 1)
        history = self._fetch(keep + 1)[-keep:]
        if not history:
            raise FeedIntegrityError("no closed bars available from public feed")
        yield from history
        last_ts = history[-1].ts
        # Ask for enough bars per poll that a slow poll is not mistaken for a gap.
        interval_seconds = self.interval.total_seconds()
        fresh_limit = max(3, int(cfg.poll_seconds // interval_seconds) + 2)
        idle = 0
        for _poll in range(cfg.max_polls):
            self.sleep(cfg.poll_seconds)
            fresh = self._fetch_poll(fresh_limit)
            new = [b for b in fresh if b.ts > last_ts]
            if not new:
                idle += 1
                if idle > cfg.max_idle_polls:
                    msg = f"stale feed: no new closed bar for {idle} polls"
                    self.incidents.append(msg)
                    raise FeedIntegrityError(msg)
                continue
            idle = 0
            for bar in new:
                if bar.ts - last_ts > self.interval:
                    msg = f"gap in feed: {last_ts.isoformat()} -> {bar.ts.isoformat()}"
                    self.incidents.append(msg)
                    raise FeedIntegrityError(msg)
                last_ts = bar.ts
                yield bar


def make_rows(start: datetime, count: int, base: float = 100.0) -> list[list]:
    """Binance kline rows for tests/fixtures (not market data)."""
    rows: list[list] = []
    for i in range(count):
        ts = int((start + timedelta(minutes=i)).timestamp() * 1000)
        price = base + i
        rows.append([ts, str(price), str(price + 1), str(price - 1), str(price), "10", ts + 59_999])
    return rows
