"""Resting-limit order lifecycle against Binance Spot Testnet (fake funds).

Unlike the paper session, fills here are venue truth: every fill is read
back from the exchange (``executedQty``/``cummulativeQuoteQty``), never
simulated. The runner owns exactly one resting order at a time, mirroring
the maker simulator's state machine (post at decision, cancel on side
conflict, expire after N bars), but the venue decides what actually fills.

Safety posture: uncertain venue state trips a guard instead of guessing;
callers must fail closed, cancel what they can, and stop opening risk.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from quant_lab.execution.binance_testnet import (
    BinanceTestnetClient,
    TestnetAPIError,
    TestnetError,
)

BUY = "BUY"
SELL = "SELL"
TERMINAL_STATUSES = frozenset({"FILLED", "CANCELED", "EXPIRED", "REJECTED"})
CLIENT_ID_PREFIX = "ql-"


@dataclass
class RunnerStats:
    orders_posted: int = 0
    orders_fully_filled: int = 0
    orders_canceled: int = 0
    orders_expired: int = 0
    fills: int = 0
    quantity_filled: Decimal = Decimal("0")


@dataclass
class RestingOrder:
    client_order_id: str
    venue_order_id: int | None
    side: str
    limit_price: Decimal
    quantity: Decimal
    posted_bar: int
    filled_quantity: Decimal = Decimal("0")
    cum_quote: Decimal = Decimal("0")
    status: str = "NEW"


@dataclass
class TestnetOrderRunner:
    __test__ = False  # not a pytest test class

    client: BinanceTestnetClient
    symbol: str
    max_rest_bars: int = 60
    position: Decimal = Decimal("0")
    resting: RestingOrder | None = None
    stats: RunnerStats = field(default_factory=RunnerStats)
    events: list[dict] = field(default_factory=list)
    guard_tripped: str | None = None

    def __post_init__(self) -> None:
        if self.max_rest_bars < 1:
            raise ValueError("max_rest_bars must be >= 1")

    def _event(self, event_type: str, ts: datetime, **fields) -> dict:
        event = {"type": event_type, "ts": ts.isoformat(), **fields}
        self.events.append(event)
        return event

    @property
    def working_quantity(self) -> Decimal:
        """Signed quantity still resting at the venue."""
        if self.resting is None:
            return Decimal("0")
        remaining = self.resting.quantity - self.resting.filled_quantity
        if remaining <= 0:
            return Decimal("0")
        return remaining if self.resting.side == BUY else -remaining

    def place(
        self,
        *,
        side: str,
        limit_price: Decimal,
        quantity: Decimal,
        ts: datetime,
        bar_index: int,
        client_order_id: str,
    ) -> list[dict]:
        """Post one limit order; idempotently adopt a duplicate ID."""
        if self.resting is not None:
            raise TestnetError("refusing to post: an order is already resting")
        side = side.upper()
        if side not in (BUY, SELL):
            raise ValueError(f"invalid side {side!r}")
        if quantity <= 0 or limit_price <= 0:
            raise ValueError("quantity and limit_price must be positive")
        events: list[dict] = []
        try:
            response = self.client.place_limit_order(
                symbol=self.symbol,
                side=side,
                quantity=quantity,
                price=limit_price,
                client_order_id=client_order_id,
            )
        except TestnetAPIError as exc:
            # -2010 duplicate ID: the order may already exist from an earlier
            # uncertain attempt. Adopt venue truth instead of blind retry.
            if exc.code != -2010:
                raise
            response = self.client.get_order(self.symbol, client_order_id=client_order_id)
            events.append(
                self._event(
                    "order_adopted",
                    ts,
                    client_order_id=client_order_id,
                    reason="duplicate client order id reconciled against venue",
                )
            )
        order_id = response.get("orderId")
        self.resting = RestingOrder(
            client_order_id=client_order_id,
            venue_order_id=int(order_id) if order_id is not None else None,
            side=str(response.get("side", side)).upper(),
            limit_price=Decimal(str(response.get("price", limit_price))),
            quantity=Decimal(str(response.get("origQty", quantity))),
            posted_bar=bar_index,
            status=str(response.get("status", "NEW")),
        )
        self.stats.orders_posted += 1
        events.append(
            self._event(
                "order_placed",
                ts,
                client_order_id=client_order_id,
                venue_order_id=self.resting.venue_order_id,
                side=side,
                quantity=str(quantity),
                limit_price=str(limit_price),
                status=self.resting.status,
            )
        )
        events.extend(self._apply_status(response, ts))
        return events

    def sync(self, ts: datetime, bar_index: int) -> list[dict]:
        """Read venue truth for the resting order and enforce expiry."""
        if self.resting is None:
            return []
        response = self.client.get_order(
            self.symbol, client_order_id=self.resting.client_order_id
        )
        events = self._apply_status(response, ts)
        if (
            self.resting is not None
            and bar_index - self.resting.posted_bar >= self.max_rest_bars
        ):
            events.extend(self.cancel(ts, reason="expired", bar_index=bar_index))
        return events

    def cancel(self, ts: datetime, *, reason: str, bar_index: int) -> list[dict]:
        order = self.resting
        if order is None:
            return []
        try:
            self.client.cancel_order(self.symbol, client_order_id=order.client_order_id)
        except TestnetAPIError as exc:
            if exc.code != -2011:  # -2011: unknown order (already gone)
                raise
            return self._reconcile_gone_order(ts, reason=reason)
        self.stats.orders_canceled += 1
        if reason == "expired":
            self.stats.orders_expired += 1
        self.resting = None
        return [
            self._event(
                "order_canceled",
                ts,
                client_order_id=order.client_order_id,
                reason=reason,
                filled_quantity=str(order.filled_quantity),
                bar_index=bar_index,
            )
        ]

    def _reconcile_gone_order(self, ts: datetime, *, reason: str) -> list[dict]:
        order = self.resting
        assert order is not None
        try:
            response = self.client.get_order(self.symbol, client_order_id=order.client_order_id)
        except TestnetAPIError as exc:
            if exc.code != -2011:
                raise
            self.resting = None
            self.stats.orders_canceled += 1
            self.guard_tripped = "order_lost"
            return [
                self._event(
                    "order_lost",
                    ts,
                    client_order_id=order.client_order_id,
                    reason=reason,
                    detail="venue reports unknown order during cancel reconciliation",
                )
            ]
        events = self._apply_status(response, ts)
        if self.resting is not None:
            # Cancel reported "unknown" yet the order is still live: state is
            # contradictory. Keep it tracked so the caller's cleanup can try
            # again, and stop opening risk.
            self.guard_tripped = "cancel_not_effective"
            events.append(
                self._event(
                    "order_state_conflict",
                    ts,
                    client_order_id=order.client_order_id,
                    detail="cancel returned unknown but order is still live",
                )
            )
        return events or [self._event("order_closed", ts, reason=reason)]

    def _apply_status(self, response: dict, ts: datetime) -> list[dict]:
        order = self.resting
        if order is None:
            return []
        events: list[dict] = []
        status = str(response.get("status", "UNKNOWN"))
        order.status = status
        executed = Decimal(str(response.get("executedQty", "0")))
        cum_quote = Decimal(str(response.get("cummulativeQuoteQty", "0")))
        delta_qty = executed - order.filled_quantity
        delta_quote = cum_quote - order.cum_quote
        if delta_qty > 0:
            price = delta_quote / delta_qty if delta_quote > 0 else order.limit_price
            self.position += delta_qty if order.side == BUY else -delta_qty
            order.filled_quantity = executed
            order.cum_quote = cum_quote
            self.stats.fills += 1
            self.stats.quantity_filled += delta_qty
            events.append(
                self._event(
                    "fill",
                    _update_time(response) or ts,
                    client_order_id=order.client_order_id,
                    side=order.side,
                    quantity=str(delta_qty),
                    price=str(price),
                    cumulative_quantity=str(executed),
                )
            )
        if status == "FILLED":
            self.stats.orders_fully_filled += 1
            self.resting = None
            events.append(
                self._event("order_filled", ts, client_order_id=order.client_order_id)
            )
        elif status in ("CANCELED", "EXPIRED", "REJECTED"):
            self.stats.orders_canceled += 1
            if status == "EXPIRED":
                self.stats.orders_expired += 1
            self.resting = None
            events.append(
                self._event(
                    "order_closed",
                    ts,
                    client_order_id=order.client_order_id,
                    status=status,
                )
            )
        elif status not in ("NEW", "PARTIALLY_FILLED", "PENDING_CANCEL"):
            self.guard_tripped = f"unknown_order_status:{status}"
            events.append(
                self._event(
                    "order_status_unknown",
                    ts,
                    client_order_id=order.client_order_id,
                    status=status,
                )
            )
        return events

    def summary(self) -> dict:
        return {
            "position_quantity": str(self.position),
            "resting_order": (
                {
                    "client_order_id": self.resting.client_order_id,
                    "venue_order_id": self.resting.venue_order_id,
                    "side": self.resting.side,
                    "limit_price": str(self.resting.limit_price),
                    "quantity": str(self.resting.quantity),
                    "filled_quantity": str(self.resting.filled_quantity),
                    "status": self.resting.status,
                }
                if self.resting is not None
                else None
            ),
            "stats": {
                "orders_posted": self.stats.orders_posted,
                "orders_fully_filled": self.stats.orders_fully_filled,
                "orders_canceled": self.stats.orders_canceled,
                "orders_expired": self.stats.orders_expired,
                "fills": self.stats.fills,
                "quantity_filled": str(self.stats.quantity_filled),
            },
            "guard_tripped": self.guard_tripped,
        }


def _update_time(response: dict) -> datetime | None:
    update_ms = response.get("updateTime")
    if update_ms is None:
        return None
    return datetime.fromtimestamp(int(update_ms) / 1000, tz=UTC)


def stale_session_orders(client: BinanceTestnetClient, symbol: str) -> list[dict]:
    """Open orders carrying this lab's client-ID prefix."""
    return [
        order
        for order in client.open_orders(symbol)
        if str(order.get("clientOrderId", "")).startswith(CLIENT_ID_PREFIX)
    ]
