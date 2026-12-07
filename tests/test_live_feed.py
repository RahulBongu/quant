"""Phase 6 live-shaped feed: polling source semantics + online targets."""

import json
import urllib.error
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.data.binance_public import parse_klines
from quant_lab.data.live_feed import (
    FeedIntegrityError,
    PollingBarSource,
    PollingFeedConfig,
    make_rows,
)
from quant_lab.monitoring.paper import (
    OnlineTargetFeed,
    PaperRuntime,
    ReplaySource,
    tee_into,
)
from quant_lab.risk.gateway import RiskConfig

START = datetime(2024, 1, 1, tzinfo=UTC)


class FakeExchange:
    """Deterministic stand-in for the public klines endpoint.

    Like the real endpoint, the newest row is the in-progress candle; the
    source must never emit it. `drop_minutes` omits a bar by minute index
    to simulate an exchange-side gap.
    """

    def __init__(self, now_minutes: int = 6, drop_minutes: tuple[int, ...] = ()) -> None:
        self.now = START + timedelta(minutes=now_minutes)
        self.drop_minutes = set(drop_minutes)
        self.calls: list[int] = []
        self.in_progress_seen = 0

    def fetcher(self, instrument: str, interval: str, limit: int, timeout: float = 20) -> bytes:
        self.calls.append(limit)
        elapsed = int((self.now - START) / timedelta(minutes=1))
        rows = make_rows(START, elapsed + 1)
        rows = [row for i, row in enumerate(rows) if i not in self.drop_minutes]
        if rows and rows[-1][6] > int(self.now.timestamp() * 1000):
            self.in_progress_seen += 1
        return json.dumps(rows[-limit:])

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def source(exchange: FakeExchange, **over) -> PollingBarSource:
    cfg = dict(instrument="BTCUSDT", poll_seconds=60, max_polls=3, warmup_bars=4, max_idle_polls=2)
    cfg.update(over)
    return PollingBarSource(
        config=PollingFeedConfig(**cfg),
        fetcher=exchange.fetcher,
        sleep=exchange.sleep,
        now=lambda: exchange.now,
    )


def minutes(bars) -> list[int]:
    return [int((b.ts - START) / timedelta(minutes=1)) for b in bars]


def test_warmup_then_only_new_closed_bars():
    ex = FakeExchange(now_minutes=6)
    bars = list(source(ex, max_polls=2))
    assert minutes(bars) == [2, 3, 4, 5, 6, 7]
    assert ex.calls == [5, 3, 3]  # warmup+1, then one poll window each
    assert ex.in_progress_seen == 3  # every fetch also returned the open candle


def test_in_progress_candle_never_emitted():
    ex = FakeExchange(now_minutes=6)
    bars = list(source(ex, warmup_bars=2, max_polls=1))
    assert ex.in_progress_seen >= 1  # fixture did expose an open candle
    assert all(bar.ts + timedelta(minutes=1) <= ex.now for bar in bars)

    raw = parse_klines(ex.fetcher("BTCUSDT", "1m", 5), "BTCUSDT")
    assert raw[-1].ts == ex.now  # newest row is the still-open candle
    src = source(ex, max_polls=0)
    assert src._closed(raw)[-1].ts == ex.now - timedelta(minutes=1)


def test_dedupe_when_polling_faster_than_interval():
    ex = FakeExchange(now_minutes=6)
    bars = list(source(ex, poll_seconds=20, max_polls=6, warmup_bars=2))
    stamps = minutes(bars)
    assert stamps == sorted(set(stamps))  # strictly increasing, no repeats


def test_stale_feed_raises():
    ex = FakeExchange(now_minutes=6)
    ex.sleep = lambda seconds: None  # clock frozen -> no new closed bars
    src = source(ex, max_polls=10, warmup_bars=2, max_idle_polls=2)
    with pytest.raises(FeedIntegrityError, match="stale"):
        list(src)
    assert src.incidents


def test_gap_raises():
    ex = FakeExchange(now_minutes=6, drop_minutes=(5,))
    with pytest.raises(FeedIntegrityError, match="gap"):
        list(source(ex, max_polls=3, warmup_bars=2))


def test_zero_warmup_still_anchors_on_last_closed_bar():
    ex = FakeExchange(now_minutes=6)
    bars = list(source(ex, warmup_bars=0, max_polls=0))
    assert minutes(bars) == [5]


