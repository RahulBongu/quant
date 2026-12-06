"""Latency percentiles, alerting with dedup, daily report (Phases 5-6)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta


def percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0}
    ordered = sorted(values)

    def pick(q: float) -> float:
        idx = min(int(math.ceil(q * len(ordered))) - 1, len(ordered) - 1)
        return ordered[max(idx, 0)]

    return {"p50": pick(0.50), "p95": pick(0.95), "p99": pick(0.99)}


@dataclass
class LatencyRecorder:
    event_to_decision_ms: list[float] = field(default_factory=list)
    decision_to_ack_ms: list[float] = field(default_factory=list)

    def record(self, event_to_decision: float, decision_to_ack: float) -> None:
        self.event_to_decision_ms.append(event_to_decision)
        self.decision_to_ack_ms.append(decision_to_ack)

    def summary(self) -> dict:
        return {
            "event_to_decision": percentiles(self.event_to_decision_ms),
            "decision_to_ack": percentiles(self.decision_to_ack_ms),
        }


@dataclass
class AlertManager:
    """Deduplicates alerts within a window; sender failures are counted,
    never crash the caller, and repeated failures surface in stats."""

    dedup_window: timedelta = timedelta(minutes=15)
    sent: list[tuple[datetime, str, str]] = field(default_factory=list)
    suppressed: int = 0
    failures: int = 0
    _last_sent: dict[str, datetime] = field(default_factory=dict)

    def alert(self, now: datetime, key: str, message: str, sender=None) -> bool:
        last = self._last_sent.get(key)
        if last is not None and now - last < self.dedup_window:
            self.suppressed += 1
            return False
        try:
            if sender is not None:
                sender(key, message)
        except Exception:
            self.failures += 1
            return False
        self._last_sent[key] = now
        self.sent.append((now, key, message))
        return True

    def stats(self) -> dict:
        return {"sent": len(self.sent), "suppressed": self.suppressed, "failures": self.failures}


def daily_report_text(summary: dict) -> str:
    lines = ["PAPER TRADING DAILY REPORT (simulated fills -- not live)"]
    for key in sorted(summary):
        lines.append(f"{key}: {summary[key]}")
    return "\n".join(lines)
