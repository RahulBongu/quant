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
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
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

    def __post_init__(self) -> None:
        for label, value in (
            ("name", self.name),
            ("version", self.version),
            ("thesis", self.thesis),
            ("entry_rule", self.entry_rule),
            ("exit_rule", self.exit_rule),
            ("sizing_interface", self.sizing_interface),
            ("expected_holding_period", self.expected_holding_period),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"StrategySpec.{label} must be a non-empty string")
        if not self.inputs or any(not isinstance(v, str) or not v.strip() for v in self.inputs):
            raise ValueError("StrategySpec.inputs must contain non-empty strings")
        if not self.failure_modes or any(
            not isinstance(v, str) or not v.strip() for v in self.failure_modes
        ):
            raise ValueError("StrategySpec.failure_modes must contain non-empty strings")
        # Fail at construction rather than at hashing/reporting time.
        canonical_hash(self.to_dict())

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def spec_hash(self) -> str:
        return canonical_hash(self.to_dict())[:16]
