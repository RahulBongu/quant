"""Single-use maker holdout spend: segment bounds + one-shot marker guard."""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from quant_lab.backtest.maker import MAKER_BASE, simulate_maker
from quant_lab.data.models import Bar

START = datetime(2024, 1, 1, tzinfo=UTC)
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "maker_eval.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("maker_eval_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["maker_eval_script"] = mod
    spec.loader.exec_module(mod)
    return mod


maker_eval = _load_module()


def _bars(n: int) -> list[Bar]:
    out = []
    for i in range(n):
        price = Decimal(str(round(100 + 10 * math.sin(i / 20), 4)))
        out.append(
            Bar(
                ts=START + timedelta(minutes=i),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=Decimal("10"),
                instrument="BTCUSDT",
                venue="binance",
            )
        )
    return out


def test_evaluate_segment_matches_direct_simulate() -> None:
    bars = _bars(300)
    targets = [1] * 50 + [0] * 50 + [-1] * 50 + [0] * 150
    rows = maker_eval.evaluate_segment(bars, targets, 100, 200)
    direct = simulate_maker(bars[100:200], targets[100:200], costs=MAKER_BASE)
    row = rows["maker-base"]
    assert row["realized_pnl"] == str(direct.sim.realized_pnl)
    assert row["final_equity"] == str(direct.sim.final_equity)
    assert row["fills"] == direct.sim.num_fills
    assert row["orders_posted"] == direct.orders_posted
    assert row["bars"] == 100
    assert row["segment_start_ts"] == bars[100].ts.isoformat()
    assert row["segment_end_ts"] == bars[199].ts.isoformat()


def test_evaluate_segment_rejects_bad_bounds() -> None:
    bars = _bars(10)
    with pytest.raises(ValueError):
        maker_eval.evaluate_segment(bars, [0] * 10, 5, 5)
    with pytest.raises(ValueError):
        maker_eval.evaluate_segment(bars, [0] * 10, 0, 11)


def test_evaluate_holdout_bounds() -> None:
    n_history = 500
    bars = _bars(n_history + maker_eval.HOLDOUT_1M_BARS)
    result = maker_eval.evaluate_holdout_instrument("BTCUSDT", bars, 60)
    assert result["holdout_evaluated"] is True
    assert result["holdout_bars"] == maker_eval.HOLDOUT_1M_BARS == 10080
    assert result["holdout_start_ts"] == bars[n_history].ts.isoformat()
    assert result["holdout_end_ts"] == bars[-1].ts.isoformat()
    assert set(result["pass_bar"]) == {
        "maker-base>0",
        "maker-pessimistic>0",
        "passed",
    }
    assert set(result["results"]) == {
        "maker-optimistic",
        "maker-base",
        "maker-pessimistic",
    }


def test_claim_holdout_is_single_use(tmp_path: Path) -> None:
    marker = tmp_path / "holdout-spent.json"
    maker_eval.claim_holdout(marker, {"claimed_at": "t0"})
    assert json.loads(marker.read_text(encoding="utf-8"))["claimed_at"] == "t0"
    with pytest.raises(FileExistsError):
        maker_eval.claim_holdout(marker, {"claimed_at": "t1"})
    # First claim untouched by the refused second claim.
    assert json.loads(marker.read_text(encoding="utf-8"))["claimed_at"] == "t0"


def test_spend_holdout_refuses_when_marker_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "holdout-spent.json"
    maker_eval.claim_holdout(marker, {"claimed_at": "already-spent"})
    monkeypatch.setattr(maker_eval, "HOLDOUT_MARKER", marker)
    args = argparse.Namespace(decision_minutes=60, csv=None)
    # Refuses BEFORE any dataset loading/evaluation (exit 3, no compute).
    assert maker_eval.spend_holdout(args, ["BTCUSDT"]) == 3


def test_spend_holdout_refuses_non_candidate_timeframe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(maker_eval, "HOLDOUT_MARKER", tmp_path / "absent.json")
    args = argparse.Namespace(decision_minutes=15, csv=None)
    assert maker_eval.spend_holdout(args, ["BTCUSDT"]) == 2
    assert not (tmp_path / "absent.json").exists()
