"""Paper runtime: replay/live-shaped bars -> risk gateway -> simulated
fills (Phase 6). No real orders are ever placed from this module.

A bar source yields bars; a pending approved intent executes at the
next bar's open (same timing contract as the backtest simulator).
Fault injection (stale feed, disconnect) is supported for drills:
on any feed fault the runtime stops opening new risk and records an
incident instead of continuing blindly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Protocol

from quant_lab.backtest.simulator import BASE, CostModel
from quant_lab.data.live_feed import FeedIntegrityError
from quant_lab.data.models import Bar
from quant_lab.execution.orders import OrderManager, OrderState
from quant_lab.portfolio.ledger import BUY, SELL, Fill, Ledger
from quant_lab.risk.gateway import OrderIntent, PortfolioState, RiskConfig, RiskGateway


class BarSource(Protocol):
    def __iter__(self):  # yields Bar
        ...


class ReplaySource:
    def __init__(self, bars: list[Bar], disconnect_at: int | None = None) -> None:
        self.bars = bars
        self.disconnect_at = disconnect_at

    def __iter__(self):
        for i, bar in enumerate(self.bars):
            if self.disconnect_at is not None and i == self.disconnect_at:
                raise ConnectionError("simulated feed disconnect (fault injection)")
            yield bar


class OnlineTargetFeed:
    """Targets computed online as bars arrive; warmup bars are flat.

    Implements the list protocol used by PaperRuntime, so the same runtime
    serves replay (precomputed list) and live polling (computed per bar).
    """

    def __init__(self, warmup: int, target_fn) -> None:
        self.warmup = warmup
        self.target_fn = target_fn
        self.bars: list[Bar] = []
        self.targets: list[int] = []

    def append(self, bar: Bar) -> int:
        self.bars.append(bar)
        target = 0 if len(self.bars) <= self.warmup else self.target_fn(self.bars)
        if not isinstance(target, int) or isinstance(target, bool) or target not in (-1, 0, 1):
            raise ValueError("online target must be an integer in {-1, 0, 1}")
        self.targets.append(target)
        return target

    def __len__(self) -> int:
        return len(self.targets)

    def __getitem__(self, idx: int) -> int:
        return self.targets[idx]


def tee_into(source, feed: OnlineTargetFeed):
    """Feed each yielded bar into the online target computation first."""
    for bar in source:
        feed.append(bar)
        yield bar


@dataclass
class PaperReport:
    fills: int = 0
    rejected_intents: int = 0
    rejection_reasons: list[str] = field(default_factory=list)
    incidents: list[str] = field(default_factory=list)
    realized_pnl: Decimal = Decimal("0")
    total_fees: Decimal = Decimal("0")
    total_funding: Decimal = Decimal("0")
    final_equity: Decimal = Decimal("0")
    stopped_on_fault: bool = False
    mode: str = "PAPER (simulated fills)"

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "fills": self.fills,
            "rejected_intents": self.rejected_intents,
            "rejection_reasons": self.rejection_reasons,
            "incidents": self.incidents,
            "realized_pnl": str(self.realized_pnl),
            "total_fees": str(self.total_fees),
            "total_funding": str(self.total_funding),
            "final_equity": str(self.final_equity),
            "stopped_on_fault": self.stopped_on_fault,
        }


class PaperRuntime:
    def __init__(
        self,
        risk_config: RiskConfig,
        *,
        costs: CostModel = BASE,
        base_quantity: Decimal = Decimal("1"),
    ) -> None:
        if (
            not isinstance(base_quantity, Decimal)
            or not base_quantity.is_finite()
            or base_quantity <= 0
        ):
            raise ValueError("base_quantity must be a finite positive Decimal")
        self.costs = costs
        self.base_quantity = base_quantity
        self.gateway = RiskGateway(risk_config)
        self.orders = OrderManager()
        self.ledger = Ledger()
        self.ledger.cash = Decimal("100000")

    def _state(self, bar: Bar, marks: dict[str, Decimal], *, stale: bool) -> PortfolioState:
        notionals = {
            inst: pos.quantity * marks.get(inst, bar.close)
            for inst, pos in self.ledger.positions.items()
        }
        last_ts = bar.ts - timedelta(hours=1) if stale else bar.ts
        equity_now = self.ledger.equity(marks)
        return PortfolioState(
            positions_notional=notionals,
            day_start_equity=getattr(self, "_day_start_equity", equity_now),
            peak_equity=getattr(self, "_peak_equity", equity_now),
            current_equity=equity_now,
            last_bar_ts=last_ts,
        )

    def run(
        self,
        source: BarSource,
        targets: list[int],
        *,
        instrument: str = "BTCUSDT",
        stale_at: set[int] | None = None,
    ) -> PaperReport:
        if any(
            not isinstance(t, int) or isinstance(t, bool) or t not in (-1, 0, 1) for t in targets
        ):
            raise ValueError("targets must be integers in {-1, 0, 1}")
        report = PaperReport()
        stale_at = stale_at or set()
        marks: dict[str, Decimal] = {}
        pending: OrderIntent | None = None
        day = None
        idx = -1
        try:
            bars_iter = iter(source)
            for bar in bars_iter:
                idx += 1
                marks[instrument] = bar.close
                if bar.ts.date() != day:
                    day = bar.ts.date()
                    self._day_start_equity = self.ledger.equity(marks)  # type: ignore[attr-defined]
                    self._peak_equity = self._day_start_equity  # type: ignore[attr-defined]
                equity_now = self.ledger.equity(marks)
                self._peak_equity = max(self._peak_equity, equity_now)  # type: ignore[attr-defined]
                # 1) Execute pending approved intent at this bar's open.
                if pending is not None:
                    adj = (self.costs.spread_bps / 2 + self.costs.slippage_bps) / Decimal("10000")
                    if pending.side == BUY:
                        price = bar.open * (1 + adj)
                    else:
                        price = bar.open / (1 + adj)
                    fee = pending.quantity * price * self.costs.taker_fee_rate
                    order = self.orders.submit(pending)
                    order.transition(OrderState.ACKNOWLEDGED, "paper ack")
                    order.apply_fill(pending.quantity)
                    self.ledger.apply_fill(
                        Fill(
                            ts=bar.ts,
                            instrument=instrument,
                            side=pending.side,
                            quantity=pending.quantity,
                            price=price,
                            fee=fee,
                            client_order_id=pending.client_order_id,
                        )
                    )
                    report.fills += 1
                    pending = None
                # 2) Decide from this bar's target (known at its close).
                if idx < len(targets):
                    desired = targets[idx]
                    pos = self.ledger.position(instrument)
                    actual_quantity = pos.quantity / self.base_quantity
                    if actual_quantity != actual_quantity.to_integral_value():
                        raise ValueError("position is not an integral number of base units")
                    actual_units = int(actual_quantity)
                    # Account for a pending intent already approved.
                    if pending is not None:
                        actual_units = desired
                    if desired != actual_units:
                        side = BUY if desired > actual_units else SELL
                        qty = abs(Decimal(desired - actual_units)) * self.base_quantity
                        intent = OrderIntent(
                            strategy_id="paper-replay",
                            instrument=instrument,
                            side=side,
                            quantity=qty,
                            reference_price=bar.close,
                            client_order_id=f"paper-{idx}-{side}",
                            ts=bar.ts,
                        )
                        state = self._state(bar, marks, stale=idx in stale_at)
                        decision = self.gateway.evaluate(intent, state, now=bar.ts)
                        if decision.approved:
                            pending = intent
                        else:
                            report.rejected_intents += 1
                            report.rejection_reasons.extend(decision.reasons)
                self.ledger.record_equity(bar.ts, marks)
        except (FeedIntegrityError, OSError) as exc:
            report.stopped_on_fault = True
            report.incidents.append(f"feed fault at bar {idx}: {exc}")
            self.gateway.kill_switch.engage("feed disconnect during paper run")
        report.realized_pnl = self.ledger.realized_pnl
        report.total_fees = self.ledger.total_fees
        report.total_funding = self.ledger.total_funding
        report.final_equity = (
            self.ledger.equity_curve[-1][1] if self.ledger.equity_curve else self.ledger.cash
        )
        return report
