"""Baseline strategies as pure causal functions (Phase 2).

Each function maps bars -> target positions (-1 short, 0 flat, +1 long),
one per bar. Causal rule: target[i] depends only on bars[0..i]. The
simulator executes a *change* in target at the next bar, so same-bar
look-ahead is impossible by construction. Baselines are research
comparators, not assumed-profitable strategies.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable
from datetime import datetime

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


def ema_trend_v2_targets(
    bars: list[Bar], fast: int = 5, slow: int = 20, band_bps: float = 20.0, exit_bps: float = 10.0
) -> list[int]:
    """Turnover-reduced EMA trend: sticky target inside a dead-band.

    Enter/flip only when the EMA spread exceeds +/-band; go flat when the
    spread shrinks inside +/-exit band; otherwise hold the prior target.
    Cuts the zero-crossing churn that made v1 unprofitable at 1m.
    """
    if fast < 1 or slow <= fast:
        raise ValueError("require 1 <= fast < slow")
    if not (0 <= exit_bps < band_bps):
        raise ValueError("require 0 <= exit_bps < band_bps")
    closes = _closes(bars)
    fast_ema = ema_series(closes, fast)
    slow_ema = ema_series(closes, slow)
    band = band_bps / 10_000
    exit_band = exit_bps / 10_000
    current = 0
    targets: list[int] = []
    for f, s in zip(fast_ema, slow_ema, strict=True):
        if f is not None and s is not None and s > 0:
            rel = (f - s) / s
            if rel > band:
                current = 1
            elif rel < -band:
                current = -1
            elif abs(rel) < exit_band:
                current = 0
        targets.append(current)
    return targets


def breakout_v2_targets(
    bars: list[Bar], lookback: int = 20, margin_bps: float = 10.0
) -> list[int]:
    """Breakout with confirmation margin; exits pass through flat.

    From flat, enter only on a close beyond the prior range by margin.
    From long (short), an opposite breakout exits to flat — never flips
    directly — halving reversal turnover versus v1.
    """
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    if margin_bps < 0:
        raise ValueError("margin_bps must be >= 0")
    margin = margin_bps / 10_000
    closes = _closes(bars)
    current = 0
    targets: list[int] = []
    for i, close in enumerate(closes):
        if i >= lookback:
            window = closes[i - lookback : i]
            up = close > max(window) * (1 + margin)
            down = close < min(window) * (1 - margin)
            if current == 0:
                if up:
                    current = 1
                elif down:
                    current = -1
            elif current == 1 and down:
                current = 0
            elif current == -1 and up:
                current = 0
        targets.append(current)
    return targets


def mean_reversion_v2_targets(
    bars: list[Bar], lookback: int = 20, entry_z: float = 2.5, exit_z: float = 0.5
) -> list[int]:
    """Mean reversion with rarer entries and flat-through exits.

    From flat, enter at |z| >= entry_z (2.5, rarer than v1's 2.0). Long
    exits to flat once z rises above -exit_z; short symmetrically. Never
    flips directly from long to short.
    """
    if lookback < 2:
        raise ValueError("lookback must be >= 2")
    if not (entry_z > exit_z >= 0):
        raise ValueError("require entry_z > exit_z >= 0")
    closes = _closes(bars)
    current = 0
    targets: list[int] = []
    for i, close in enumerate(closes):
        if i >= lookback:
            window = closes[i - lookback : i]
            mean = sum(window) / len(window)
            var = sum((x - mean) ** 2 for x in window) / len(window)
            std = math.sqrt(var)
            if std > 0:
                z = (close - mean) / std
                if current == 0:
                    if z <= -entry_z:
                        current = 1
                    elif z >= entry_z:
                        current = -1
                elif current == 1 and z > -exit_z:
                    current = 0
                elif current == -1 and z < exit_z:
                    current = 0
        targets.append(current)
    return targets


def v2_specs() -> dict[str, StrategySpec]:
    sizing = "target position in {-1,0,+1} units of base quantity"
    return {
        "ema_trend_v2": StrategySpec(
            name="ema_trend_v2",
            version="0.2.0",
            thesis="v1 EMA trend churns at 1m; a dead-band makes flips rare "
            "enough that base costs stop dominating.",
            inputs=("close",),
            entry_rule="EMA spread/slow > +20bps -> long; < -20bps -> short",
            exit_rule="|spread| < 10bps -> flat; otherwise sticky",
            sizing_interface=sizing,
            expected_holding_period="hours to days",
            failure_modes=(
                "band keeps position through genuine reversals",
                "still cost-bound at 1m",
            ),
            params={"fast": 5, "slow": 20, "band_bps": 20.0, "exit_bps": 10.0},
        ),
        "breakout_v2": StrategySpec(
            name="breakout_v2",
            version="0.2.0",
            thesis="Margin-confirmed breakouts with flat-through exits cut "
            "false-breakout churn versus v1.",
            inputs=("close",),
            entry_rule="close beyond prior lookback range by >10bps -> enter",
            exit_rule="opposite breakout -> flat (no direct flip)",
            sizing_interface=sizing,
            expected_holding_period="intraday to swing",
            failure_modes=(
                "margin delays genuine breakouts",
                "range days whipsaw to flat repeatedly",
            ),
            params={"lookback": 20, "margin_bps": 10.0},
        ),
        "mean_reversion_v2": StrategySpec(
            name="mean_reversion_v2",
            version="0.2.0",
            thesis="Rarer |z|>=2.5 entries and flat-through exits reduce "
            "v1's rapid re-entry churn.",
            inputs=("close",),
            entry_rule="z <= -2.5 -> long; z >= +2.5 -> short (vs prior window)",
            exit_rule="long exits when z > -0.5; short when z < +0.5",
            sizing_interface=sizing,
            expected_holding_period="minutes to hours",
            failure_modes=("trend days", "news-driven permanent repricing"),
            params={"lookback": 20, "entry_z": 2.5, "exit_z": 0.5},
        ),
    }


def _pstdev(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((x - mean) ** 2 for x in values) / len(values))


def mean_reversion_v3_targets(
    bars: list[Bar],
    lookback: int = 20,
    entry_z: float = 2.5,
    exit_z: float = 0.5,
    regime_lookback: int = 100,
    trend_tolerance: float = 0.02,
) -> list[int]:
    """MRv2 + regime trend gate on entries (predeclared params).

    Long entries are blocked when price is more than trend_tolerance
    below its regime_lookback SMA (falling-knife protection); short
    entries symmetric. Exits remain z-based as in v2. No entries until
    the regime window is warm.
    """
    if lookback < 2:
        raise ValueError("lookback must be >= 2")
    if not (entry_z > exit_z >= 0):
        raise ValueError("require entry_z > exit_z >= 0")
    if regime_lookback < 2:
        raise ValueError("regime_lookback must be >= 2")
    if trend_tolerance < 0:
        raise ValueError("trend_tolerance must be >= 0")
    closes = _closes(bars)
    prefix = [0.0]
    for c in closes:
        prefix.append(prefix[-1] + c)
    current = 0
    targets: list[int] = []
    for i, close in enumerate(closes):
        if i >= lookback and i >= regime_lookback - 1:
            window = closes[i - lookback : i]
            mean = sum(window) / len(window)
            std = math.sqrt(sum((x - mean) ** 2 for x in window) / len(window))
            regime_mean = (prefix[i + 1] - prefix[i + 1 - regime_lookback]) / regime_lookback
            trend_rel = close / regime_mean - 1 if regime_mean > 0 else 0.0
            if std > 0:
                z = (close - mean) / std
                if current == 0:
                    if z <= -entry_z and trend_rel >= -trend_tolerance:
                        current = 1
                    elif z >= entry_z and trend_rel <= trend_tolerance:
                        current = -1
                elif current == 1 and z > -exit_z:
                    current = 0
                elif current == -1 and z < exit_z:
                    current = 0
        targets.append(current)
    return targets


def breakout_v3_targets(
    bars: list[Bar],
    lookback: int = 20,
    margin_bps: float = 10.0,
    vol_short: int = 20,
    vol_long: int = 100,
    vol_ratio: float = 0.8,
) -> list[int]:
    """Breakoutv2 + volatility-regime entry gate (predeclared params).

    From flat, entries additionally require short-window return vol to be
    at least vol_ratio x long-window vol (skip dead-calm breakouts).
    Exits (flat-through) are unaffected by the gate.
    """
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    if margin_bps < 0:
        raise ValueError("margin_bps must be >= 0")
    if vol_short < 2 or vol_long <= vol_short:
        raise ValueError("require 2 <= vol_short < vol_long")
    if vol_ratio <= 0:
        raise ValueError("vol_ratio must be > 0")
    margin = margin_bps / 10_000
    closes = _closes(bars)
    rets = [0.0] + [
        closes[i] / closes[i - 1] - 1 if closes[i - 1] > 0 else 0.0
        for i in range(1, len(closes))
    ]
    current = 0
    targets: list[int] = []
    for i, close in enumerate(closes):
        if i >= lookback:
            window = closes[i - lookback : i]
            up = close > max(window) * (1 + margin)
            down = close < min(window) * (1 - margin)
            vol_ok = True
            if i >= vol_long:
                v_short = _pstdev(rets[i - vol_short + 1 : i + 1])
                v_long = _pstdev(rets[i - vol_long + 1 : i + 1])
                vol_ok = v_short >= vol_ratio * v_long
            if current == 0:
                if vol_ok and up:
                    current = 1
                elif vol_ok and down:
                    current = -1
            elif current == 1 and down:
                current = 0
            elif current == -1 and up:
                current = 0
        targets.append(current)
    return targets


def v3_specs() -> dict[str, StrategySpec]:
    sizing = "target position in {-1,0,+1} units of base quantity"
    return {
        "mean_reversion_v3": StrategySpec(
            name="mean_reversion_v3",
            version="0.3.0",
            thesis="MR entries lose most in strong trends (knife-catching); "
            "a predeclared trend gate blocks entries against the regime.",
            inputs=("close",),
            entry_rule="|z|>=2.5 vs prior window AND close within 2% of "
            "100-bar SMA on the entry side",
            exit_rule="z-based as v2 (long exits z>-0.5; short z<+0.5)",
            sizing_interface=sizing,
            expected_holding_period="minutes to hours (timeframe bars)",
            failure_modes=("gate blocks valid reversions in trending regimes", "trend days"),
            params={
                "lookback": 20,
                "entry_z": 2.5,
                "exit_z": 0.5,
                "regime_lookback": 100,
                "trend_tolerance": 0.02,
            },
        ),
        "breakout_v3": StrategySpec(
            name="breakout_v3",
            version="0.3.0",
            thesis="Breakouts in collapsing volatility are usually noise; "
            "gate entries on short-vs-long realized vol.",
            inputs=("close",),
            entry_rule="v2 margin breakout AND vol20 >= 0.8 * vol100",
            exit_rule="opposite breakout -> flat (no direct flip)",
            sizing_interface=sizing,
            expected_holding_period="intraday to swing (timeframe bars)",
            failure_modes=("vol gate delays genuine breakouts", "false breakouts in vol expansion"),
            params={
                "lookback": 20,
                "margin_bps": 10.0,
                "vol_short": 20,
                "vol_long": 100,
                "vol_ratio": 0.8,
            },
        ),
    }


def mean_reversion_v4_targets(
    bars: list[Bar],
    funding_times: list[datetime],
    funding_rates: list[float],
    lookback: int = 20,
    entry_z: float = 2.5,
    exit_z: float = 0.5,
    regime_lookback: int = 100,
    trend_tolerance: float = 0.02,
    funding_sign: float = 0.0,
) -> list[int]:
    """MRv3 + funding-sign entry gate (PREDECLARED hypothesis).

    Hypothesis: perp funding sign measures crowding — when funding > 0
    longs are crowded (paying shorts), so MR long entries are skipped;
    when funding < 0 shorts are crowded, so MR short entries are skipped.
    Funding used is the last record with funding_time <= bar.ts (known
    before the bar). No entries before any funding record exists.
    """
    if lookback < 2:
        raise ValueError("lookback must be >= 2")
    if not (entry_z > exit_z >= 0):
        raise ValueError("require entry_z > exit_z >= 0")
    if regime_lookback < 2:
        raise ValueError("regime_lookback must be >= 2")
    if trend_tolerance < 0:
        raise ValueError("trend_tolerance must be >= 0")
    if len(funding_times) != len(funding_rates):
        raise ValueError("funding_times/rates length mismatch")
    closes = _closes(bars)
    prefix = [0.0]
    for c in closes:
        prefix.append(prefix[-1] + c)
    current = 0
    targets: list[int] = []
    for i, close in enumerate(closes):
        if i >= lookback and i >= regime_lookback - 1:
            window = closes[i - lookback : i]
            mean = sum(window) / len(window)
            std = math.sqrt(sum((x - mean) ** 2 for x in window) / len(window))
            regime_mean = (prefix[i + 1] - prefix[i + 1 - regime_lookback]) / regime_lookback
            trend_rel = close / regime_mean - 1 if regime_mean > 0 else 0.0
            idx = bisect_right(funding_times, bars[i].ts) - 1
            funding = funding_rates[idx] if idx >= 0 else None
            if std > 0:
                z = (close - mean) / std
                if current == 0:
                    if (
                        z <= -entry_z
                        and trend_rel >= -trend_tolerance
                        and funding is not None
                        and funding <= funding_sign
                    ):
                        current = 1
                    elif (
                        z >= entry_z
                        and trend_rel <= trend_tolerance
                        and funding is not None
                        and funding >= funding_sign
                    ):
                        current = -1
                elif current == 1 and z > -exit_z:
                    current = 0
                elif current == -1 and z < exit_z:
                    current = 0
        targets.append(current)
    return targets


def make_mean_reversion_v4(
    funding_times: list[datetime], funding_rates: list[float], **params
) -> Callable[[list[Bar]], list[int]]:
    """Bind funding series into a bars->targets callable for evaluators."""

    def _fn(bars: list[Bar]) -> list[int]:
        return mean_reversion_v4_targets(bars, funding_times, funding_rates, **params)

    return _fn


def v4_specs() -> dict[str, StrategySpec]:
    return {
        "mean_reversion_v4": StrategySpec(
            name="mean_reversion_v4",
            version="0.4.0",
            thesis="Perp funding sign proxies positioning crowding: skip MR "
            "longs when funding>0 (longs crowded) and MR shorts when "
            "funding<0 (shorts crowded). Params predeclared before the "
            "180d evaluation; pass bar = pessimistic total > 0 and base "
            "total above MRv3 on identical folds.",
            inputs=("close", "funding_rate (last known <= bar ts)"),
            entry_rule="MRv3 entry conditions AND funding<=0 for longs / "
            "funding>=0 for shorts",
            exit_rule="z-based as v2/v3 (funding gate applies to entries only)",
            sizing_interface="target position in {-1,0,+1} units of base quantity",
            expected_holding_period="minutes to hours (timeframe bars)",
            failure_modes=(
                "funding sign is weak crowding proxy at 8h cadence",
                "gate starves entries in one-sided funding regimes",
            ),
            params={
                "lookback": 20,
                "entry_z": 2.5,
                "exit_z": 0.5,
                "regime_lookback": 100,
                "trend_tolerance": 0.02,
                "funding_sign": 0.0,
            },
        ),
    }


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
