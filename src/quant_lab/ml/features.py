"""Causal feature construction + next-bar direction labels (ML-H01).

Every feature at bar t is a pure function of bars[0..t] (closed bars
only). This is proven by prefix-invariance tests: features computed
on bars[:k] equal features[:k] computed on the full series.

Features (frozen in ATTEMPT2_PROTOCOL Appendix B):
- lagged log returns over 1/3/6/12/24/72/168 bars
- rolling volatility of 1-bar log returns over 24/72/168 bars
- close z-scores vs trailing 20/100-bar windows (inclusive)
- EMA trend gaps over 12/26/50 bars (EMA seeded at first close)
- volume z-scores vs trailing 24/168-bar windows (inclusive)
- range ratio, body ratio of the current bar
- hour-of-day / day-of-week cyclic encodings

Labels: y[t] = 1 iff log(close[t+1]/close[t]) > 0 (next-bar direction).
The last bar is unlabeled (NaN).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from quant_lab.data.models import Bar

RETURN_LAGS = (1, 3, 6, 12, 24, 72, 168)
VOL_WINDOWS = (24, 72, 168)
ZSCORE_WINDOWS = (20, 100)
EMA_SPANS = (12, 26, 50)
VOLUME_Z_WINDOWS = (24, 168)
# First row at which every feature is defined (std of 168 returns
# needs 169 closes; +1 safety margin).
WARMUP_BARS = 170


def feature_names() -> list[str]:
    names = [f"logret_{lag}" for lag in RETURN_LAGS]
    names += [f"vol_{w}" for w in VOL_WINDOWS]
    names += [f"z_{w}" for w in ZSCORE_WINDOWS]
    names += [f"ema_gap_{s}" for s in EMA_SPANS]
    names += [f"volz_{w}" for w in VOLUME_Z_WINDOWS]
    names += ["range_ratio", "body_ratio"]
    names += ["hour_sin", "hour_cos", "dow_sin", "dow_cos"]
    return names


def _rolling_mean(x: np.ndarray, w: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= w:
        cs = np.concatenate(([0.0], np.cumsum(x)))
        out[w - 1 :] = (cs[w:] - cs[:-w]) / w
    return out


def _rolling_std(x: np.ndarray, w: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= w:
        # NaN-aware trailing std over the last w values: a window with
        # any non-finite input is undefined (NaN); the first fully
        # finite window (right after the input's last NaN) is defined.
        finite = np.isfinite(x)
        xf = np.where(finite, x, 0.0)
        cs = np.concatenate(([0.0], np.cumsum(xf)))
        cs2 = np.concatenate(([0.0], np.cumsum(xf * xf)))
        cnt = np.concatenate(([0.0], np.cumsum(finite.astype(np.float64))))
        sums = cs[w:] - cs[:-w]
        sums2 = cs2[w:] - cs2[:-w]
        counts = cnt[w:] - cnt[:-w]
        safe_counts = np.where(counts > 0, counts, 1.0)
        mean = sums / safe_counts
        var = sums2 / safe_counts - mean * mean
        vals = np.sqrt(np.maximum(var, 0.0))
        vals[counts < w] = np.nan  # window not fully finite yet
        out[w - 1 :] = vals
    return out


def _ema(x: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty(len(x))
    prev = x[0]
    for i, v in enumerate(x):
        prev = v if i == 0 else alpha * v + (1.0 - alpha) * prev
        out[i] = prev
    return out


def causal_features(bars: list[Bar]) -> tuple[list[str], np.ndarray]:
    """Return (feature_names, X) with X[t] using only bars[0..t]."""
    n = len(bars)
    if n == 0:
        return feature_names(), np.empty((0, len(feature_names())))
    closes = np.array([float(b.close) for b in bars], dtype=np.float64)
    opens = np.array([float(b.open) for b in bars], dtype=np.float64)
    highs = np.array([float(b.high) for b in bars], dtype=np.float64)
    lows = np.array([float(b.low) for b in bars], dtype=np.float64)
    vols = np.array([float(b.volume) for b in bars], dtype=np.float64)

    if not (
        np.isfinite(closes).all()
        and np.isfinite(opens).all()
        and np.isfinite(highs).all()
        and np.isfinite(lows).all()
        and np.isfinite(vols).all()
    ):
        raise ValueError("causal_features requires finite OHLCV inputs")
    cols: list[np.ndarray] = []
    with np.errstate(divide="ignore", invalid="ignore"):
        logc = np.log(closes)
    for lag in RETURN_LAGS:
        r = np.full(n, np.nan)
        r[lag:] = logc[lag:] - logc[:-lag]
        cols.append(r)

    logret1 = np.full(n, np.nan)
    logret1[1:] = logc[1:] - logc[:-1]
    for w in VOL_WINDOWS:
        cols.append(_rolling_std(logret1, w))

    for w in ZSCORE_WINDOWS:
        mean = _rolling_mean(closes, w)
        std = _rolling_std(closes, w)
        with np.errstate(divide="ignore", invalid="ignore"):
            z = np.where(std > 0, (closes - mean) / std, np.nan)
        cols.append(z)

    for span in EMA_SPANS:
        ema = _ema(closes, span)
        with np.errstate(divide="ignore", invalid="ignore"):
            cols.append(np.where(ema > 0, closes / ema - 1.0, np.nan))

    for w in VOLUME_Z_WINDOWS:
        mean = _rolling_mean(vols, w)
        std = _rolling_std(vols, w)
        with np.errstate(divide="ignore", invalid="ignore"):
            cols.append(np.where(std > 0, (vols - mean) / std, np.nan))

    rng = highs - lows
    with np.errstate(divide="ignore", invalid="ignore"):
        cols.append(np.where(closes > 0, rng / closes, np.nan))
        cols.append(np.where(rng > 0, (closes - opens) / np.where(rng > 0, rng, 1.0), 0.0))

    hours = np.array([b.ts.hour for b in bars], dtype=np.float64)
    dows = np.array([b.ts.weekday() for b in bars], dtype=np.float64)
    cols.append(np.sin(2.0 * math.pi * hours / 24.0))
    cols.append(np.cos(2.0 * math.pi * hours / 24.0))
    cols.append(np.sin(2.0 * math.pi * dows / 7.0))
    cols.append(np.cos(2.0 * math.pi * dows / 7.0))

    X = np.column_stack(cols) if n else np.empty((0, len(feature_names())))
    return feature_names(), X


def direction_labels(bars: list[Bar]) -> np.ndarray:
    """y[t] = 1 iff next-bar log return > 0; last bar NaN (unlabeled)."""
    n = len(bars)
    y = np.full(n, np.nan)
    if n < 2:
        return y
    closes = np.array([float(b.close) for b in bars], dtype=np.float64)
    if not np.isfinite(closes).all():
        raise ValueError("direction_labels requires finite closes")
    with np.errstate(divide="ignore", invalid="ignore"):
        rets = np.log(closes[1:] / closes[:-1])
    y[:-1] = (rets > 0).astype(np.float64)
    return y


@dataclass(frozen=True)
class FoldBounds:
    train_start: int  # first usable feature row (warmup)
    train_end_exclusive: int  # embargoed: last train row index < test_start - embargo
    test_start: int
    test_end_exclusive: int


def fold_bounds(
    *,
    first_test_start: int,
    step: int,
    end: int,
    warmup: int = WARMUP_BARS,
    embargo: int = 1,
) -> list[FoldBounds]:
    """Expanding-window folds over [first_test_start, end).

    Train rows for a fold ending at test block [s, e) are
    [warmup, s - embargo): the embargo keeps every training label's
    horizon strictly before the test block (label of row t uses
    close[t+1], so t <= s-2 when embargo=1).
    """
    if step <= 0:
        raise ValueError("step must be > 0")
    if embargo < 0:
        raise ValueError("embargo must be >= 0")
    if warmup < 0 or first_test_start <= warmup or end <= first_test_start:
        raise ValueError("require warmup < first_test_start < end")
    folds: list[FoldBounds] = []
    s = first_test_start
    while s < end:
        e = min(s + step, end)
        folds.append(
            FoldBounds(
                train_start=warmup,
                train_end_exclusive=s - embargo,
                test_start=s,
                test_end_exclusive=e,
            )
        )
        s = e
    return folds
