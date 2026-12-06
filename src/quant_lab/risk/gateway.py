"""Independent portfolio risk gateway (Phase 5) -- fail-closed.

Every order intent from every strategy must pass this single authority.
If any required limit is missing/malformed or cannot be evaluated, the
decision is REJECT. AI/research code has no write access to RiskConfig
at runtime; limits are plain deterministic data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from quant_lab.data.models import ensure_utc

ALLOWED_ORDER_TYPES = frozenset({"MARKET", "LIMIT"})


@dataclass(frozen=True)
class OrderIntent:
    strategy_id: str
    instrument: str
    side: str  # BUY | SELL
    quantity: Decimal  # > 0 unsigned
    reference_price: Decimal  # for notional evaluation
    order_type: str = "MARKET"
    client_order_id: str = ""
    ts: datetime | None = None
    is_reducing: bool = False  # risk-reducing orders may bypass loss stops

    def __post_init__(self) -> None:
        if self.ts is not None:
            object.__setattr__(self, "ts", ensure_utc(self.ts))

    @property
    def notional(self) -> Decimal:
        return self.quantity * self.reference_price


@dataclass(frozen=True)
class RiskConfig:
    max_order_notional: Decimal
    max_gross_notional: Decimal
    max_per_instrument_notional: Decimal
    max_leverage: Decimal
    daily_loss_limit: Decimal  # absolute currency loss vs day-start equity
    max_drawdown: Decimal  # absolute currency amount from peak equity
    allowed_instruments: frozenset[str]
    max_staleness_seconds: float = 300.0
    account_equity: Decimal = Decimal("0")

    def validate(self) -> list[str]:
        errors: list[str] = []
        for name in (
            "max_order_notional",
            "max_gross_notional",
            "max_per_instrument_notional",
            "max_leverage",
            "daily_loss_limit",
            "max_drawdown",
            "account_equity",
        ):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or value <= 0:
                errors.append(f"{name} must be a positive Decimal")
        if not self.allowed_instruments:
            errors.append("allowed_instruments must be non-empty")
        if self.max_staleness_seconds <= 0:
            errors.append("max_staleness_seconds must be positive")
        return errors


@dataclass
class PortfolioState:
    positions_notional: dict[str, Decimal] = field(default_factory=dict)  # signed
    day_start_equity: Decimal = Decimal("0")
    peak_equity: Decimal = Decimal("0")
    current_equity: Decimal = Decimal("0")
    last_bar_ts: datetime | None = None


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    reasons: tuple[str, ...]
    client_order_id: str = ""

    @property
    def rejected(self) -> bool:
        return not self.approved


class KillSwitch:
    """Independent shutdown pathway. Engaging stops all NEW risk."""

    def __init__(self) -> None:
        self.engaged = False
        self.reason = ""

    def engage(self, reason: str) -> None:
        self.engaged = True
        self.reason = reason

    def reset(self, *, manual_confirmation: bool = False) -> bool:
        if not manual_confirmation:
            return False
        self.engaged = False
        self.reason = ""
        return True


class RiskGateway:
    def __init__(
        self,
        config: RiskConfig,
        kill_switch: KillSwitch | None = None,
    ) -> None:
        self.config = config
        self.kill_switch = kill_switch or KillSwitch()
        self._seen_client_ids: set[str] = set()
        self.decisions: list[RiskDecision] = []

    def _reject(self, intent: OrderIntent, reasons: list[str]) -> RiskDecision:
        decision = RiskDecision(False, tuple(reasons), intent.client_order_id)
        self.decisions.append(decision)
        return decision

    def evaluate(
        self,
        intent: OrderIntent,
        state: PortfolioState,
        now: datetime | None = None,
    ) -> RiskDecision:
        errors = self.config.validate()
        if errors:
            return self._reject(intent, [f"invalid risk config: {e}" for e in errors])
        if self.kill_switch.engaged:
            return self._reject(intent, [f"kill switch engaged: {self.kill_switch.reason}"])
        if intent.client_order_id and intent.client_order_id in self._seen_client_ids:
            return self._reject(intent, ["duplicate client_order_id"])
        reasons: list[str] = []
        if intent.instrument not in self.config.allowed_instruments:
            reasons.append(f"instrument not allowed: {intent.instrument}")
        if intent.order_type not in ALLOWED_ORDER_TYPES:
            reasons.append(f"order type not allowed: {intent.order_type}")
        if intent.side not in ("BUY", "SELL"):
            reasons.append(f"invalid side: {intent.side}")
        if intent.quantity <= 0 or intent.reference_price <= 0:
            reasons.append("quantity and reference_price must be positive")
        if intent.notional > self.config.max_order_notional and not intent.is_reducing:
            reasons.append("order notional exceeds max_order_notional")
        # Data freshness: no trading on stale/absent feed.
        if state.last_bar_ts is None:
            reasons.append("no market data timestamp available")
        elif now is not None:
            age = (ensure_utc(now) - ensure_utc(state.last_bar_ts)).total_seconds()
            if age > self.config.max_staleness_seconds:
                reasons.append(f"stale market data: age {age:.0f}s")
        # Loss stops (risk-increasing orders only).
        if not intent.is_reducing:
            daily_loss = state.day_start_equity - state.current_equity
            if daily_loss >= self.config.daily_loss_limit:
                reasons.append("daily loss limit reached")
            drawdown = state.peak_equity - state.current_equity
            if drawdown >= self.config.max_drawdown:
                reasons.append("drawdown limit reached")
            # Exposure after the intended trade.
            signed_delta = intent.notional if intent.side == "BUY" else -intent.notional
            new_inst = state.positions_notional.get(intent.instrument, Decimal("0")) + signed_delta
            if abs(new_inst) > self.config.max_per_instrument_notional:
                reasons.append("per-instrument notional limit exceeded")
            gross = sum(
                abs(v) for k, v in state.positions_notional.items() if k != intent.instrument
            ) + abs(new_inst)
            if gross > self.config.max_gross_notional:
                reasons.append("gross notional limit exceeded")
            if (
                self.config.account_equity > 0
                and gross / self.config.account_equity > self.config.max_leverage
            ):
                reasons.append("leverage limit exceeded")
        if reasons:
            return self._reject(intent, reasons)
        if intent.client_order_id:
            self._seen_client_ids.add(intent.client_order_id)
        decision = RiskDecision(True, ("approved",), intent.client_order_id)
        self.decisions.append(decision)
        return decision
