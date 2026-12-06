"""Deterministic failure diagnosis for the learning loop (Phase 4).

Labels outcomes into the playbook taxonomy. The learning analyst (human
or LLM) may *propose* a one-change experiment, recorded as a hypothesis;
deterministic gates decide eligibility. Nothing here mutates live
settings or risk limits.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class FailureLabel(Enum):
    BAD_SIGNAL = "BAD_SIGNAL"
    REGIME_SHIFT = "REGIME_SHIFT"
    EXECUTION_COST = "EXECUTION_COST"
    DATA_PROBLEM = "DATA_PROBLEM"
    RISK_SIZING = "RISK_SIZING"
    ORDINARY_VARIANCE = "ORDINARY_VARIANCE"


@dataclass(frozen=True)
class Hypothesis:
    statement: str
    expected_mechanism: str
    single_change: str
    failure_label: FailureLabel


def classify_outcome(
    *,
    data_ok: bool,
    costs_pct_of_gross: float,
    expectancy: float,
    sample_trades: int,
    sizing_error: bool = False,
    regime_break: bool = False,
) -> FailureLabel:
    if not data_ok:
        return FailureLabel.DATA_PROBLEM
    if sizing_error:
        return FailureLabel.RISK_SIZING
    if regime_break:
        return FailureLabel.REGIME_SHIFT
    if costs_pct_of_gross > 0.5 and expectancy <= 0:
        return FailureLabel.EXECUTION_COST
    if sample_trades >= 30 and expectancy <= 0:
        return FailureLabel.BAD_SIGNAL
    return FailureLabel.ORDINARY_VARIANCE


def propose_hypothesis(label: FailureLabel, detail: str) -> Hypothesis:
    templates = {
        FailureLabel.BAD_SIGNAL: (
            "signal rule does not generalize out of sample",
            "change one signal parameter (e.g. lookback) and retest on validation",
        ),
        FailureLabel.EXECUTION_COST: (
            "gross edge is consumed by fees/spread/slippage",
            "reduce turnover / raise signal threshold; retest under base+pessimistic costs",
        ),
        FailureLabel.DATA_PROBLEM: (
            "input data defects drive the result",
            "fix ingestion/validation and rerun; change nothing else",
        ),
        FailureLabel.RISK_SIZING: (
            "position sizing, not signal, drives losses",
            "reduce base quantity and retest with unchanged signals",
        ),
        FailureLabel.REGIME_SHIFT: (
            "market regime changed after validation period",
            "evaluate on the untouched holdout once; do not retune to it",
        ),
        FailureLabel.ORDINARY_VARIANCE: (
            "losses consistent with normal variance at this sample size",
            "collect more paper data before changing any rule",
        ),
    }
    mechanism, change = templates[label]
    return Hypothesis(
        statement=f"{label.value}: {detail}",
        expected_mechanism=mechanism,
        single_change=change,
        failure_label=label,
    )
