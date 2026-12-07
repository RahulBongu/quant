"""Maker/limit-order execution simulator (Phase 3b extension).

Decisions arrive on a slow timeline (e.g. hourly targets forward-filled
to 1m execution bars). To change position the simulator posts a LIMIT
order at the decision bar's close (optionally offset_cushioned) that
rests up to max_rest_bars:

- trades-through (bar low < buy limit): full fill at the limit price
- touch only (bar low == limit): partial fill = touch_fill_fraction of
  the remainder (queue uncertainty), geometrically decaying
- expiry: unfilled remainder cancelled; the next decision may repost

Costs are explicit scenarios, not assumptions: maker fee (may be a
negative rebate), an adverse-selection haircut in bps charged per fill
(you get filled when the market moves against you), funding on the
480-bar (8h@1m) cadence, and price offset behind the touch. Orders never
fill on the bar they were posted (posted at its close) — the same
next-bar contract as the taker simulator.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from quant_lab.backtest.simulator import SimResult
from quant_lab.data.models import Bar
from quant_lab.portfolio.ledger import BUY, SELL, Fill, FundingPayment, Ledger, max_drawdown


@dataclass(frozen=True)
class MakerCostModel:
    name: str
    maker_fee_rate: Decimal  # fraction of notional; negative = rebate
    touch_fill_fraction: Decimal  # in [0, 1]
    adverse_bps: Decimal  # extra slippage-like haircut per fill
    price_offset_bps: Decimal = Decimal("0")  # post this far behind close
    max_rest_bars: int = 60  # expiry in execution bars
    funding_rate_per_interval: Decimal = Decimal("0.0001")
    funding_interval_bars: int = 480

    def __post_init__(self) -> None:
        if not (Decimal("0") <= self.touch_fill_fraction <= Decimal("1")):
            raise ValueError("touch_fill_fraction must be in [0, 1]")
        if self.max_rest_bars < 1:
            raise ValueError("max_rest_bars must be >= 1")


MAKER_OPTIMISTIC = MakerCostModel(
    name="maker-optimistic",
    maker_fee_rate=Decimal("-0.0001"),
    touch_fill_fraction=Decimal("1"),
    adverse_bps=Decimal("0"),
)
MAKER_BASE = MakerCostModel(
    name="maker-base",
    maker_fee_rate=Decimal("0"),
    touch_fill_fraction=Decimal("0.5"),
    adverse_bps=Decimal("2"),
)
MAKER_PESSIMISTIC = MakerCostModel(
    name="maker-pessimistic",
    maker_fee_rate=Decimal("0"),
    touch_fill_fraction=Decimal("0"),
    adverse_bps=Decimal("5"),
    price_offset_bps=Decimal("2.5"),
    funding_rate_per_interval=Decimal("0.0003"),
)


@dataclass
class _Resting:
    side: str
    limit_price: Decimal
    quantity: Decimal  # remaining
    posted_at: int
    expiry: int


@dataclass(frozen=True)
class MakerResult:
    sim: SimResult
    orders_posted: int
    orders_fully_filled: int
    orders_expired: int
    quantity_filled: Decimal


def forward_fill_targets(
    hourly_bars: list[Bar],
    hourly_targets: list[int],
    exec_bars: list[Bar],
    target_minutes: int = 60,
) -> list[int]:
    """Last completed hourly target active at each execution bar open."""
    if len(hourly_bars) != len(hourly_targets):
        raise ValueError("hourly bars/targets length mismatch")
    closes = [b.ts + timedelta(minutes=target_minutes) for b in hourly_bars]
    out: list[int] = []
    for bar in exec_bars:
        idx = bisect_right(closes, bar.ts) - 1
        out.append(hourly_targets[idx] if idx >= 0 else 0)
    return out


def simulate_maker(
    bars: list[Bar],
    targets: list[int],
    *,
    costs: MakerCostModel = MAKER_BASE,
    base_quantity: Decimal = Decimal("1"),
    instrument: str | None = None,
) -> MakerResult:
    """Run decisions through resting limit orders on execution bars."""
    if len(bars) != len(targets):
        raise ValueError("targets must align 1:1 with bars")
    inst = instrument or (bars[0].instrument if bars else "BTCUSDT")
    ledger = Ledger()
    ledger.cash = Decimal("100000")
    turnover = Decimal("0")
    resting: _Resting | None = None
    posted = filled_full = expired = 0
    qty_filled = Decimal("0")

    def _apply(side: str, qty: Decimal, price: Decimal, ts) -> None:
        nonlocal turnover, qty_filled
        fee = qty * price * costs.maker_fee_rate
        fee += qty * price * costs.adverse_bps / Decimal("10000")
        ledger.apply_fill(
            Fill(
                ts=ts,
                instrument=inst,
                side=side,
                quantity=qty,
                price=price,
                fee=fee,
                client_order_id=f"maker-{len(ledger.fills)}-{side}",
            )
        )
        turnover += qty * price
        qty_filled += qty

    for i, bar in enumerate(bars):
        # 1) Resting order vs this bar (never on its posting bar).
        if resting is not None and i > resting.posted_at:
            if resting.side == BUY:
                through, touch = bar.low < resting.limit_price, bar.low == resting.limit_price
            else:
                through, touch = bar.high > resting.limit_price, bar.high == resting.limit_price
            fill_qty = Decimal("0")
            if through:
                fill_qty = resting.quantity
            elif touch:
                fill_qty = resting.quantity * costs.touch_fill_fraction
            if fill_qty > 0:
                _apply(resting.side, fill_qty, resting.limit_price, bar.ts)
                resting.quantity -= fill_qty
                if resting.quantity == 0:
                    filled_full += 1
                    resting = None
        # 2) Funding on open position (480 exec bars = 8h at 1m).
        if costs.funding_interval_bars > 0 and (i + 1) % costs.funding_interval_bars == 0:
            pos = ledger.position(inst)
            if not pos.is_flat:
                notional = abs(pos.quantity) * bar.close
                amount = (
                    -notional
                    * costs.funding_rate_per_interval
                    * (Decimal("1") if pos.quantity > 0 else Decimal("-1"))
                )
                ledger.apply_funding(FundingPayment(bar.ts, inst, amount))
        ledger.record_equity(bar.ts, {inst: bar.close})
        # 3) Expiry, then decision at this bar's close.
        if resting is not None and i >= resting.expiry:
            expired += 1
            resting = None
        desired = Decimal(targets[i])
        pos = ledger.position(inst)
        pos_units = pos.quantity / base_quantity if base_quantity else Decimal("0")
        resting_units = Decimal("0")
        if resting is not None:
            resting_units = (resting.quantity / base_quantity) * (
                Decimal("1") if resting.side == BUY else Decimal("-1")
            )
        gap = desired - (pos_units + resting_units)
        if resting is not None and gap == 0:
            pass  # resting order exactly satisfies the target
        elif resting is not None and (resting_units > 0) != (gap > 0) and gap != 0:
            # Target moved against the resting side: cancel, may repost.
            resting = None
            gap = desired - pos_units
            if gap != 0:
                resting, posted = _post(
                    costs, gap, base_quantity, bar, i
                ), posted + 1
        elif resting is None and gap != 0:
            resting, posted = _post(costs, gap, base_quantity, bar, i), posted + 1
        # else: resting exists and still points the right way; let it work.
    final = ledger.equity_curve[-1][1] if ledger.equity_curve else ledger.cash
    dd = max_drawdown([v for _, v in ledger.equity_curve])
    return MakerResult(
        sim=SimResult(
            cost_model=costs.name,
            ledger=ledger,
            num_fills=len(ledger.fills),
            total_fees=ledger.total_fees,
            total_funding=ledger.total_funding,
            realized_pnl=ledger.realized_pnl,
            final_equity=final,
            max_drawdown_amount=dd,
            turnover_notional=turnover,
        ),
        orders_posted=posted,
        orders_fully_filled=filled_full,
        orders_expired=expired,
        quantity_filled=qty_filled,
    )


def _post(
    costs: MakerCostModel, gap: Decimal, base_quantity: Decimal, bar: Bar, i: int
) -> _Resting:
    side = BUY if gap > 0 else SELL
    offset = costs.price_offset_bps / Decimal("10000")
    if side == BUY:
        limit_price = bar.close * (1 - offset)
    else:
        limit_price = bar.close * (1 + offset)
    return _Resting(
        side=side,
        limit_price=limit_price,
        quantity=abs(gap) * base_quantity,
        posted_at=i,
        expiry=i + costs.max_rest_bars,
    )
