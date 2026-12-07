"""Walk-forward evaluation of the three baselines on a processed dataset.

Rolling-origin test windows (default: 7d train history buffer, 1d tests,
1d step) under BASE and PESSIMISTIC costs. The final --holdout-days are
reserved and never simulated. Writes JSON evidence to reports/generated/
and prints a per-strategy summary. Exits 2 if no dataset is found.

No profitability claim: this measures how fixed baselines behave
out-of-sample under realistic costs.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab.backtest.simulator import BASE, PESSIMISTIC
from quant_lab.backtest.walkforward import evaluate_walk_forward
from quant_lab.data.store import csv_to_bars
from quant_lab.strategies.baselines import (
    breakout_targets,
    ema_trend_targets,
    mean_reversion_targets,
)

ROOT = Path(__file__).resolve().parents[1]
STRATEGIES = {
    "ema_trend": ema_trend_targets,
    "breakout": breakout_targets,
    "mean_reversion": mean_reversion_targets,
}
COSTS = {"base": BASE, "pessimistic": PESSIMISTIC}
BARS_PER_DAY = 24 * 60  # 1m bars


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=None)
    parser.add_argument("--instrument", default="BTCUSDT")
    parser.add_argument("--train-days", type=float, default=7.0)
    parser.add_argument("--test-days", type=float, default=1.0)
    parser.add_argument("--step-days", type=float, default=1.0)
    parser.add_argument("--holdout-days", type=float, default=7.0)
    parser.add_argument("--base-quantity", type=Decimal, default=Decimal("1"))
    return parser.parse_args(argv)


def newest_dataset(instrument: str) -> Path | None:
    processed = ROOT / "data" / "processed"
    candidates = sorted(
        processed.glob(f"{instrument}_1m_*.csv"), key=lambda p: p.stat().st_mtime
    )
    return candidates[-1] if candidates else None


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    csv_path = args.csv or newest_dataset(args.instrument)
    if csv_path is None or not csv_path.exists():
        print(f"DATASET_NOT_FOUND: {csv_path}")
        return 2
    bars = csv_to_bars(csv_path.read_bytes())
    result = evaluate_walk_forward(
        bars,
        STRATEGIES,
        [BASE, PESSIMISTIC],
        train_size=int(args.train_days * BARS_PER_DAY),
        test_size=int(args.test_days * BARS_PER_DAY),
        step=int(args.step_days * BARS_PER_DAY),
        holdout_bars=int(args.holdout_days * BARS_PER_DAY),
        base_quantity=args.base_quantity,
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = ROOT / "reports" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"walk-forward-{stamp}.json"
    payload = {"dataset_csv": str(csv_path), **result}
    out_path.write_text(json.dumps(payload, indent=2))
    print(f"WROTE: {out_path}")
    print(
        f"bars={result['bars_total']} ({result['dataset_start_ts']} .. "
        f"{result['dataset_end_ts']}); holdout reserved from "
        f"{result['holdout_start_ts']} (evaluated={result['holdout_evaluated']})"
    )
    for name, by_cost in result["results"].items():
        for cost_name, agg in by_cost.items():
            print(
                f"{name:16s} {cost_name:12s} folds={agg['folds']:3d} "
                f"win_rate={agg['win_rate']:.2f} "
                f"total_realized={agg['total_realized_pnl']:>14s} "
                f"fees={agg['total_fees']:>12s} fills={agg['total_fills']}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
