"""Funding-rate plumbing + MRv4 funding gate (offline fakes)."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.data.funding import (
    fetch_funding_range,
    load_funding,
    parse_funding,
)
from quant_lab.data.models import Bar
from quant_lab.data.synthetic import synthetic_bars
from quant_lab.strategies.baselines import (
    make_mean_reversion_v4,
    mean_reversion_v3_targets,
    mean_reversion_v4_targets,
    v4_specs,
)

START = datetime(2024, 1, 1, tzinfo=UTC)


def bar(minute: int, close: float) -> Bar:
    return Bar(
        ts=START + timedelta(minutes=minute),
        open=Decimal(str(close)),
        high=Decimal(str(close + 1)),
        low=Decimal(str(close - 1)),
        close=Decimal(str(close)),
        volume=Decimal("10"),
        instrument="BTCUSDT",
        venue="binance",
    )


class FakeFundingPages:
    """8h funding records; pages respect start/end ms, unordered output."""

    def __init__(self, days: int = 3) -> None:
        self.rows = []
        t = START
        for _i in range(days * 3):
            self.rows.append(
                {"fundingTime": int(t.timestamp() * 1000), "fundingRate": "0.0001"}
            )
            t += timedelta(hours=8)

    def __call__(self, symbol, limit, start_time_ms, end_time_ms):
        rows = [
            r for r in self.rows if start_time_ms <= r["fundingTime"] < end_time_ms
        ]
        return json.dumps(rows[:limit])  # oldest-first pages from startTime


def test_funding_pagination_merges_and_sorts():
    fake = FakeFundingPages(days=3)  # 9 records
    rows = fetch_funding_range(
        "BTCUSDT",
        START,
        START + timedelta(days=3),
        page_limit=4,
        page_fetcher=fake,
        sleep=lambda s: None,
        delay_seconds=0,
    )
    assert len(rows) == 9
    times = [t for t, _ in rows]
    assert times == sorted(set(times))
    assert all(rate == 0.0001 for _, rate in rows)


def test_parse_funding_sorts_unordered():
    payload = json.dumps(
        [
            {
                "fundingTime": int((START + timedelta(hours=8)).timestamp() * 1000),
                "fundingRate": "0.001",
            },
            {"fundingTime": int(START.timestamp() * 1000), "fundingRate": "-0.0005"},
        ]
    )
    rows = parse_funding(payload)
    assert rows[0][0] == START and rows[0][1] == -0.0005


def alternating_bars(n: int = 151, last: float = 97.0) -> list[Bar]:
    closes = [100.0 if i % 2 == 0 else 101.0 for i in range(n - 1)] + [last]
    return [bar(i, c) for i, c in enumerate(closes)]


def test_funding_gate_blocks_long_when_funding_positive():
    bars = alternating_bars()
    times = [START]
    # trend gate opened wide (10%) so only the funding gate can block
    v3 = mean_reversion_v3_targets(bars, trend_tolerance=0.10)[-1]
    assert v3 == 1  # z-entry exists without funding gate
    blocked = mean_reversion_v4_targets(
        bars, times, [0.001], trend_tolerance=0.10
    )[-1]
    allowed = mean_reversion_v4_targets(
        bars, times, [-0.001], trend_tolerance=0.10
    )[-1]
    none_yet = mean_reversion_v4_targets(
        bars, [START + timedelta(days=30)], [-0.001], trend_tolerance=0.10
    )[-1]
    assert blocked == 0  # longs crowded -> skip
    assert allowed == 1
    assert none_yet == 0  # no funding known yet -> no entries


def test_v4_truncation_invariance_and_factory():
    bars = synthetic_bars(400, seed=17)
    times = [bars[0].ts + timedelta(hours=8 * k) for k in range(60)]
    rates = [0.0001 if k % 2 else -0.0001 for k in range(60)]
    fn = make_mean_reversion_v4(times, rates)
    full = fn(bars)
    for k in (80, 200, 399):
        assert fn(bars[:k]) == full[:k]


def test_v4_validation_and_specs():
    bars = synthetic_bars(5, seed=1)
    with pytest.raises(ValueError):
        mean_reversion_v4_targets(bars, [START], [0.0, 0.1])
    specs = v4_specs()
    assert set(specs) == {"mean_reversion_v4"}
    assert specs["mean_reversion_v4"].params["funding_sign"] == 0.0
    assert len(specs["mean_reversion_v4"].spec_hash) == 16


def test_load_funding_roundtrip(tmp_path):
    rows = [
        {"funding_time": START.isoformat(), "funding_rate": "0.0001"},
        {"funding_time": (START + timedelta(hours=8)).isoformat(), "funding_rate": "-0.0002"},
    ]
    path = tmp_path / "funding.json"
    path.write_text(json.dumps(rows))
    times, rates = load_funding(path)
    assert times[0] == START and rates == [0.0001, -0.0002]