def test_malformed_payload_raises_feed_integrity_error():
    ex = FakeExchange(now_minutes=6)
    ex.fetcher = lambda **kwargs: b"not json"
    src = source(ex, max_polls=0)
    with pytest.raises(FeedIntegrityError, match="malformed"):
        list(src)


def test_large_warmup_uses_paginated_fetch():
    total = 2000
    rows_all = make_rows(START, total + 1)  # newest row = in-progress candle

    def page_fetcher(instrument, interval, limit, start_time_ms, end_time_ms):
        rows = [r for r in rows_all if start_time_ms <= int(r[0]) < end_time_ms]
        return json.dumps(rows[:limit])

    now = START + timedelta(minutes=total)
    src = PollingBarSource(
        config=PollingFeedConfig(
            instrument="BTCUSDT", poll_seconds=60, max_polls=0, warmup_bars=1200
        ),
        page_fetcher=page_fetcher,
        sleep=lambda s: None,
        now=lambda: now,
    )
    bars = list(src)
    assert len(bars) == 1200
    stamps = [b.ts for b in bars]
    assert stamps == sorted(set(stamps))
    assert stamps[-1] == now - timedelta(minutes=1)  # in-progress candle excluded


class FlakyExchange(FakeExchange):
    """Fails poll fetches with URLError a configured number of times."""

    def __init__(self, fail_polls: int, **kw) -> None:
        super().__init__(**kw)
        self.fail_polls = fail_polls
        self.poll_calls = 0
        self.seen = 0

    def fetcher(self, instrument, interval, limit, timeout=20):
        self.seen += 1
        if self.seen > 1 and self.poll_calls < self.fail_polls:
            self.poll_calls += 1
            raise urllib.error.URLError("Temporary failure in name resolution")
        return super().fetcher(instrument, interval, limit, timeout)


def test_transient_poll_failure_retries_and_recovers():
    ex = FlakyExchange(fail_polls=2, now_minutes=6)
    src = source(ex, max_polls=2, warmup_bars=2)
    bars = list(src)  # must not raise
    assert bars
    assert len(src.incidents) == 2
    assert all("poll fetch failed" in msg for msg in src.incidents)


def test_persistent_poll_failure_raises_feed_integrity():
    ex = FlakyExchange(fail_polls=99, now_minutes=6)
    src = source(ex, max_polls=2, warmup_bars=2, max_fetch_retries=2)
    with pytest.raises(FeedIntegrityError, match="unreachable"):
        list(src)
    assert any("unreachable" in msg for msg in src.incidents)


def risk_config():
    return RiskConfig(
        max_order_notional=Decimal("10000"),
        max_gross_notional=Decimal("50000"),
        max_per_instrument_notional=Decimal("20000"),
        max_leverage=Decimal("2"),
        daily_loss_limit=Decimal("1000"),
        max_drawdown=Decimal("2000"),
        allowed_instruments=frozenset({"BTCUSDT"}),
        max_staleness_seconds=300,
        account_equity=Decimal("100000"),
    )


def test_polling_feed_drives_paper_runtime():
    ex = FakeExchange(now_minutes=10)
    src = source(ex, max_polls=4, warmup_bars=4)
    runtime = PaperRuntime(risk_config(), base_quantity=Decimal("0.05"))
    feed = OnlineTargetFeed(4, lambda bars: 1)
    report = runtime.run(tee_into(src, feed), feed, instrument="BTCUSDT")
    assert report.fills >= 1
    assert report.rejected_intents == 0
    assert len(feed.bars) == len(feed.targets)


def test_online_target_feed_warmup_flat_then_signal():
    feed = OnlineTargetFeed(2, lambda bars: 1)
    for i in range(5):
        feed.append(type("B", (), {"ts": START + timedelta(minutes=i)})())
    assert feed.targets == [0, 0, 1, 1, 1]
    assert len(feed) == 5 and feed[2] == 1


def test_replay_source_unchanged():
    bars = []
    from quant_lab.data.synthetic import synthetic_bars

    bars = synthetic_bars(5, seed=1)
    assert list(ReplaySource(bars)) == bars
    with pytest.raises(ConnectionError):
        list(ReplaySource(bars, disconnect_at=1))
