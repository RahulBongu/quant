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
    participation_cap: Decimal | None = None  # max fraction of bar volume fillable per bar
    funding_rate_per_interval: Decimal = Decimal("0.0001")
    funding_interval_bars: int = 480

    def __post_init__(self) -> None:
        if not (Decimal("0") <= self.touch_fill_fraction <= Decimal("1")):
            raise ValueError("touch_fill_fraction must be in [0, 1]")
        if self.max_rest_bars < 1:
            raise ValueError("max_rest_bars must be >= 1")
        if self.participation_cap is not None and self.participation_cap <= 0:
            raise ValueError("participation_cap must be > 0 when set")
        for label, value in (
            ("maker_fee_rate", self.maker_fee_rate),
            ("adverse_bps", self.adverse_bps),
            ("price_offset_bps", self.price_offset_bps),
            ("funding_rate_per_interval", self.funding_rate_per_interval),
        ):
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{label} must be a finite Decimal")
        if self.adverse_bps < 0 or self.price_offset_bps < 0 or self.funding_rate_per_interval < 0:
            raise ValueError("adverse/offset/funding costs must be non-negative")
        if self.funding_interval_bars < 0:
            raise ValueError("funding_interval_bars must be >= 0")
        if not self.name.strip():
            raise ValueError("maker cost model name must be non-empty")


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


class MakerEngine:
    """Streaming maker state machine (batch simulate_maker uses this too).

    Feed execution bars one at a time with the currently-active target;
    fills/decisions happen exactly as in the batch simulator.
    """

    def __init__(
        self,
        costs: MakerCostModel = MAKER_BASE,
        instrument: str = "BTCUSDT",
        base_quantity: Decimal = Decimal("1"),
    ) -> None:
        if (
            not isinstance(base_quantity, Decimal)
            or not base_quantity.is_finite()
            or base_quantity <= 0
        ):
            raise ValueError("base_quantity must be a finite positive Decimal")
        if not instrument.strip():
            raise ValueError("instrument must be non-empty")
        self.costs = costs
        self.instrument = instrument
        self.base_quantity = base_quantity
        self.ledger = Ledger()
        self.ledger.cash = Decimal("100000")
        self.resting: _Resting | None = None
        self.turnover = Decimal("0")
        self.qty_filled = Decimal("0")
        self.orders_posted = 0
        self.orders_fully_filled = 0
        self.orders_expired = 0
        self._idx = -1

    def _apply(self, side: str, qty: Decimal, price: Decimal, ts) -> None:
        fee = qty * price * self.costs.maker_fee_rate
        fee += qty * price * self.costs.adverse_bps / Decimal("10000")
        self.ledger.apply_fill(
            Fill(
                ts=ts,
                instrument=self.instrument,
                side=side,
                quantity=qty,
                price=price,
                fee=fee,
                client_order_id=f"maker-{len(self.ledger.fills)}-{side}",
            )
        )
        self.turnover += qty * price
        self.qty_filled += qty

    def on_bar(self, bar: Bar, target_units: int) -> None:
        if (
            not isinstance(target_units, int)
            or isinstance(target_units, bool)
            or target_units not in (-1, 0, 1)
        ):
            raise ValueError("target_units must be an integer in {-1, 0, 1}")
        self._idx += 1
        i = self._idx
        costs = self.costs
        # 1) Resting order vs this bar (never on its posting bar).
        if self.resting is not None and i > self.resting.posted_at:
            r = self.resting
            if r.side == BUY:
                through, touch = bar.low < r.limit_price, bar.low == r.limit_price
            else:
                through, touch = bar.high > r.limit_price, bar.high == r.limit_price
            fill_qty = Decimal("0")
            if through:
                fill_qty = r.quantity
            elif touch:
                fill_qty = r.quantity * costs.touch_fill_fraction
            if fill_qty > 0 and costs.participation_cap is not None:
                cap = costs.participation_cap * bar.volume
                if fill_qty > cap:
                    fill_qty = cap
            if fill_qty > 0:
                self._apply(r.side, fill_qty, r.limit_price, bar.ts)
                r.quantity -= fill_qty
                if r.quantity == 0:
                    self.orders_fully_filled += 1
                    self.resting = None
        # 2) Funding on open position.
        if costs.funding_interval_bars > 0 and (i + 1) % costs.funding_interval_bars == 0:
            pos = self.ledger.position(self.instrument)
            if not pos.is_flat:
                notional = abs(pos.quantity) * bar.close
                amount = (
                    -notional
                    * costs.funding_rate_per_interval
                    * (Decimal("1") if pos.quantity > 0 else Decimal("-1"))
                )
                self.ledger.apply_funding(FundingPayment(bar.ts, self.instrument, amount))
        self.ledger.record_equity(bar.ts, {self.instrument: bar.close})
        # 3) Expiry, then decision at this bar's close.
        if self.resting is not None and i >= self.resting.expiry:
            self.orders_expired += 1
            self.resting = None
        desired = Decimal(target_units)
        pos = self.ledger.position(self.instrument)
        pos_units = pos.quantity / self.base_quantity if self.base_quantity else Decimal("0")
        resting_units = Decimal("0")
        if self.resting is not None:
            resting_units = (self.resting.quantity / self.base_quantity) * (
                Decimal("1") if self.resting.side == BUY else Decimal("-1")
            )
        gap = desired - (pos_units + resting_units)
        if self.resting is not None and gap == 0:
            pass  # resting order exactly satisfies the target
        elif self.resting is not None and (resting_units > 0) != (gap > 0) and gap != 0:
            self.resting = None  # target moved against resting side: cancel
            gap = desired - pos_units
            if gap != 0:
                self.resting = _post(costs, gap, self.base_quantity, bar, i)
                self.orders_posted += 1
        elif self.resting is None and gap != 0:
            self.resting = _post(costs, gap, self.base_quantity, bar, i)
            self.orders_posted += 1
        # else: resting exists and still points the right way; let it work.

    def result(self) -> MakerResult:
        final = (
            self.ledger.equity_curve[-1][1] if self.ledger.equity_curve else self.ledger.cash
        )
        dd = max_drawdown([v for _, v in self.ledger.equity_curve])
        return MakerResult(
            sim=SimResult(
                cost_model=self.costs.name,
                ledger=self.ledger,
                num_fills=len(self.ledger.fills),
                total_fees=self.ledger.total_fees,
                total_funding=self.ledger.total_funding,
                realized_pnl=self.ledger.realized_pnl,
                final_equity=final,
                max_drawdown_amount=dd,
                turnover_notional=self.turnover,
            ),
            orders_posted=self.orders_posted,
            orders_fully_filled=self.orders_fully_filled,
            orders_expired=self.orders_expired,
            quantity_filled=self.qty_filled,
        )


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
    if any(not isinstance(t, int) or isinstance(t, bool) or t not in (-1, 0, 1) for t in targets):
        raise ValueError("targets must be integers in {-1, 0, 1}")
    inst = instrument or (bars[0].instrument if bars else "BTCUSDT")
    engine = MakerEngine(costs=costs, instrument=inst, base_quantity=base_quantity)
    for bar, target in zip(bars, targets, strict=True):
        engine.on_bar(bar, target)
    return engine.result()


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
