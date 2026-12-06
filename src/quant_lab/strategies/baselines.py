"""Baseline strategies as pure causal functions (Phase 2).

Each function maps bars -> target positions (-1 short, 0 flat, +1 long),
one per bar. Causal rule: target[i] depends only on bars[0..i]. The
simulator executes a *change* in target at the next bar, so same-bar
look-ahead is impossible by construction. Baselines are research
comparators, not assumed-profitable strategies.
"""

from __future__ import annotations

import math

from quant_lab.data.models import Bar
from quant_lab.strategies.spec import StrategySpec


def _closes(bars: list[Bar]) -> list[float]:
    return [b.close_float for b in bars]


def ema_series(values: list[float], period: int) -> list[float | None]:
    if period < 1:
        raise ValueError("period must be >= 1")
    k = 2.0 / (period + 1)
    out: list[float | None] = []
    ema: float | None = None
    for v in values:
        ema = v if ema is None else v * k + ema * (1 - k)
        out.append(ema)
    return out


def ema_trend_targets(bars: list[Bar], fast: int = 5, slow: int = 20) -> list[int]:
    """Long when fast EMA >= slow EMA, short when below; flat until warm."""
    closes = _closes(bars)
    fast_ema = ema_series(closes, fast)
    slow_ema = ema_series(closes, slow)
    targets: list[int] = []
    for f, s in zip(fast_ema, slow_ema, strict=True):
        if f is None or s is None or len(targets) < slow - 1:
            targets.append(0)
        else:
            targets.append(1 if f >= s else -1)
    return targets


def breakout_targets(bars: list[Bar], lookback: int = 20) -> list[int]:
    """Long on close above prior-lookback max, short below prior min.

    The reference window excludes the current bar (prior bars only).
    """
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    closes = _closes(bars)
    targets: list[int] = []
    current = 0
    for i, close in enumerate(closes):
        if i >= lookback:
            window = closes[i - lookback : i]
            if close > max(window):
                current = 1
            elif close < min(window):
                current = -1
        targets.append(current)
    return targets


def mean_reversion_targets(bars: list[Bar], lookback: int = 20, entry_z: float = 2.0) -> list[int]:
    """Long when z (vs prior window) <= -entry_z, short when >= +entry_z."""
    if lookback < 2:
        raise ValueError("lookback must be >= 2")
    closes = _closes(bars)
    targets: list[int] = []
    current = 0
    for i, close in enumerate(closes):
        if i >= lookback:
            window = closes[i - lookback : i]
            mean = sum(window) / len(window)
            var = sum((x - mean) ** 2 for x in window) / len(window)
            std = math.sqrt(var)
            if std > 0:
                z = (close - mean) / std
                if z <= -entry_z:
                    current = 1
                elif z >= entry_z:
                    current = -1
                elif abs(z) < 0.5:
                    current = 0
        targets.append(current)
    return targets


def baseline_specs() -> dict[str, StrategySpec]:
    return {
        "ema_trend": StrategySpec(
            name="ema_trend",
            version="0.1.0",
            thesis="Persistent intraday trends continue between bar and swing horizons.",
            inputs=("close",),
            entry_rule="fast EMA crosses/holds above slow EMA -> long; below -> short",
            exit_rule="target flips when EMA ordering flips",
            sizing_interface="target position in {-1,0,+1} units of base quantity",
            expected_holding_period="intraday, bars to hours",
            failure_modes=("whipsaw in range-bound regimes", "cost drag at high turnover"),
            params={"fast": 5, "slow": 20},
        ),
        "breakout": StrategySpec(
            name="breakout",
            version="0.1.0",
            thesis="Closes beyond the prior range mark accepted new prices.",
            inputs=("close",),
            entry_rule="close > prior lookback max -> long; < prior min -> short",
            exit_rule="opposite breakout flips target",
            sizing_interface="target position in {-1,0,+1} units of base quantity",
            expected_holding_period="intraday to swing",
            failure_modes=("false breakouts", "late entry after gap moves"),
            params={"lookback": 20},
        ),
        "mean_reversion": StrategySpec(
            name="mean_reversion",
            version="0.1.0",
            thesis="Extreme short-horizon dislocations vs rolling mean tend to revert.",
            inputs=("close",),
            entry_rule="z <= -2 vs prior window -> long; z >= +2 -> short",
            exit_rule="|z| < 0.5 -> flat",
            sizing_interface="target position in {-1,0,+1} units of base quantity",
            expected_holding_period="minutes to hours",
            failure_modes=("trend days", "news-driven permanent repricing"),
            params={"lookback": 20, "entry_z": 2.0},
        ),
    }
