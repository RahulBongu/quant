"""Phase 5: risk gateway fail-closed behaviour + order state machine."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant_lab.execution.orders import InvalidTransition, OrderManager, OrderState
from quant_lab.risk.gateway import (
    OrderIntent,
    PortfolioState,
    RiskConfig,
    RiskGateway,
)

T0 = datetime(2024, 1, 1, tzinfo=UTC)


def config(**over):
    base = dict(
        max_order_notional=Decimal("10000"),
        max_gross_notional=Decimal("50000"),
        max_per_instrument_notional=Decimal("20000"),
        max_leverage=Decimal("2"),
        daily_loss_limit=Decimal("1000"),
        max_drawdown=Decimal("2000"),
        allowed_instruments=frozenset({"BTCUSDT", "ETHUSDT"}),
        max_staleness_seconds=300.0,
        account_equity=Decimal("100000"),
    )
    base.update(over)
    return RiskConfig(**base)


def state(**over):
    base = dict(
        positions_notional={},
        day_start_equity=Decimal("100000"),
        peak_equity=Decimal("100000"),
        current_equity=Decimal("100000"),
        last_bar_ts=T0,
    )
    base.update(over)
    return PortfolioState(**base)


def intent(**over):
    base = dict(
        strategy_id="s1",
        instrument="BTCUSDT",
        side="BUY",
        quantity=Decimal("0.1"),
        reference_price=Decimal("50000"),
        client_order_id="c1",
        ts=T0,
    )
    base.update(over)
    return OrderIntent(**base)


def test_valid_intent_approved_and_duplicate_rejected():
    gw = RiskGateway(config())
    assert gw.evaluate(intent(), state(), now=T0).approved
    dup = gw.evaluate(intent(), state(), now=T0)
    assert dup.rejected and "duplicate" in dup.reasons[0]


def test_rejections():
    gw = RiskGateway(config())
    cases = [
        (intent(client_order_id="a", quantity=Decimal("1")), state(), "notional"),
        (intent(client_order_id="b", instrument="DOGEUSDT"), state(), "not allowed"),
        (intent(client_order_id="c", order_type="STOP"), state(), "order type"),
        (intent(client_order_id="d"), state(last_bar_ts=None), "no market data"),
        (
            intent(client_order_id="e"),
            state(last_bar_ts=T0 - timedelta(hours=2)),
            "stale",
        ),
        (
            intent(client_order_id="f"),
            state(current_equity=Decimal("98999")),  # 1001 daily loss
            "daily loss",
        ),
        (
            intent(client_order_id="g"),
            state(peak_equity=Decimal("102500"), current_equity=Decimal("100000")),
            "drawdown",
        ),
        (
            intent(client_order_id="h", quantity=Decimal("0.4"), side="BUY"),
            state(positions_notional={"BTCUSDT": Decimal("15000")}),
            "per-instrument",
        ),
    ]
    for it, st, needle in cases:
        decision = gw.evaluate(it, st, now=T0)
        assert decision.rejected, needle
        assert any(needle in r for r in decision.reasons), (needle, decision.reasons)


def test_kill_switch_and_fail_closed_config():
    gw = RiskGateway(config())
    gw.kill_switch.engage("test drill")
    assert gw.evaluate(intent(client_order_id="k1"), state(), now=T0).rejected
    assert gw.kill_switch.reset() is False  # manual confirmation required
    assert gw.kill_switch.reset(manual_confirmation=True) is True
    assert gw.evaluate(intent(client_order_id="k1"), state(), now=T0).approved

    bad = RiskGateway(config(max_order_notional=Decimal("-1")))
    decision = bad.evaluate(intent(client_order_id="k2"), state(), now=T0)
    assert decision.rejected and "invalid risk config" in decision.reasons[0]


def test_reducing_order_bypasses_loss_stop():
    gw = RiskGateway(config())
    st = state(current_equity=Decimal("98000"), positions_notional={"BTCUSDT": Decimal("5000")})
    dec = gw.evaluate(intent(client_order_id="r1", side="SELL", is_reducing=True), st, now=T0)
    assert dec.approved


def test_order_lifecycle_and_invalid_transitions():
    mgr = OrderManager()
    order = mgr.submit(intent(client_order_id="o1"))
    assert order.state == OrderState.SUBMITTED
    order.transition(OrderState.ACKNOWLEDGED)
    order.apply_fill(Decimal("0.04"))
    assert order.state == OrderState.PARTIALLY_FILLED
    order.apply_fill(Decimal("0.06"))
    assert order.state == OrderState.FILLED
    with pytest.raises(InvalidTransition):
        order.transition(OrderState.CANCELED)


def test_submit_idempotent_and_unknown_not_retried():
    mgr = OrderManager()
    first = mgr.submit(intent(client_order_id="dup"))
    second = mgr.submit(intent(client_order_id="dup"))
    assert first is second and len(mgr.orders) == 1
    mgr.mark_unknown("dup")
    with pytest.raises(InvalidTransition):
        mgr.retry("dup")


def test_reconcile_and_restart_recovery():
    mgr = OrderManager(max_retries=1)
    mgr.submit(intent(client_order_id="x1"))
    mgr.submit(intent(client_order_id="x2")).transition(OrderState.ACKNOWLEDGED)
    report = mgr.reconcile({"x1": "SUBMITTED", "x2": "FILLED"})
    assert not report.ok and report.mismatched == ["x2"]
    missing = mgr.reconcile({})
    assert not missing.ok and set(missing.missing_at_venue) == {"x1", "x2"}

    restored = OrderManager.restore(mgr.snapshot())
    assert restored.orders["x2"].state == OrderState.ACKNOWLEDGED
    assert restored.orders["x1"].quantity == Decimal("0.1")
    restored.orders["x1"].transition(OrderState.ACKNOWLEDGED)  # recovery continues


def test_overfill_rejected():
    mgr = OrderManager()
    order = mgr.submit(intent(client_order_id="of"))
    order.transition(OrderState.ACKNOWLEDGED)
    with pytest.raises(InvalidTransition):
        order.apply_fill(Decimal("999"))
