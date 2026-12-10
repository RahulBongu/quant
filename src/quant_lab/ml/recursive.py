"""Recursive (expanding-window, retrain-per-block) prediction engine.

For each fold, the model is refit on ALL labeled rows strictly before
the test block (minus the label-horizon embargo) and predicts only
the next block. Every prediction is therefore out-of-sample relative
to its training data — this refit-on-new-data loop is the "recursive
learning" of ML-H01. Thresholds are frozen: p>=0.60 long,
p<=0.40 short, otherwise flat.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from quant_lab.ml.features import WARMUP_BARS, fold_bounds

LONG_THRESHOLD = 0.60
SHORT_THRESHOLD = 0.40
INITIAL_TRAIN_END = 8760  # first test block starts here (frozen)
RETRAIN_STEP = 168  # weekly refits on hourly bars (frozen)

FitPredict = Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]


def targets_from_probs(probs: np.ndarray) -> np.ndarray:
    """Map P(up) to targets in {-1, 0, +1} with frozen thresholds."""
    p = np.asarray(probs, dtype=np.float64)
    out = np.zeros(len(p), dtype=int)
    out[p >= LONG_THRESHOLD] = 1
    out[p <= SHORT_THRESHOLD] = -1
    # NaN probabilities (unpredicted rows) stay flat.
    out[~np.isfinite(p)] = 0
    return out


def recursive_predictions(
    X: np.ndarray,
    y: np.ndarray,
    *,
    dev_end: int,
    fit_predict: FitPredict,
    initial_train_end: int = INITIAL_TRAIN_END,
    step: int = RETRAIN_STEP,
    warmup: int = WARMUP_BARS,
    embargo: int = 1,
) -> dict:
    """Walk-forward refits over [initial_train_end, dev_end).

    Returns probs/targets arrays aligned to the full series (rows
    outside predicted blocks are NaN probs / 0 targets) plus per-fold
    records proving train indices precede test indices.
    """
    n = len(X)
    if len(y) != n:
        raise ValueError("X and y must align 1:1")
    if not (0 < initial_train_end < dev_end <= n):
        raise ValueError("require 0 < initial_train_end < dev_end <= len(X)")
    if warmup < 0 or initial_train_end <= warmup:
        raise ValueError("require initial_train_end > warmup >= 0")
    if step <= 0 or embargo < 0:
        raise ValueError("require step > 0 and embargo >= 0")
    probs = np.full(n, np.nan)
    fold_records: list[dict] = []
    for fold in fold_bounds(
        first_test_start=initial_train_end,
        step=step,
        end=dev_end,
        warmup=warmup,
        embargo=embargo,
    ):
        X_tr = X[fold.train_start : fold.train_end_exclusive]
        y_tr = y[fold.train_start : fold.train_end_exclusive]
        X_te = X[fold.test_start : fold.test_end_exclusive]
        p = np.asarray(fit_predict(X_tr, y_tr, X_te), dtype=np.float64)
        if len(p) != len(X_te):
            raise ValueError("fit_predict returned wrong-length probabilities")
        observed = p[np.isfinite(p)]
        if observed.size and ((observed < 0.0) | (observed > 1.0)).any():
            raise ValueError("fit_predict returned probabilities outside [0, 1]")
        probs[fold.test_start : fold.test_end_exclusive] = p
        fold_records.append(
            {
                "train_start": fold.train_start,
                "train_end_exclusive": fold.train_end_exclusive,
                "train_rows": int(fold.train_end_exclusive - fold.train_start),
                "test_start": fold.test_start,
                "test_end_exclusive": fold.test_end_exclusive,
                "test_rows": int(fold.test_end_exclusive - fold.test_start),
            }
        )
    return {
        "probs": probs,
        "targets": targets_from_probs(probs),
        "folds": fold_records,
    }
