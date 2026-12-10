"""Trade ledger: positions, realized/unrealized P&L, fees, funding (Phase 3).

Average-cost accounting per instrument. All money/quantity maths uses
Decimal. Funding payments are recorded as explicit ledger events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from quant_lab.data.models import ensure_utc

BUY = "BUY"
SELL = "SELL"


@dataclass(frozen=True)
class Fill:
    ts: datetime
    instrument: str
    side: str  # BUY | SELL
    quantity: Decimal  # > 0, unsigned; side carries direction
    price: Decimal
    fee: Decimal = Decimal("0")
    client_order_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "ts", ensure_utc(self.ts))
        if self.side not in (BUY, SELL):
            raise ValueError(f"invalid side {self.side!r}")
        if (
            not isinstance(self.quantity, Decimal)
            or not self.quantity.is_finite()
            or self.quantity <= 0
            or not isinstance(self.price, Decimal)
            or not self.price.is_finite()
            or self.price <= 0
            or not isinstance(self.fee, Decimal)
            or not self.fee.is_finite()
        ):
            # Fee may be negative: maker rebates are booked as negative fees.
            raise ValueError(
                "fill quantity/price must be finite positive Decimals; fee must be finite"
            )
        if not self.instrument.strip():
            raise ValueError("fill instrument must be non-empty")


@dataclass(frozen=True)
class FundingPayment:
    ts: datetime
    instrument: str
    amount: Decimal  # signed cashflow to the account (negative = paid out)


@dataclass
class Position:
    instrument: str
    quantity: Decimal = Decimal("0")  # signed: + long, - short
    avg_price: Decimal = Decimal("0")

    @property
    def is_flat(self) -> bool:
        return self.quantity == 0


@dataclass
class Ledger:
    cash: Decimal = Decimal("0")
    positions: dict[str, Position] = field(default_factory=dict)
    realized_pnl: Decimal = Decimal("0")
    total_fees: Decimal = Decimal("0")
    total_funding: Decimal = Decimal("0")
    fills: list[Fill] = field(default_factory=list)
    funding: list[FundingPayment] = field(default_factory=list)
    equity_curve: list[tuple[datetime, Decimal]] = field(default_factory=list)

    def position(self, instrument: str) -> Position:
        return self.positions.setdefault(instrument, Position(instrument))

    def apply_fill(self, fill: Fill) -> Decimal:
        """Apply a fill; returns realized P&L produced by this fill (ex-fee)."""
        pos = self.position(fill.instrument)
        signed = fill.quantity if fill.side == BUY else -fill.quantity
        realized = Decimal("0")
        if pos.is_flat:
            pos.quantity = signed
            pos.avg_price = fill.price
        elif (pos.quantity > 0) == (signed > 0):
            total_qty = abs(pos.quantity) + abs(signed)
            pos.avg_price = (
                abs(pos.quantity) * pos.avg_price + abs(signed) * fill.price
            ) / total_qty
            pos.quantity += signed
        else:
            closing = min(abs(pos.quantity), abs(signed))
            direction = Decimal("1") if pos.quantity > 0 else Decimal("-1")
            realized = direction * closing * (fill.price - pos.avg_price)
            pos.quantity += signed
            if pos.quantity == 0:
                pos.avg_price = Decimal("0")
            elif (pos.quantity > 0) != (pos.quantity - signed > 0):
                pos.avg_price = fill.price  # flipped: remainder opens new side
        self.cash -= signed * fill.price  # buy spends cash, sell receives
        self.cash -= fill.fee
        self.realized_pnl += realized - fill.fee
        self.total_fees += fill.fee
        self.fills.append(fill)
        return realized

    def apply_funding(self, payment: FundingPayment) -> None:
        self.cash += payment.amount
        self.total_funding += payment.amount
        self.funding.append(payment)

    def unrealized_pnl(self, instrument: str, mark_price: Decimal) -> Decimal:
        pos = self.position(instrument)
        if pos.is_flat:
            return Decimal("0")
        return pos.quantity * (mark_price - pos.avg_price)

    def equity(self, marks: dict[str, Decimal]) -> Decimal:
        """Cash + mark-to-market of open positions.

        Every open position must have a finite mark; omitting one would
        silently understate equity, so this fails closed.
        """
        total = self.cash
        for inst, pos in self.positions.items():
            if pos.is_flat:
                continue
            if inst not in marks:
                raise ValueError(f"missing mark for open position: {inst}")
            mark = marks[inst]
            if not isinstance(mark, Decimal) or not mark.is_finite() or mark <= 0:
                raise ValueError(f"invalid mark for {inst}: {mark!r}")
            total += pos.quantity * mark
        return total

    def record_equity(self, ts: datetime, marks: dict[str, Decimal]) -> Decimal:
        value = self.equity(marks)
        self.equity_curve.append((ensure_utc(ts), value))
        return value

    def daily_pnl(self) -> dict[str, Decimal]:
        """Realized P&L change per UTC date derived from the equity curve."""
        out: dict[str, Decimal] = {}
        prev: Decimal | None = None
        for ts, value in self.equity_curve:
            day = ts.date().isoformat()
            if prev is not None:
                out[day] = out.get(day, Decimal("0")) + (value - prev)
            prev = value
        return out


def max_drawdown(equity_values: list[Decimal]) -> Decimal:
    """Largest peak-to-trough decline (absolute currency amount)."""
    peak: Decimal | None = None
    worst = Decimal("0")
    for value in equity_values:
        if peak is None or value > peak:
            peak = value
        if peak is not None:
            worst = max(worst, peak - value)
    return worst
