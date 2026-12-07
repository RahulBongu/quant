"""Maker simulator: fill logic, expiry, rebates, no-same-bar-fill."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.backtest.maker import (
    MAKER_BASE,
    MakerCostModel,
    forward_fill_targets,
    simulate_maker,
)
from quant_lab.data.models import Bar
from quant_lab.portfolio.ledger import BUY

START = datetime(2024, 1, 1, tzinfo=UTC)


def bar(minute: int, o: float, h: float, lo: float, c: float) -> Bar:
    return Bar(
        ts=START + timedelta(minutes=minute),
        open=Decimal(str(o)),
        high=Decimal(str(h)),
        low=Decimal(str(lo)),
        close=Decimal(str(c)),
        volume=Decimal("10"),
        instrument="BTCUSDT",
        venue="binance",
    )


def flat(minute: int, price: float = 100.0) -> Bar:
    return bar(minute, price, price, price, price)


def test_trades_through_fills_next_bar_not_posting_bar():
    # Decision bar 0 closes at 100 (posts buy@100); bar 0 low is 90 but
    # must NOT fill (posted at close). Bar 1 low 99 < 100 -> fill.
    bars = [bar(0, 100, 101, 90, 100), bar(1, 100, 100, 99, 100), flat(2)]
    res = simulate_maker(bars, [1, 1, 1], costs=MAKER_BASE)
    assert res.sim.num_fills == 1
    fill = res.sim.ledger.fills[0]
    assert fill.ts == bars[1].ts
    assert fill.price == Decimal("100") and fill.side == BUY
    assert res.sim.ledger.position("BTCUSDT").quantity == Decimal("1")


def test_no_fill_when_price_stays_above_and_order_expires():
    # Post@100 expires unfilled (lows 101); reposts@101 only touch (101==101)
    # with touch fraction 0 -> never fills.
    costs = MakerCostModel(
        name="t", maker_fee_rate=Decimal("0"), touch_fill_fraction=Decimal("0"),
        adverse_bps=Decimal("0"), max_rest_bars=2,
    )
    bars = [flat(0)] + [bar(i, 101, 101, 101, 101) for i in range(1, 5)]
    res = simulate_maker(bars, [1] * 5, costs=costs)
    assert res.sim.num_fills == 0
    assert res.orders_expired >= 1
    assert res.sim.ledger.position("BTCUSDT").is_flat


def test_touch_partial_fills_geometrically():
    costs = MakerCostModel(
        name="t", maker_fee_rate=Decimal("0"), touch_fill_fraction=Decimal("0.5"),
        adverse_bps=Decimal("0"), max_rest_bars=10,
    )
    bars = [flat(0), flat(1), flat(2), flat(3)]  # low == limit (100) every bar
    res = simulate_maker(bars, [1] * 4, costs=costs, base_quantity=Decimal("1"))
    # bar1: 0.5, bar2: 0.25, bar3: 0.125 -> 0.875 filled
    assert res.sim.ledger.position("BTCUSDT").quantity == Decimal("0.875")
    assert res.quantity_filled == Decimal("0.875")


def test_rebate_and_adverse_bps_in_fee():
    costs = MakerCostModel(
        name="t", maker_fee_rate=Decimal("-0.001"), touch_fill_fraction=Decimal("1"),
        adverse_bps=Decimal("10"), max_rest_bars=10,
    )
    bars = [flat(0), bar(1, 100, 100, 99, 100)]
    res = simulate_maker(bars, [1, 1], costs=costs)
    # fee = 1*100*(-0.001) + 1*100*10/10000 = -0.1 + 0.1 = 0
    assert res.sim.total_fees == Decimal("0")
    assert res.sim.ledger.cash == Decimal("100000") - Decimal("100")


def test_flip_closes_and_opens_short():
    bars = [
        flat(0),
        bar(1, 100, 100, 99, 100),  # buy fills
        bar(2, 100, 101, 100, 100),  # decision flips to -1 at close: post sell 2@100
        bar(3, 100, 101, 99, 100),  # sell fills (high > limit)
    ]
    targets = [1, 1, -1, -1]
    res = simulate_maker(bars, targets, costs=MAKER_BASE)
    assert res.sim.ledger.position("BTCUSDT").quantity == Decimal("-1")


def test_forward_fill_alignment():
    hourly = [flat(m * 60) for m in range(3)]
    exec_bars = [flat(m) for m in range(180)]
    out = forward_fill_targets(hourly, [1, -1, 0], exec_bars, target_minutes=60)
    assert out[:60] == [0] * 60
    assert out[60:120] == [1] * 60
    assert out[120:] == [-1] * 60
    with pytest.raises(ValueError):
        forward_fill_targets(hourly, [1], exec_bars)


def test_maker_cost_model_validation():
    with pytest.raises(ValueError):
        MakerCostModel(
            name="bad", maker_fee_rate=Decimal("0"),
            touch_fill_fraction=Decimal("1.5"), adverse_bps=Decimal("0"),
        )
    with pytest.raises(ValueError):
        MakerCostModel(
            name="bad", maker_fee_rate=Decimal("0"), touch_fill_fraction=Decimal("1"),
            adverse_bps=Decimal("0"), participation_cap=Decimal("0"),
        )
    with pytest.raises(ValueError):
        simulate_maker([flat(0)], [1, 2])


def test_participation_cap_throttles_fills_per_bar():
    # Through-fill would take qty 1.0 in one bar; cap 1% of volume (10) = 0.1/bar.
    costs = MakerCostModel(
        name="cap", maker_fee_rate=Decimal("0"), touch_fill_fraction=Decimal("1"),
        adverse_bps=Decimal("0"), max_rest_bars=20, participation_cap=Decimal("0.01"),
    )
    bars = [flat(0)] + [bar(i, 100, 100, 99, 100) for i in range(1, 6)]
    res = simulate_maker(bars, [1] * 6, costs=costs)
    assert res.quantity_filled == Decimal("0.5")  # 5 bars x 0.1 cap
    assert res.sim.ledger.position("BTCUSDT").quantity == Decimal("0.5")


def test_engine_streaming_matches_batch():
    from quant_lab.backtest.maker import MakerEngine
    from quant_lab.data.synthetic import synthetic_bars

    bars = synthetic_bars(300, seed=21)
    targets = [1 if i > 50 else 0 for i in range(300)]
    targets = [(-1 if i > 200 else t) for i, t in enumerate(targets)]
    batch = simulate_maker(bars, targets, costs=MAKER_BASE)
    engine = MakerEngine(costs=MAKER_BASE, instrument="BTCUSDT")
    for b, t in zip(bars, targets, strict=True):
        engine.on_bar(b, t)
    streamed = engine.result()
    assert streamed.sim.total_fees == batch.sim.total_fees
    assert streamed.sim.realized_pnl == batch.sim.realized_pnl
    assert streamed.orders_posted == batch.orders_posted
    assert streamed.quantity_filled == batch.quantity_filled
