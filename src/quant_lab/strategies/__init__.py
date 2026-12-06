"""Strategy specs and causal baseline signal functions."""

from quant_lab.strategies.baselines import (
    baseline_specs,
    breakout_targets,
    ema_trend_targets,
    mean_reversion_targets,
)
from quant_lab.strategies.spec import StrategySpec

__all__ = [
    "StrategySpec",
    "baseline_specs",
    "breakout_targets",
    "ema_trend_targets",
    "mean_reversion_targets",
]
