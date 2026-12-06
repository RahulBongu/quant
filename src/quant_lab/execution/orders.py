"""Order state machine, dedup, reconciliation, restart recovery (Phase 5).

States: SUBMITTED -> ACKNOWLEDGED -> PARTIALLY_FILLED -> FILLED, with
CANCELED / REJECTED / UNKNOWN as explicit terminal-or-blocks states.
No blind retry on UNKNOWN: the manager refuses and flags reconciliation.
Snapshot/restore gives restart recovery without trusting memory alone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum

from quant_lab.data.models import ensure_utc
from quant_lab.risk.gateway import OrderIntent


class OrderState(Enum):
    SUBMITTED = "SUBMITTED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


# Allowed transitions. UNKNOWN is reachable from any non-terminal state
# (lost acknowledgement) and blocks new retries until reconciled.
_TRANSITIONS: dict[OrderState, frozenset[OrderState]] = {
    OrderState.SUBMITTED: frozenset(
        {OrderState.ACKNOWLEDGED, OrderState.REJECTED, OrderState.CANCELED, OrderState.UNKNOWN}
    ),
    OrderState.ACKNOWLEDGED: frozenset(
        {
            OrderState.PARTIALLY_FILLED,
            OrderState.FILLED,
            OrderState.CANCELED,
            OrderState.REJECTED,
            OrderState.UNKNOWN,
        }
    ),
    OrderState.PARTIALLY_FILLED: frozenset(
        {OrderState.PARTIALLY_FILLED, OrderState.FILLED, OrderState.CANCELED, OrderState.UNKNOWN}
    ),
    OrderState.FILLED: frozenset(),
    OrderState.CANCELED: frozenset(),
    OrderState.REJECTED: frozenset(),
    OrderState.UNKNOWN: frozenset(
        {
            OrderState.ACKNOWLEDGED,
            OrderState.PARTIALLY_FILLED,
            OrderState.FILLED,
            OrderState.CANCELED,
            OrderState.REJECTED,
        }
    ),
}
TERMINAL = frozenset({OrderState.FILLED, OrderState.CANCELED, OrderState.REJECTED})


class InvalidTransition(RuntimeError):
    pass


@dataclass
class Order:
    client_order_id: str
    strategy_id: str
    instrument: str
    side: str
    quantity: Decimal
    state: OrderState = OrderState.SUBMITTED
    filled_quantity: Decimal = Decimal("0")
    ts: datetime | None = None
    history: list[str] = field(default_factory=list)

    def transition(self, new_state: OrderState, reason: str = "") -> None:
        if new_state not in _TRANSITIONS[self.state]:
            raise InvalidTransition(
                f"{self.client_order_id}: {self.state.value} -> {new_state.value} not allowed"
            )
        self.state = new_state
        self.history.append(f"{new_state.value}:{reason}" if reason else new_state.value)

    def apply_fill(self, fill_quantity: Decimal) -> None:
        if fill_quantity <= 0:
            raise ValueError("fill quantity must be positive")
        new_filled = self.filled_quantity + fill_quantity
        if new_filled > self.quantity:
            raise InvalidTransition("fill exceeds order quantity")
        self.filled_quantity = new_filled
        if new_filled == self.quantity:
            self.transition(OrderState.FILLED, "filled")
        elif self.state == OrderState.SUBMITTED:
            self.transition(OrderState.ACKNOWLEDGED, "fill before ack treated as ack")
            self.transition(OrderState.PARTIALLY_FILLED, "partial")
        else:
            self.transition(OrderState.PARTIALLY_FILLED, "partial")


@dataclass
class ReconciliationReport:
    matched: list[str]
    mismatched: list[str]
    missing_at_venue: list[str]
    unknown_at_venue: list[str]
    ok: bool


class OrderManager:
    """Owns orders keyed by client_order_id (idempotent submission)."""

    def __init__(self, max_retries: int = 2) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        self.max_retries = max_retries
        self.orders: dict[str, Order] = {}
        self._retry_counts: dict[str, int] = {}

    def submit(self, intent: OrderIntent) -> Order:
        """Idempotent: resubmitting a known client_order_id returns it."""
        if not intent.client_order_id:
            raise ValueError("client_order_id is required for idempotent submission")
        existing = self.orders.get(intent.client_order_id)
        if existing is not None:
            return existing
        order = Order(
            client_order_id=intent.client_order_id,
            strategy_id=intent.strategy_id,
            instrument=intent.instrument,
            side=intent.side,
            quantity=intent.quantity,
            ts=intent.ts,
        )
        order.history.append(OrderState.SUBMITTED.value)
        self.orders[order.client_order_id] = order
        return order

    def retry(self, client_order_id: str) -> Order:
        order = self.orders[client_order_id]
        if order.state == OrderState.UNKNOWN:
            raise InvalidTransition("refusing blind retry on UNKNOWN state; reconcile first")
        if order.state not in TERMINAL:
            return order  # still working; nothing to retry
        count = self._retry_counts.get(client_order_id, 0)
        if count >= self.max_retries:
            raise InvalidTransition("retry budget exhausted")
        self._retry_counts[client_order_id] = count + 1
        return order

    def reconcile(self, venue_states: dict[str, str]) -> ReconciliationReport:
        """Compare local orders to venue-reported states.

        venue_states maps client_order_id -> venue state string. Any local
        non-terminal order missing at the venue, or with a conflicting
        state, is flagged; callers must stop new risk when ok is False.
        """
        matched: list[str] = []
        mismatched: list[str] = []
        missing: list[str] = []
        unknown: list[str] = []
        for cid, order in self.orders.items():
            if order.state in TERMINAL:
                continue
            venue_state = venue_states.get(cid)
            if venue_state is None:
                missing.append(cid)
                continue
            if venue_state == "UNKNOWN":
                unknown.append(cid)
                continue
            if venue_state != order.state.value:
                mismatched.append(cid)
            else:
                matched.append(cid)
        ok = not mismatched and not missing and not unknown
        return ReconciliationReport(matched, mismatched, missing, unknown, ok)

    def mark_unknown(self, client_order_id: str) -> None:
        self.orders[client_order_id].transition(OrderState.UNKNOWN, "ack lost/timeout")

    def snapshot(self) -> dict:
        return {
            "max_retries": self.max_retries,
            "retry_counts": dict(self._retry_counts),
            "orders": [
                {
                    "client_order_id": o.client_order_id,
                    "strategy_id": o.strategy_id,
                    "instrument": o.instrument,
                    "side": o.side,
                    "quantity": str(o.quantity),
                    "filled_quantity": str(o.filled_quantity),
                    "state": o.state.value,
                    "ts": o.ts.isoformat() if o.ts else None,
                    "history": list(o.history),
                }
                for o in self.orders.values()
            ],
        }

    def snapshot_json(self) -> str:
        return json.dumps(self.snapshot(), indent=2, sort_keys=True)

    @classmethod
    def restore(cls, data: dict) -> OrderManager:
        manager = cls(max_retries=int(data.get("max_retries", 2)))
        manager._retry_counts = {k: int(v) for k, v in data.get("retry_counts", {}).items()}
        for row in data.get("orders", []):
            order = Order(
                client_order_id=row["client_order_id"],
                strategy_id=row["strategy_id"],
                instrument=row["instrument"],
                side=row["side"],
                quantity=Decimal(row["quantity"]),
                state=OrderState[row["state"]],
                filled_quantity=Decimal(row["filled_quantity"]),
                ts=ensure_utc(datetime.fromisoformat(row["ts"])) if row.get("ts") else None,
                history=list(row.get("history", [])),
            )
            manager.orders[order.client_order_id] = order
        return manager
