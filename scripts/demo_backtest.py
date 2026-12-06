"""Deterministic demo on SYNTHETIC bars (not market data, no edge claim).

Runs the three baselines under optimistic/base/pessimistic costs and
prints a summary table. Exit 0 if all runs complete.
"""

from __future__ import annotations

import json
from pathlib import Path

from quant_lab.backtest.simulator import BASE, OPTIMISTIC, PESSIMISTIC, simulate
from quant_lab.data.synthetic import synthetic_bars
from quant_lab.strategies.baselines import (
    breakout_targets,
    ema_trend_targets,
    mean_reversion_targets,
)


def main() -> int:
    bars = synthetic_bars(1000, seed=42)
    strategies = {
        "ema_trend": ema_trend_targets(bars),
        "breakout": breakout_targets(bars),
        "mean_reversion": mean_reversion_targets(bars),
    }
    summary = {}
    for name, targets in strategies.items():
        summary[name] = {}
        for costs in (OPTIMISTIC, BASE, PESSIMISTIC):
            result = simulate(bars, targets, costs=costs)
            summary[name][costs.name] = {
                "final_equity": str(result.final_equity),
                "realized_pnl": str(result.realized_pnl),
                "total_fees": str(result.total_fees),
                "total_funding": str(result.total_funding),
                "num_fills": result.num_fills,
                "max_drawdown": str(result.max_drawdown_amount),
            }
            print(
                f"{name:16s} {costs.name:12s} fills={result.num_fills:3d} "
                f"fees={result.total_fees} funding={result.total_funding} "
                f"realized={result.realized_pnl} final_equity={result.final_equity}"
            )
    out = Path(__file__).resolve().parents[1] / "reports" / "generated" / "demo-summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"data": "synthetic seed=42", "results": summary}, indent=2))
    print(f"wrote {out}")
    print("DEMO_PASS (synthetic data only; no profitability claim)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
