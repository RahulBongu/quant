"""Attempt #2 collector invariants (offline; no network, no evaluation)."""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from quant_lab.data.models import Bar

START = datetime(2027, 1, 1, tzinfo=UTC)
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "attempt2_collect.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("attempt2_collect_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["attempt2_collect_script"] = mod
    spec.loader.exec_module(mod)
    return mod


collector = _load_module()


def _bar(i: int, close: str = "100") -> Bar:
    c = Decimal(close)
    return Bar(
        ts=START + timedelta(minutes=i),
        open=c,
        high=c,
        low=c,
        close=c,
        volume=Decimal("1"),
        instrument="BTCUSDT",
        venue="binance",
    )


def test_merge_append_dedupes_overlap_and_appends_tail() -> None:
    existing = [_bar(i) for i in range(5)]
    fetched = [_bar(i) for i in range(3, 8)]
    merged, n_new = collector.merge_append(existing, fetched)
    assert n_new == 3
    assert [b.ts for b in merged] == [START + timedelta(minutes=i) for i in range(8)]


FAR_FUTURE = START + timedelta(days=365)  # all fixture bars long sealed


def test_merge_append_rejects_conflicting_overlap() -> None:
    # Minute 2 is sealed history (head is minute 4; tolerance covers
    # only minutes 3-4): any difference there must fail loudly.
    existing = [_bar(i) for i in range(5)]
    fetched = [_bar(2, "101")]
    with pytest.raises(ValueError, match="conflict"):
        collector.merge_append(existing, fetched, now=FAR_FUTURE)


def test_merge_append_tolerates_forming_tail_bar_only() -> None:
    # Binance re-prints the still-forming candle: tail bar may differ
    # between fetches without counting as an append or a conflict.
    existing = [_bar(i) for i in range(5)]
    fetched = [_bar(4, "101"), _bar(5)]
    now = START + timedelta(minutes=4, seconds=30)
    merged, n_new = collector.merge_append(existing, fetched, now=now)
    assert n_new == 1
    assert merged[4].close == Decimal("101")
    # Tolerance is head-anchored (head=minute 4 -> covers 3-4 only):
    # a differing bar outside that window still fails loudly.
    with pytest.raises(ValueError, match="conflict"):
        collector.merge_append(existing, [_bar(1, "102")], now=now)


def test_merge_append_rejects_out_of_order_new_bar() -> None:
    existing = [_bar(i) for i in range(5)]
    fetched = [_bar(2, "100")]  # equal to existing[2]; tail head is minute 4
    # identical bar dedupes; a DIFFERENT bar at an old ts conflicts instead
    merged, n_new = collector.merge_append(existing, fetched, now=FAR_FUTURE)
    assert n_new == 0 and len(merged) == 5
    with pytest.raises(ValueError):
        collector.merge_append(existing, [_bar(2, "102")], now=FAR_FUTURE)


def test_write_and_load_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(collector, "BASE", tmp_path)
    monkeypatch.setattr(collector, "STATE_DIR", tmp_path / "state")
    bars = [_bar(i) for i in range(3)]
    state = collector.write_state("BTCUSDT", bars, validation_ok=True)
    assert state["row_count"] == 3
    assert state["head_ts"] == bars[-1].ts.isoformat()
    loaded = collector.load_existing("BTCUSDT")
    assert loaded == bars


def test_summarize_window_is_descriptive_only() -> None:
    bars = [_bar(i, str(100 + i)) for i in range(11)]
    summary = collector.summarize_window(bars)
    assert summary["bars"] == 11
    assert summary["close_start"] == "100"
    assert summary["close_end"] == "110"
    assert summary["total_return_pct"] == pytest.approx(10.0)
