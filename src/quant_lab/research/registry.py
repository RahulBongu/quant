"""Strategy registry, experiment tracker, promotion gates (Phase 4).

Append-only experiment records (failures retained). Promotion is a pure
function of *predeclared* gate criteria. This module can never authorize
live trading: LIVE status requires an explicit manual authorization
record, and even then this research codebase refuses to enable it
(Phase 8 gate, docs/IMPLEMENTATION_ROADMAP.md).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path

from quant_lab.strategies.spec import StrategySpec


class CandidateStatus(Enum):
    CANDIDATE = "CANDIDATE"
    VALIDATED = "VALIDATED"
    PAPER_APPROVED = "PAPER_APPROVED"
    REJECTED = "REJECTED"
    ARCHIVED = "ARCHIVED"


@dataclass(frozen=True)
class GateCriteria:
    min_trades: int = 30
    max_drawdown_pct: float = 0.10
    min_holdout_trades: int = 10
    require_pessimistic_costs_run: bool = True


@dataclass
class ExperimentRecord:
    experiment_id: str
    spec_name: str
    spec_version: str
    spec_hash: str
    data_sha256: str
    params: dict
    metrics: dict
    cost_model: str
    git_commit: str = ""
    ts: str = ""
    hypothesis: str = ""

    def to_dict(self) -> dict:
        return {
            "experiment_id": self.experiment_id,
            "spec_name": self.spec_name,
            "spec_version": self.spec_version,
            "spec_hash": self.spec_hash,
            "data_sha256": self.data_sha256,
            "params": self.params,
            "metrics": self.metrics,
            "cost_model": self.cost_model,
            "git_commit": self.git_commit,
            "ts": self.ts,
            "hypothesis": self.hypothesis,
        }


@dataclass
class StrategyRegistry:
    candidates: dict[str, CandidateStatus] = field(default_factory=dict)
    experiments: list[ExperimentRecord] = field(default_factory=list)

    def register(self, spec: StrategySpec) -> str:
        key = f"{spec.name}@{spec.version}"
        self.candidates[key] = CandidateStatus.CANDIDATE
        return key

    def record_experiment(self, record: ExperimentRecord) -> None:
        self.experiments.append(record)  # failures retained by design

    def evaluate_gates(
        self,
        metrics_by_segment: dict[str, dict],
        criteria: GateCriteria,
        cost_models_run: set[str],
    ) -> tuple[bool, list[str]]:
        """Pure gate check. Segments: validation + holdout required.

        Returns (passed, reasons). Passing allows PAPER_APPROVED only --
        never live activation.
        """
        reasons: list[str] = []
        val = metrics_by_segment.get("validation", {})
        hold = metrics_by_segment.get("holdout", {})
        if val.get("num_trades", 0) < criteria.min_trades:
            reasons.append("validation trades below minimum")
        if hold.get("num_trades", 0) < criteria.min_holdout_trades:
            reasons.append("holdout trades below minimum")
        for seg_name, seg in (("validation", val), ("holdout", hold)):
            dd = seg.get("max_drawdown_pct")
            if dd is None or dd > criteria.max_drawdown_pct:
                reasons.append(f"{seg_name} drawdown gate failed")
        if criteria.require_pessimistic_costs_run and "pessimistic" not in cost_models_run:
            reasons.append("pessimistic-cost run not recorded")
        return (not reasons), reasons

    def promote_to_paper(self, key: str, passed_gates: bool) -> CandidateStatus:
        if key not in self.candidates:
            raise KeyError(key)
        if passed_gates:
            self.candidates[key] = CandidateStatus.PAPER_APPROVED
        else:
            self.candidates[key] = CandidateStatus.REJECTED
        return self.candidates[key]

    def promote_to_live(self, key: str, *, manual_authorization: str | None = None) -> None:
        raise PermissionError(
            "live promotion is disabled in this codebase (Phase 8 gate); "
            "paper approval is the maximum reachable status here"
        )

    def save_json(self, path: Path) -> None:
        payload = {
            "candidates": {k: v.value for k, v in self.candidates.items()},
            "experiments": [e.to_dict() for e in self.experiments],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True, allow_nan=False),
            encoding="utf-8",
        )
        tmp_path.replace(path)

    @classmethod
    def load_json(cls, path: Path) -> StrategyRegistry:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("registry payload must be a JSON object")
        raw_candidates = payload.get("candidates", {})
        raw_experiments = payload.get("experiments", [])
        if not isinstance(raw_candidates, dict) or not isinstance(raw_experiments, list):
            raise ValueError("registry payload has malformed candidates/experiments")
        reg = cls(candidates={k: CandidateStatus[v] for k, v in raw_candidates.items()})
        for row in raw_experiments:
            if not isinstance(row, dict):
                raise ValueError("registry experiment record must be a JSON object")
            reg.experiments.append(ExperimentRecord(**row))
        return reg


def now_iso() -> str:
    return datetime.now(UTC).isoformat()
