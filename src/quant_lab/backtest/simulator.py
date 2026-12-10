"""Event-driven simulator with execution-aware costs (Phase 3).

Timing contract (anti-look-ahead): a target change decided on bar t
(close-known information) executes at bar t+1's open. Costs: taker fee,
half-spread + slippage bps applied to the execution price, periodic
funding on open notional, and an optional deterministic partial-fill
fraction. Optimistic/base/pessimistic presets make cost sensitivity
explicit; a strategy whose edge only exists under optimistic costs
must not be promoted.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from quant_lab.data.models import Bar
from quant_lab.portfolio.ledger import BUY, SELL, Fill, FundingPayment, Ledger, max_drawdown


@dataclass(frozen=True)
class CostModel:
    name: str
    taker_fee_rate: Decimal  # fraction of notional
    spread_bps: Decimal
    slippage_bps: Decimal
    funding_rate_per_interval: Decimal  # fraction of notional per interval
    funding_interval_bars: int = 480  # e.g. 8h on 1-minute bars
    fill_fraction: Decimal = Decimal("1")  # deterministic partial fills

    def __post_init__(self) -> None:
        if not (Decimal("0") < self.fill_fraction <= Decimal("1")):
            raise ValueError("fill_fraction must be in (0, 1]")
        for label, value in (
            ("taker_fee_rate", self.taker_fee_rate),
            ("spread_bps", self.spread_bps),
            ("slippage_bps", self.slippage_bps),
            ("funding_rate_per_interval", self.funding_rate_per_interval),
        ):
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise ValueError(f"{label} must be a finite non-negative Decimal")
        if self.funding_interval_bars < 0:
            raise ValueError("funding_interval_bars must be >= 0")
        if not self.name.strip():
            raise ValueError("cost model name must be non-empty")


OPTIMISTIC = CostModel("optimistic", Decimal("0.0002"), Decimal("1"), Decimal("0"), Decimal("0"))
BASE = CostModel("base", Decimal("0.0005"), Decimal("5"), Decimal("2"), Decimal("0.0001"))
PESSIMISTIC = CostModel(
    "pessimistic", Decimal("0.001"), Decimal("15"), Decimal("10"), Decimal("0.0003")
)


@dataclass(frozen=True)
class SimResult:
    cost_model: str
    ledger: Ledger
    num_fills: int
    total_fees: Decimal
    total_funding: Decimal
    realized_pnl: Decimal
    final_equity: Decimal
    max_drawdown_amount: Decimal
    turnover_notional: Decimal

    @property
    def total_costs(self) -> Decimal:
        return self.total_fees - self.total_funding


def _exec_price(bar: Bar, side: str, costs: CostModel) -> Decimal:
    adj_bps = costs.spread_bps / 2 + costs.slippage_bps
    factor = Decimal("1") + adj_bps / Decimal("10000")
    if side == BUY:
        return bar.open * factor
    return bar.open / factor


def simulate(
    bars: list[Bar],
    targets: list[int],
    *,
    costs: CostModel = BASE,
    base_quantity: Decimal = Decimal("1"),
    instrument: str | None = None,
) -> SimResult:
    """Run targets (one per bar) through the cost-aware simulator."""
    if len(bars) != len(targets):
        raise ValueError("targets must align 1:1 with bars")
    if any(not isinstance(t, int) or isinstance(t, bool) or t not in (-1, 0, 1) for t in targets):
        raise ValueError("targets must be integers in {-1, 0, 1}")
    if (
        not isinstance(base_quantity, Decimal)
        or not base_quantity.is_finite()
        or base_quantity <= 0
    ):
        raise ValueError("base_quantity must be a finite positive Decimal")
    inst = instrument or (bars[0].instrument if bars else "BTCUSDT")
    ledger = Ledger()
    ledger.cash = Decimal("100000")
    turnover = Decimal("0")

    for i, bar in enumerate(bars):
        # Execute the target decided on the previous bar at this bar's open.
        # Delta is vs the actual position, so a partial fill leaves a
        # remainder that is retried on the next bar if the target persists.
        if i > 0:
            desired = targets[i - 1]
            pos = ledger.position(inst)
            actual_units = pos.quantity / base_quantity if base_quantity else Decimal("0")
            delta_units = Decimal(desired) - actual_units
            if delta_units != 0:
                side = BUY if delta_units > 0 else SELL
                qty = abs(delta_units) * base_quantity * costs.fill_fraction
                price = _exec_price(bar, side, costs)
                fee = qty * price * costs.taker_fee_rate
                ledger.apply_fill(
                    Fill(
                        ts=bar.ts,
                        instrument=inst,
                        side=side,
                        quantity=qty,
                        price=price,
                        fee=fee,
                        client_order_id=f"sim-{i}-{side}",
                    )
                )
                turnover += qty * price
        # Funding on open position at interval boundaries (long pays when
        # funding_rate > 0, short receives).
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

    final = ledger.equity_curve[-1][1] if ledger.equity_curve else ledger.cash
    dd = max_drawdown([v for _, v in ledger.equity_curve])
    return SimResult(
        cost_model=costs.name,
        ledger=ledger,
        num_fills=len(ledger.fills),
        total_fees=ledger.total_fees,
        total_funding=ledger.total_funding,
        realized_pnl=ledger.realized_pnl,
        final_equity=final,
        max_drawdown_amount=dd,
        turnover_notional=turnover,
    )


def chronological_split(
    bars: list[Bar], train_end: int, validation_end: int
) -> dict[str, list[Bar]]:
    """Chronological train/validation/holdout split (never shuffled)."""
    if not (0 < train_end < validation_end <= len(bars)):
        raise ValueError("require 0 < train_end < validation_end <= len(bars)")
    return {
        "train": bars[:train_end],
        "validation": bars[train_end:validation_end],
        "holdout": bars[validation_end:],
    }


class HoldoutGuard:
    """Single-use holdout: evaluating twice invalidates it loudly."""

    def __init__(self) -> None:
        self._used = False

    @property
    def used(self) -> bool:
        return self._used

    def evaluate_once(self, fn):
        if self._used:
            raise RuntimeError("holdout already evaluated; repeated checks invalidate it")
        self._used = True
        return fn()
