"""v3 regime-filtered variants: causality, gates, validation (offline)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.data.models import Bar
from quant_lab.data.synthetic import synthetic_bars
from quant_lab.strategies.baselines import (
    breakout_v2_targets,
    breakout_v3_targets,
    mean_reversion_v2_targets,
    mean_reversion_v3_targets,
    v3_specs,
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


@pytest.mark.parametrize("fn", [mean_reversion_v3_targets, breakout_v3_targets])
def test_v3_truncation_invariance(fn):
    bars = synthetic_bars(400, seed=13)
    full = fn(bars)
    for k in (60, 150, 399):
        assert fn(bars[:k]) == full[:k]


def test_mrv3_blocks_long_in_strong_downtrend():
    # Steady decline 200 -> ~125, then a sharp extra drop on the last bar:
    # v2 takes the z-score long; v3's trend gate must refuse it.
    closes = [200 - 0.5 * i for i in range(150)] + [100.0]
    bars = [bar(i, c) for i, c in enumerate(closes)]
    assert mean_reversion_v2_targets(bars)[-1] == 1
    assert mean_reversion_v3_targets(bars)[-1] == 0


def test_mrv3_allows_long_outside_downtrend():
    # Flat regime around 100 with one sharp dip at the end: gate is open.
    closes = [100.0] * 150 + [90.0]
    bars = [bar(i, c) for i, c in enumerate(closes)]
    assert mean_reversion_v3_targets(bars)[-1] == 0  # zero window vol -> no z signal
    noisy = synthetic_bars(400, seed=4)
    assert 1 in mean_reversion_v3_targets(noisy)  # entries do happen in-range


def test_v3_turnover_not_above_v2_on_noisy_series():
    bars = synthetic_bars(3000, seed=9)
    assert unit_turnover(mean_reversion_v3_targets(bars)) <= unit_turnover(
        mean_reversion_v2_targets(bars)
    )
    assert unit_turnover(breakout_v3_targets(bars)) <= unit_turnover(
        breakout_v2_targets(bars)
    )


def test_v3_param_validation():
    bars = synthetic_bars(5, seed=1)
    with pytest.raises(ValueError):
        mean_reversion_v3_targets(bars, regime_lookback=1)
    with pytest.raises(ValueError):
        mean_reversion_v3_targets(bars, trend_tolerance=-0.1)
    with pytest.raises(ValueError):
        breakout_v3_targets(bars, vol_short=100, vol_long=20)
    with pytest.raises(ValueError):
        breakout_v3_targets(bars, vol_ratio=0)


def test_v3_specs_complete():
    specs = v3_specs()
    assert set(specs) == {"mean_reversion_v3", "breakout_v3"}
    for spec in specs.values():
        assert spec.thesis and spec.entry_rule and spec.exit_rule
        assert len(spec.spec_hash) == 16
