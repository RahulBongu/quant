"""Execution-aware simulator and chronological splits."""

from quant_lab.backtest.simulator import (
    BASE,
    OPTIMISTIC,
    PESSIMISTIC,
    CostModel,
    HoldoutGuard,
    chronological_split,
    simulate,
)

__all__ = [
    "BASE",
    "OPTIMISTIC",
    "PESSIMISTIC",
    "CostModel",
    "HoldoutGuard",
    "chronological_split",
    "simulate",
]
