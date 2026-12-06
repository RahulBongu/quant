"""Phase 2: causal baselines, no look-ahead (truncation invariance)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.data.models import Bar
from quant_lab.strategies.baselines import (
    baseline_specs,
    breakout_targets,
    ema_trend_targets,
    mean_reversion_targets,
)


def make_bars(closes):
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    bars = []
    for i, c in enumerate(closes):
        bars.append(
            Bar(
                ts=t0 + timedelta(minutes=i),
                open=Decimal(str(c)),
                high=Decimal(str(c)),
                low=Decimal(str(c)),
                close=Decimal(str(c)),
                volume=Decimal("10"),
            )
        )
    return bars


def test_ema_trend_warmup_and_direction():
    rising = make_bars([100 + i for i in range(60)])
    targets = ema_trend_targets(rising, fast=5, slow=20)
    assert targets[:19] == [0] * 19  # warm-up flat (no look-ahead invention)
    assert targets[-1] == 1


def test_breakout_prior_window_only():
    closes = [10] * 20 + [11]
    targets = breakout_targets(make_bars(closes), lookback=20)
    assert targets[-1] == 1
    assert targets[19] == 0


def test_mean_reversion_extreme_drop_goes_long():
    closes = [99, 101] * 15 + [80]  # window has variance; drop is ~20 sigma
    targets = mean_reversion_targets(make_bars(closes), lookback=20, entry_z=2.0)
    assert targets[-1] == 1


def test_no_lookahead_truncation_invariance():
    closes = [100 + (i % 7) for i in range(80)]
    bars = make_bars(closes)
    strategies = [
        lambda b: ema_trend_targets(b, fast=3, slow=10),
        lambda b: breakout_targets(b, lookback=10),
        lambda b: mean_reversion_targets(b, lookback=10, entry_z=1.0),
    ]
    for fn in strategies:
        full = fn(bars)
        for k in (5, 25, 60):
            assert fn(bars[:k]) == full[:k]


def test_empty_and_invalid_params():
    assert ema_trend_targets([]) == []
    with pytest.raises(ValueError):
        breakout_targets([], lookback=0)
    with pytest.raises(ValueError):
        mean_reversion_targets([], lookback=1)


def test_baseline_specs_complete():
    specs = baseline_specs()
    assert set(specs) == {"ema_trend", "breakout", "mean_reversion"}
    for spec in specs.values():
        assert spec.thesis and spec.entry_rule and spec.exit_rule
        assert spec.failure_modes
        assert len(spec.spec_hash) == 16
