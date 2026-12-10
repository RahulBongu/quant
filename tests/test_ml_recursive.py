"""ML-H01: causal features, labels, recursive folds, gates, marker guard.

Offline only (synthetic bars). sklearn-dependent tests skip cleanly
when scikit-learn is unavailable (e.g. bare Windows Python).
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from quant_lab.data.models import Bar
from quant_lab.ml.features import (
    WARMUP_BARS,
    causal_features,
    direction_labels,
    fold_bounds,
)
from quant_lab.ml.recursive import recursive_predictions, targets_from_probs

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


eval_mod = _load("ml_recursive_eval_script", "scripts/ml_recursive_eval.py")


def _bars(n: int, seed_close: float = 100.0, wave: float = 0.0) -> list[Bar]:
    out = []
    price = seed_close
    for i in range(n):
        price *= 1.0 + 0.001 * math.sin(i / 9.0) + wave
        c = Decimal(str(round(price, 6)))
        out.append(
            Bar(
                ts=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=i),
                open=c,
                high=c + Decimal("0.5"),
                low=c - Decimal("0.5"),
                close=c,
                volume=Decimal("10"),
                instrument="BTC-USD",
                venue="coinbase",
            )
        )
    return out


def test_feature_shape_and_names() -> None:
    # Non-degenerate series (varying volume/prices) so every feature
    # column is well-defined after warmup. (Constant-volume/periodic
    # inputs legitimately yield NaN z-scores — see features.py.)
    import random

    rng = random.Random(11)
    bars = []
    price = 100.0
    for i in range(300):
        price *= 1.0 + rng.gauss(0.0, 0.003)
        c = Decimal(str(round(price, 6)))
        bars.append(
            Bar(
                ts=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=i),
                open=c,
                high=c + Decimal(str(abs(rng.gauss(0.0, 0.3)) + 0.01)),
                low=c - Decimal(str(abs(rng.gauss(0.0, 0.3)) + 0.01)),
                close=c,
                volume=Decimal(str(5 + rng.randrange(0, 90))),
                instrument="BTC-USD",
                venue="coinbase",
            )
        )
    names, X = causal_features(bars)
    assert X.shape == (300, len(names))
    assert names[0] == "logret_1" and "ema_gap_26" in names and "hour_sin" in names
    # Warmup: features before WARMUP_BARS may be NaN; at/after are finite.
    assert np.isfinite(X[WARMUP_BARS]).all()
    assert np.isfinite(X[-1]).all()


def test_features_are_causal_prefix_invariance() -> None:
    bars = _bars(400)
    _, X_full = causal_features(bars)
    _, X_prefix = causal_features(bars[:250])
    # NaN positions must match too (nan-safe equality).
    assert np.array_equal(X_prefix, X_full[:250], equal_nan=True)


def test_labels_next_bar_direction() -> None:
    bars = _bars(10)
    y = direction_labels(bars)
    closes = [float(b.close) for b in bars]
    for t in range(9):
        expected = 1.0 if closes[t + 1] > closes[t] else 0.0
        assert y[t] == expected
    assert math.isnan(y[-1])  # last bar unlabeled


def test_fold_bounds_embargo_and_discipline() -> None:
    folds = fold_bounds(first_test_start=1000, step=168, end=1500, warmup=168, embargo=1)
    assert folds[0].test_start == 1000
    assert folds[0].train_end_exclusive == 999  # embargo keeps label horizon < test
    for f in folds:
        assert f.train_end_exclusive <= f.test_start - 1
        assert f.train_start == 168
    assert folds[-1].test_end_exclusive == 1500


def test_recursive_rejects_invalid_probabilities_and_bounds() -> None:
    bars = _bars(600)
    _, X = causal_features(bars)
    y = direction_labels(bars)

    def bad_fit_predict(X_tr, y_tr, X_te):
        return np.full(len(X_te), 1.5)

    with pytest.raises(ValueError, match="outside \\[0, 1\\]"):
        recursive_predictions(
            X, y, dev_end=500, fit_predict=bad_fit_predict,
            initial_train_end=300, step=100,
        )
    with pytest.raises(ValueError, match="initial_train_end > warmup"):
        recursive_predictions(
            X, y, dev_end=500, fit_predict=lambda *_a: np.array([]),
            initial_train_end=WARMUP_BARS, step=100,
        )


def test_recursive_predictions_never_train_on_test() -> None:
    bars = _bars(600)
    _, X = causal_features(bars)
    y = direction_labels(bars)
    seen: list[tuple[int, int, int]] = []

    def fake_fit_predict(X_tr, y_tr, X_te):
        # Record sizes; X rows are identifiable via first column? Instead
        # verify via lengths only — index discipline is in fold records.
        seen.append((len(X_tr), len(y_tr), len(X_te)))
        return np.full(len(X_te), 0.75)

    out = recursive_predictions(
        X, y, dev_end=500, fit_predict=fake_fit_predict,
        initial_train_end=300, step=100,
    )
    probs, targets = out["probs"], out["targets"]
    assert np.isnan(probs[:300]).all()  # never predicted before first test block
    assert np.isfinite(probs[300:500]).all()
    assert (targets[300:500] == 1).all()  # 0.75 >= 0.60 threshold
    for rec in out["folds"]:
        assert rec["train_end_exclusive"] <= rec["test_start"] - 1
        assert rec["train_start"] >= WARMUP_BARS
    assert targets_from_probs(np.array([0.9, 0.5, 0.1, np.nan])).tolist() == [1, 0, -1, 0]


def test_pass_bar_gates() -> None:
    good = {
        "base": {"realized_pnl": "10", "final_equity": "100010", "fills": 40},
        "pessimistic": {"realized_pnl": "5", "final_equity": "100005", "fills": 35},
    }
    passed, reasons = eval_mod.pass_bar(good)
    assert passed and reasons == []

    few = json.loads(json.dumps(good))
    few["base"]["fills"] = 29
    passed, reasons = eval_mod.pass_bar(few)
    assert not passed and any("fills" in r for r in reasons)

    neg = json.loads(json.dumps(good))
    neg["pessimistic"]["realized_pnl"] = "-1"
    passed, reasons = eval_mod.pass_bar(neg)
    assert not passed and any("pessimistic" in r for r in reasons)


def test_claim_holdout_is_single_use(tmp_path: Path) -> None:
    marker = tmp_path / "ml-h01-spent.json"
    eval_mod.claim_holdout(marker, {"claimed_at": "t0"})
    assert json.loads(marker.read_text(encoding="utf-8"))["claimed_at"] == "t0"
    with pytest.raises(FileExistsError):
        eval_mod.claim_holdout(marker, {"claimed_at": "t1"})
    assert json.loads(marker.read_text(encoding="utf-8"))["claimed_at"] == "t0"


def test_spec_is_frozen_and_paper_only() -> None:
    spec = eval_mod.ml_spec()
    assert spec.name == "recursive_hist_gradient_boosting_direction"
    assert spec.params["holdout_bars"] == 336
    assert spec.params["long_threshold"] == 0.60
    assert spec.params["model_params"]["max_iter"] == 200
    assert spec.params["model_params"]["early_stopping"] is False


def test_run_dev_slices_before_features(monkeypatch: pytest.MonkeyPatch) -> None:
    """Development mode must never pass reserved-holdout bars to features."""
    calls: list[int] = []
    original = eval_mod.causal_features

    def recording_features(bars):
        calls.append(len(bars))
        return original(bars)

    monkeypatch.setattr(eval_mod, "causal_features", recording_features)
    monkeypatch.setattr(
        eval_mod,
        "recursive_predictions",
        lambda X, y, dev_end, fit_predict: {
            "probs": np.full(len(X), np.nan),
            "targets": np.zeros(len(X), dtype=int),
            "folds": [],
        },
    )
    total = eval_mod.INITIAL_TRAIN_END + eval_mod.HOLDOUT_BARS + 10
    bars = _bars(total)
    metrics = eval_mod.run_dev(bars)
    assert calls == [total - eval_mod.HOLDOUT_BARS]
    expected_end = bars[total - eval_mod.HOLDOUT_BARS - 1].ts.isoformat()
    assert metrics["dev_segment"]["base"]["segment_end_ts"] == expected_end


def test_run_dev_end_to_end_synthetic() -> None:
    """Full dev pipeline (features -> recursive refits -> simulator) on synthetic hourly bars."""
    import random

    pytest.importorskip("sklearn")
    rng = random.Random(21)
    bars = []
    price = 100.0
    # Enough bars for the frozen 8,760-bar initial train + folds + holdout reserve.
    total = eval_mod.INITIAL_TRAIN_END + eval_mod.HOLDOUT_BARS + 400
    for i in range(total):
        drift = 0.0015 * math.sin(i / 13.0) + rng.gauss(0.0, 0.0018)
        price *= 1.0 + drift
        c = Decimal(str(round(price, 6)))
        spread = Decimal(str(0.2 + abs(rng.gauss(0.0, 0.3))))
        bars.append(
            Bar(
                ts=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=i),
                open=c,
                high=c + spread,
                low=c - spread,
                close=c,
                volume=Decimal(str(5 + rng.randrange(0, 90))),
                instrument="BTC-USD",
                venue="coinbase",
            )
        )
    metrics = eval_mod.run_dev(bars)
    assert metrics["holdout_evaluated"] is False
    assert metrics["live_trading_enabled"] is False
    assert len(metrics["folds"]) >= 2
    assert set(metrics["dev_segment"]) == {"optimistic", "base", "pessimistic"}
    for row in metrics["dev_segment"].values():
        assert row["bars"] == 400
        assert row["segment_end_ts"] == bars[eval_mod.INITIAL_TRAIN_END + 399].ts.isoformat()
    for rec in metrics["folds"]:
        assert rec["train_end_exclusive"] <= rec["test_start"] - 1


def test_model_end_to_end_on_synthetic() -> None:
    import random

    pytest.importorskip("sklearn")
    from quant_lab.ml.model import train_predict_proba

    # Deterministic pseudo-random walk (seeded) — every feature column
    # varies, exercising the real sklearn binning path end-to-end.

    rng = random.Random(7)
    bars = []
    price = 100.0
    for i in range(1200):
        drift = 0.003 * math.sin(i / 11.0) + rng.gauss(0.0, 0.002)
        price *= 1.0 + drift
        c = Decimal(str(round(price, 6)))
        spread = Decimal(str(0.2 + abs(rng.gauss(0.0, 0.4))))
        bars.append(
            Bar(
                ts=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=i),
                open=c,
                high=c + spread,
                low=c - spread,
                close=c,
                volume=Decimal(str(5 + rng.randrange(0, 90))),
                instrument="BTC-USD",
                venue="coinbase",
            )
        )
    _, X = causal_features(bars)
    y = direction_labels(bars)
    p = train_predict_proba(X[250:800], y[250:800], X[800:900])
    assert len(p) == 100
    assert ((p >= 0.0) & (p <= 1.0)).all()
