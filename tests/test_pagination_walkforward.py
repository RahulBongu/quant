"""Pagination + walk-forward fold logic (offline, fake page fetcher)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from quant_lab.backtest.simulator import BASE
from quant_lab.backtest.walkforward import evaluate_walk_forward, rolling_folds
from quant_lab.data.binance_public import fetch_bars_range
from quant_lab.data.live_feed import make_rows
from quant_lab.data.synthetic import synthetic_bars
from quant_lab.strategies.baselines import ema_trend_targets

START = datetime(2024, 1, 1, tzinfo=UTC)


class FakePages:
    """Emulates the klines endpoint: rows filtered by start/end ms."""

    def __init__(self, total_minutes: int, overlap: int = 0) -> None:
        self.rows = make_rows(START, total_minutes)
        self.overlap = overlap
        self.calls: list[tuple[int, int, int]] = []

    def __call__(self, instrument, interval, limit, start_time_ms, end_time_ms):
        self.calls.append((start_time_ms, end_time_ms, limit))
        start_ms = START.timestamp() * 1000
        first = max(0, int((start_time_ms - start_ms) // 60000) - self.overlap)
        rows = [
            r
            for r in self.rows[first : first + limit + self.overlap]
            if int(r[0]) < end_time_ms
        ]
        return json.dumps(rows)


def test_pagination_merges_all_pages():
    fake = FakePages(250)
    bars = fetch_bars_range(
        "BTCUSDT",
        "1m",
        START,
        START + timedelta(minutes=250),
        page_limit=100,
        page_fetcher=fake,
        sleep=lambda s: None,
        delay_seconds=0,
    )
    assert len(bars) == 250
    assert bars[0].ts == START
    assert bars[-1].ts == START + timedelta(minutes=249)
    assert len(fake.calls) == 3  # 100 + 100 + 50


def test_pagination_dedupes_overlapping_pages():
    fake = FakePages(120, overlap=5)
    bars = fetch_bars_range(
        "BTCUSDT",
        "1m",
        START,
        START + timedelta(minutes=120),
        page_limit=50,
        page_fetcher=fake,
        sleep=lambda s: None,
        delay_seconds=0,
    )
    stamps = [b.ts for b in bars]
    assert len(stamps) == 120
    assert stamps == sorted(set(stamps))


def test_pagination_stops_at_end_and_empty_page():
    fake = FakePages(90)
    bars = fetch_bars_range(
        "BTCUSDT",
        "1m",
        START,
        START + timedelta(minutes=90),
        page_limit=100,
        page_fetcher=fake,
        sleep=lambda s: None,
        delay_seconds=0,
    )
    assert len(bars) == 90
    assert len(fake.calls) == 1


def test_pagination_non_advancing_endpoint_raises():
    rows = make_rows(START + timedelta(minutes=500), 10)

    def stuck(instrument, interval, limit, start_time_ms, end_time_ms):
        return json.dumps(rows[:limit])  # always the same first page

    with pytest.raises(RuntimeError, match="not advancing"):
        fetch_bars_range(
            "BTCUSDT",
            "1m",
            START + timedelta(minutes=500),
            START + timedelta(minutes=600),
            page_limit=5,
            page_fetcher=stuck,
            sleep=lambda s: None,
            delay_seconds=0,
        )


def test_pagination_rejects_bad_range_and_interval():
    fake = FakePages(10)
    with pytest.raises(ValueError):
        fetch_bars_range(
            "BTCUSDT", "1m", START, START, page_fetcher=fake, sleep=lambda s: None
        )
    with pytest.raises(ValueError):
        fetch_bars_range(
            "BTCUSDT",
            "5m",
            START,
            START + timedelta(minutes=10),
            page_fetcher=fake,
            sleep=lambda s: None,
        )


def test_rolling_folds_math():
    folds = rolling_folds(100, train_size=40, test_size=10, step=10)
    assert [f.test_start for f in folds] == [40, 50, 60, 70, 80, 90]
    assert all(f.train_start == 0 and f.train_end == f.test_start for f in folds)
    assert all(f.test_end - f.test_start == 10 for f in folds)


def test_rolling_folds_rejects_impossible_windows():
    with pytest.raises(ValueError):
        rolling_folds(50, train_size=40, test_size=20, step=5)
    with pytest.raises(ValueError):
        rolling_folds(100, train_size=0, test_size=10, step=10)


def test_evaluate_walk_forward_respects_holdout_and_serializes():
    bars = synthetic_bars(600, seed=7)
    result = evaluate_walk_forward(
        bars,
        {"ema_trend": ema_trend_targets},
        [BASE],
        train_size=200,
        test_size=100,
        step=100,
        holdout_bars=100,
    )
    assert result["holdout_evaluated"] is False
    assert result["holdout_bars"] == 100
    agg = result["results"]["ema_trend"]["base"]
    assert agg["folds"] == 3  # tests at 200..300, 300..400, 400..500
    detail = agg["fold_detail"]
    assert detail[-1]["test_end_ts"] <= bars[499].ts.isoformat()
    json.dumps(result)  # JSON-ready (money as strings)
