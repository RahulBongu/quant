"""Versioned StrategySpec contract (Phase 2/4).

A spec is the immutable, hashable description every candidate must carry:
thesis, inputs, entry/exit rules, sizing interface, horizon, failure modes.
Experiments reference a spec by hash so results are reproducible.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field


def canonical_hash(payload: dict) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


@dataclass(frozen=True)
class StrategySpec:
    name: str
    version: str
    thesis: str
    inputs: tuple[str, ...]
    entry_rule: str
    exit_rule: str
    sizing_interface: str
    expected_holding_period: str
    failure_modes: tuple[str, ...]
    params: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def spec_hash(self) -> str:
        return canonical_hash(self.to_dict())[:16]
