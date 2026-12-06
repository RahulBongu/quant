"""Run baselines on the normalized BTCUSDT dataset (pipeline evidence).

Chronological train/validation/holdout split; holdout evaluated exactly
once via HoldoutGuard. This is a mechanics check on a 500-bar sample --
NOT a profitability result and NOT used for tuning.
"""

from __future__ import annotations

import json
from pathlib import Path

from quant_lab.backtest.simulator import (
    BASE,
    OPTIMISTIC,
    PESSIMISTIC,
    HoldoutGuard,
    chronological_split,
    simulate,
)
from quant_lab.data.store import csv_to_bars
from quant_lab.strategies.baselines import (
    breakout_targets,
    ema_trend_targets,
    mean_reversion_targets,
)

ROOT = Path(__file__).resolve().parents[1]


def segment_metrics(bars, targets, costs):
    result = simulate(bars, targets, costs=costs)
    return {
        "num_trades": result.num_fills,
        "realized_pnl": str(result.realized_pnl),
        "final_equity": str(result.final_equity),
        "total_fees": str(result.total_fees),
        "total_funding": str(result.total_funding),
        "max_drawdown": str(result.max_drawdown_amount),
    }


def main() -> int:
    csv_files = sorted((ROOT / "data" / "processed").glob("BTCUSDT_1m_*.csv"))
    if not csv_files:
        print("NO_DATASET: run scripts/fetch_binance_sample.py first")
        return 2
    bars = csv_to_bars(csv_files[-1].read_bytes())
    parts = chronological_split(bars, train_end=250, validation_end=400)
    strategies = {
        "ema_trend": ema_trend_targets,
        "breakout": breakout_targets,
        "mean_reversion": mean_reversion_targets,
    }
    output = {"dataset_rows": len(bars), "strategies": {}}
    for name, fn in strategies.items():
        output["strategies"][name] = {}
        for seg_name in ("train", "validation"):
            seg = parts[seg_name]
            output["strategies"][name][seg_name] = {
                costs.name: segment_metrics(seg, fn(seg), costs)
                for costs in (OPTIMISTIC, BASE, PESSIMISTIC)
            }
        holdout = parts["holdout"]
        guard = HoldoutGuard()  # one guard per candidate; evaluated once

        def eval_holdout(fn=fn, holdout=holdout):
            return {
                costs.name: segment_metrics(holdout, fn(holdout), costs)
                for costs in (OPTIMISTIC, BASE, PESSIMISTIC)
            }

        output["strategies"][name]["holdout_once"] = guard.evaluate_once(eval_holdout)
    out = ROOT / "reports" / "generated" / "baseline-real-data.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, indent=2))
    print(json.dumps(output, indent=2))
    print(f"wrote {out} (500-bar pipeline sample; no profitability claim)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
