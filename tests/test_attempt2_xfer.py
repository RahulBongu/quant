"""Attempt #2 transfer run: Coinbase parsing/pages + eval segment/gates.

Offline only (recorded fixture payloads, synthetic bars). No network.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from quant_lab.data.coinbase_public import parse_coinbase_candles
from quant_lab.data.models import Bar

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


collect_mod = _load("attempt2_xfer_collect_script", "scripts/attempt2_xfer_collect.py")
eval_mod = _load("attempt2_xfer_eval_script", "scripts/attempt2_xfer_eval.py")

# Coinbase returns newest-first: [time, low, high, open, close, volume]
FIXTURE = json.dumps(
    [
        [1717203600, "99.5", "102", "101", "100.5", "12.5"],  # 2024-06-01T01:00Z
        [1717200000, "100", "103", "100.5", "101", "10"],  # 2024-06-01T00:00Z
    ]
)


def test_parse_coinbase_candles_reverses_and_maps_fields() -> None:
    bars = parse_coinbase_candles(FIXTURE, "BTC-USD")
    assert [b.ts for b in bars] == [
        datetime(2024, 6, 1, 0, tzinfo=UTC),
        datetime(2024, 6, 1, 1, tzinfo=UTC),
    ]
    first = bars[0]
    assert (first.open, first.high, first.low, first.close, first.volume) == (
        Decimal("100.5"),
        Decimal("103"),
        Decimal("100"),
        Decimal("101"),
        Decimal("10"),
    )
    assert first.instrument == "BTC-USD" and first.venue == "coinbase"


def test_page_windows_cover_half_open_range() -> None:
    start = datetime(2025, 6, 1, tzinfo=UTC)
    end = datetime(2025, 6, 5, tzinfo=UTC)
    windows = collect_mod.page_windows(start, end, page_days=2)
    assert windows == [
        (datetime(2025, 6, 1, tzinfo=UTC), datetime(2025, 6, 3, tzinfo=UTC)),
        (datetime(2025, 6, 3, tzinfo=UTC), datetime(2025, 6, 5, tzinfo=UTC)),
    ]
    with pytest.raises(ValueError):
        collect_mod.page_windows(start, end, page_days=0)


def _bars(n: int, start: datetime) -> list[Bar]:
    out = []
    for i in range(n):
        c = Decimal(str(100 + (i % 7)))
        out.append(
            Bar(
                ts=start + timedelta(hours=i),
                open=c,
                high=c + 1,
                low=c - 1,
                close=c,
                volume=Decimal("5"),
                instrument="BTC-USD",
                venue="coinbase",
            )
        )
    return out


def test_holdout_slice_bounds() -> None:
    bars = _bars(1000, datetime(2025, 6, 1, tzinfo=UTC))
    n = len(bars)
    eval_n = n - eval_mod.HOLDOUT_BARS
    assert eval_mod.HOLDOUT_BARS == 336
    assert bars[eval_n].ts == bars[-336].ts
    assert bars[0].ts == datetime(2025, 6, 1, tzinfo=UTC)


def test_pass_bar_gates() -> None:
    good = {
        "maker-base": {"realized_pnl": "10", "final_equity": "100010", "fills": 12},
        "maker-pessimistic": {"realized_pnl": "5", "final_equity": "100005", "fills": 9},
    }
    passed, reasons = eval_mod.pass_bar(good)
    assert passed and reasons == []

    few_fills = json.loads(json.dumps(good))
    few_fills["maker-base"]["fills"] = 9
    passed, reasons = eval_mod.pass_bar(few_fills)
    assert not passed and any("fills" in r for r in reasons)

    neg_pess = json.loads(json.dumps(good))
    neg_pess["maker-pessimistic"]["realized_pnl"] = "-1"
    passed, reasons = eval_mod.pass_bar(neg_pess)
    assert not passed and any("pessimistic" in r for r in reasons)

    flat_equity = json.loads(json.dumps(good))
    flat_equity["maker-base"]["final_equity"] = "100000"
    passed, reasons = eval_mod.pass_bar(flat_equity)
    assert not passed and any("final_equity" in r for r in reasons)


def test_evaluate_segment_matches_direct_simulate() -> None:
    from quant_lab.backtest.maker import MAKER_BASE, simulate_maker

    bars = _bars(300, datetime(2025, 6, 1, tzinfo=UTC))
    targets = [0] * 300
    targets[10] = 1
    targets[150] = 0
    rows = eval_mod.evaluate_segment(bars, targets, 100, 200)
    direct = simulate_maker(bars[100:200], targets[100:200], costs=MAKER_BASE)
    row = rows["maker-base"]
    assert row["realized_pnl"] == str(direct.sim.realized_pnl)
    assert row["final_equity"] == str(direct.sim.final_equity)
    assert row["fills"] == direct.sim.num_fills
    assert row["orders_posted"] == direct.orders_posted


def test_claim_holdout_is_single_use(tmp_path: Path) -> None:
    marker = tmp_path / "attempt2-xfer-spent.json"
    eval_mod.claim_holdout(marker, {"claimed_at": "t0"})
    assert json.loads(marker.read_text(encoding="utf-8"))["claimed_at"] == "t0"
    with pytest.raises(FileExistsError):
        eval_mod.claim_holdout(marker, {"claimed_at": "t1"})
    assert json.loads(marker.read_text(encoding="utf-8"))["claimed_at"] == "t0"
