"""Aggregation semantics + turnover-reduced v2 baselines (offline)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.data.aggregation import (
    aggregate_bars,
    bars_per_day,
    funding_interval_bars,
    iter_completed_buckets,
)
from quant_lab.data.models import Bar
from quant_lab.data.synthetic import synthetic_bars
from quant_lab.strategies.baselines import (
    breakout_targets,
    breakout_v2_targets,
    ema_trend_targets,
    ema_trend_v2_targets,
    mean_reversion_targets,
    mean_reversion_v2_targets,
    v2_specs,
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


def unit_turnover(targets: list[int]) -> int:
    return sum(abs(b - a) for a, b in zip(targets, targets[1:], strict=False))


def test_aggregate_ohlcv_correct():
    bars = [bar(i, 100 + i) for i in range(15)]
    out = aggregate_bars(bars, 1, 5)
    assert len(out) == 3
    first = out[0]
    assert first.ts == START
    assert first.open == Decimal("100")
    assert first.close == Decimal("104")
    assert first.high == Decimal("105")  # close 104 + 1
    assert first.low == Decimal("99")  # close 100 - 1
    assert first.volume == Decimal("50")
    assert out[1].ts == START + timedelta(minutes=5)


def test_aggregate_drops_incomplete_and_gapped_buckets():
    bars = [bar(i, 100 + i) for i in range(10) if i != 7]  # gap in 2nd bucket
    out = aggregate_bars(bars, 1, 5)
    assert [b.ts for b in out] == [START]  # only the complete first bucket
    tail = [bar(i, 100 + i) for i in range(12)]  # trailing partial bucket
    assert len(aggregate_bars(tail, 1, 5)) == 2


def test_aggregate_identity_and_validation():
    bars = [bar(i, 100) for i in range(3)]
    assert aggregate_bars(bars, 1, 1) == bars
    with pytest.raises(ValueError):
        aggregate_bars(bars, 5, 1)
    with pytest.raises(ValueError):
        funding_interval_bars(7)  # funding cadence must divide the 8h cycle
    assert funding_interval_bars(1) == 480
    assert funding_interval_bars(5) == 96
    assert funding_interval_bars(15) == 32
    assert funding_interval_bars(60) == 8
    assert bars_per_day(60) == 24


def test_aggregate_rejects_mixed_instruments():
    bars = [bar(0, 100), bar(1, 100)]
    bars[1] = Bar(
        ts=bars[1].ts,
        open=bars[1].open,
        high=bars[1].high,
        low=bars[1].low,
        close=bars[1].close,
        volume=bars[1].volume,
        instrument="ETHUSDT",
        venue="binance",
    )
    with pytest.raises(ValueError, match="mixed instrument/venue"):
        aggregate_bars(bars + [bar(2, 100), bar(3, 100), bar(4, 100)], 1, 5)


@pytest.mark.parametrize(
    "fn",
    [ema_trend_v2_targets, breakout_v2_targets, mean_reversion_v2_targets],
)
def test_v2_truncation_invariance(fn):
    bars = synthetic_bars(300, seed=11)
    full = fn(bars)
    for k in (50, 137, 299):
        assert fn(bars[:k]) == full[:k]


@pytest.mark.parametrize(
    "v1,v2",
    [
        (ema_trend_targets, ema_trend_v2_targets),
        (breakout_targets, breakout_v2_targets),
        (mean_reversion_targets, mean_reversion_v2_targets),
    ],
)
def test_v2_reduces_unit_turnover_on_noisy_series(v1, v2):
    bars = synthetic_bars(2000, seed=3)
    assert unit_turnover(v2(bars)) < unit_turnover(v1(bars))


def test_v2_param_validation():
    bars = synthetic_bars(5, seed=1)
    with pytest.raises(ValueError):
        ema_trend_v2_targets(bars, fast=20, slow=5)
    with pytest.raises(ValueError):
        ema_trend_v2_targets(bars, band_bps=5.0, exit_bps=20.0)
    with pytest.raises(ValueError):
        breakout_v2_targets(bars, margin_bps=-1)
    with pytest.raises(ValueError):
        mean_reversion_v2_targets(bars, entry_z=0.5, exit_z=2.5)


def test_v2_specs_complete_and_distinct():
    specs = v2_specs()
    assert set(specs) == {"ema_trend_v2", "breakout_v2", "mean_reversion_v2"}
    for spec in specs.values():
        assert spec.thesis and spec.entry_rule and spec.exit_rule
        assert len(spec.spec_hash) == 16


def test_iter_completed_buckets_emits_only_complete():
    bars = [bar(i, 100 + i) for i in range(12)]
    out = list(iter_completed_buckets(iter(bars), 1, 5))
    assert [b.ts for b in out] == [START, START + timedelta(minutes=5)]  # tail partial dropped
    assert out[0].close == Decimal("104") and out[1].close == Decimal("109")


def test_iter_completed_buckets_drops_gapped_and_partial_first():
    # stream starts mid-bucket (minute 2) because warmup fetch is unaligned
    bars = [bar(i, 100 + i) for i in range(2, 11) if i != 7]  # gap in bucket 1
    out = list(iter_completed_buckets(iter(bars), 1, 5))
    assert out == []  # bucket0 partial (2..4), bucket1 gapped (missing 7), bucket2 partial


def test_iter_completed_buckets_matches_aggregate_bars():
    bars = synthetic_bars(500, seed=5)
    streamed = list(iter_completed_buckets(iter(bars), 1, 15))
    assert streamed == aggregate_bars(bars, 1, 15)
