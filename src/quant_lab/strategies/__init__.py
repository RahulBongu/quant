"""Strategy specs and causal baseline signal functions."""

from quant_lab.strategies.baselines import (
    baseline_specs,
    breakout_targets,
    breakout_v2_targets,
    breakout_v3_targets,
    ema_trend_targets,
    ema_trend_v2_targets,
    make_mean_reversion_v4,
    mean_reversion_targets,
    mean_reversion_v2_targets,
    mean_reversion_v3_targets,
    mean_reversion_v4_targets,
    v2_specs,
    v3_specs,
    v4_specs,
)
from quant_lab.strategies.spec import StrategySpec

__all__ = [
    "StrategySpec",
    "baseline_specs",
    "breakout_targets",
    "breakout_v2_targets",
    "breakout_v3_targets",
    "ema_trend_targets",
    "ema_trend_v2_targets",
    "make_mean_reversion_v4",
    "mean_reversion_targets",
    "mean_reversion_v2_targets",
    "mean_reversion_v3_targets",
    "mean_reversion_v4_targets",
    "v2_specs",
    "v3_specs",
    "v4_specs",
]
