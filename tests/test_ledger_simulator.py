"""Phase 3: ledger P&L/fees/funding/drawdown + simulator timing & costs."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.backtest.simulator import (
    BASE,
    OPTIMISTIC,
    PESSIMISTIC,
    CostModel,
    HoldoutGuard,
    chronological_split,
    simulate,
)
from quant_lab.data.synthetic import synthetic_bars
from quant_lab.portfolio.ledger import BUY, SELL, Fill, FundingPayment, Ledger, max_drawdown
from quant_lab.strategies.baselines import ema_trend_targets

T0 = datetime(2024, 1, 1, tzinfo=UTC)


def fill(minutes, side, qty, price, fee="0"):
    return Fill(
        T0 + timedelta(minutes=minutes), "BTCUSDT", side, Decimal(qty), Decimal(price), Decimal(fee)
    )


def test_long_realized_pnl_and_fees():
    ledger = Ledger()
    ledger.cash = Decimal("10000")
    ledger.apply_fill(fill(0, BUY, "2", "100", "1"))
    assert ledger.cash == Decimal("9799")
    assert ledger.equity({"BTCUSDT": Decimal("110")}) == Decimal("10019")
    ledger.apply_fill(fill(1, SELL, "2", "110", "1"))
    assert ledger.realized_pnl == Decimal("18")  # 20 gross - 2 fees
    assert ledger.cash == Decimal("10018")
    assert ledger.position("BTCUSDT").is_flat


def test_equity_requires_finite_marks_for_open_positions():
    ledger = Ledger()
    ledger.cash = Decimal("10000")
    ledger.apply_fill(fill(0, BUY, "1", "100"))
    with pytest.raises(ValueError, match="missing mark"):
        ledger.equity({})
    with pytest.raises(ValueError, match="invalid mark"):
        ledger.equity({"BTCUSDT": Decimal("NaN")})
    with pytest.raises(ValueError, match="invalid mark"):
        ledger.equity({"BTCUSDT": Decimal("0")})


def test_short_and_flip_accounting():
    ledger = Ledger()
    ledger.cash = Decimal("10000")
    ledger.apply_fill(fill(0, SELL, "1", "100"))
    ledger.apply_fill(fill(1, BUY, "1", "90"))
    assert ledger.realized_pnl == Decimal("10")
    # flip long -> short
    ledger.apply_fill(fill(2, BUY, "1", "100"))
    ledger.apply_fill(fill(3, SELL, "2", "110"))
    pos = ledger.position("BTCUSDT")
    assert pos.quantity == Decimal("-1")
    assert pos.avg_price == Decimal("110")
    assert ledger.realized_pnl == Decimal("20")


def test_funding_and_drawdown_and_daily_pnl():
    ledger = Ledger()
    ledger.apply_funding(FundingPayment(T0, "BTCUSDT", Decimal("-5")))
    assert ledger.cash == Decimal("-5")
    assert ledger.total_funding == Decimal("-5")
    assert max_drawdown([Decimal(x) for x in (100, 120, 90, 110)]) == Decimal("30")
    assert max_drawdown([]) == Decimal("0")


def test_simulator_executes_next_bar_open():
    bars = synthetic_bars(3, seed=5)
    # force distinct opens: bar0 open 100, bar1 open 110
    from quant_lab.data.models import Bar

    def custom_bar(i, open_):
        return Bar(
            ts=T0 + timedelta(minutes=i),
            open=Decimal(open_),
            high=Decimal(open_),
            low=Decimal(open_),
            close=Decimal(open_),
            volume=Decimal("1"),
            instrument="BTCUSDT",
            venue="synthetic",
        )

    bars = [custom_bar(0, "100"), custom_bar(1, "110"), custom_bar(2, "120")]
    result = simulate(bars, [1, 1, 1], costs=OPTIMISTIC, instrument="BTCUSDT")
    assert result.num_fills == 1
    first = result.ledger.fills[0]
    assert first.ts == bars[1].ts  # decided bar0, executed bar1 (no look-ahead)
    assert Decimal("109") < first.price < Decimal("111")


def test_cost_presets_monotonic_on_same_strategy():
    bars = synthetic_bars(300, seed=11)
    targets = ema_trend_targets(bars, fast=5, slow=20)
    opt = simulate(bars, targets, costs=OPTIMISTIC)
    base = simulate(bars, targets, costs=BASE)
    pes = simulate(bars, targets, costs=PESSIMISTIC)
    assert opt.final_equity >= base.final_equity >= pes.final_equity
    assert opt.total_fees <= base.total_fees <= pes.total_fees
    assert pes.total_costs >= base.total_costs


def test_funding_applied_and_partial_fills():
    bars = synthetic_bars(10, seed=2)
    costs = CostModel(
        "fund-test",
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0.01"),
        funding_interval_bars=2,
    )
    result = simulate(bars, [1] * 10, costs=costs)
    assert result.total_funding < 0  # long pays positive funding

    partial = CostModel(
        "partial",
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        fill_fraction=Decimal("0.5"),
    )
    pres = simulate(synthetic_bars(30, seed=2), [1] * 30, costs=partial)
    qty = pres.ledger.position("BTCUSDT").quantity
    # fill_fraction applies to the remaining delta each bar (geometric
    # remainder): position approaches but must be within 0.1% of target.
    assert qty > Decimal("0.999")
    assert pres.num_fills >= 2  # remainder retried next bar


def test_split_and_holdout_guard():
    bars = synthetic_bars(100, seed=4)
    parts = chronological_split(bars, train_end=50, validation_end=80)
    assert len(parts["train"]) == 50 and len(parts["holdout"]) == 20
    assert parts["train"][-1].ts < parts["validation"][0].ts < parts["holdout"][0].ts
    guard = HoldoutGuard()
    assert guard.evaluate_once(lambda: 42) == 42
    with pytest.raises(RuntimeError):
        guard.evaluate_once(lambda: 1)
    with pytest.raises(ValueError):
        simulate(bars[:2], [1])
    with pytest.raises(ValueError, match="targets must be integers"):
        simulate(bars[:3], [2, 0, 0])
    with pytest.raises(ValueError, match="base_quantity"):
        simulate(bars[:3], [1, 1, 1], base_quantity=Decimal("0"))


def test_sim_pnl_no_profitability_claim():
    bars = synthetic_bars(200, seed=9)
    result = simulate(bars, ema_trend_targets(bars), costs=BASE)
    assert result.ledger.equity_curve  # evidence recorded; sign not asserted
