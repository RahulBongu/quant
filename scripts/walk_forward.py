"""Walk-forward evaluation grid: timeframes x strategy variants x costs.

Rolling-origin test windows (default: 7d train history buffer, 1d tests,
1d step) under BASE and PESSIMISTIC costs, with the funding cadence scaled
to the bar timeframe (8h). The final --holdout-days are reserved per
timeframe and never simulated. Writes JSON evidence to reports/generated/
and prints a per-config summary. Exits 2 if no dataset is found.

No profitability claim: this measures how fixed baselines behave
out-of-sample under realistic costs at each timeframe.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab.backtest.simulator import BASE, PESSIMISTIC
from quant_lab.backtest.walkforward import evaluate_walk_forward
from quant_lab.data.aggregation import aggregate_bars, bars_per_day, funding_interval_bars
from quant_lab.data.funding import load_funding
from quant_lab.data.store import csv_to_bars
from quant_lab.strategies.baselines import (
    breakout_targets,
    breakout_v2_targets,
    breakout_v3_targets,
    ema_trend_targets,
    ema_trend_v2_targets,
    make_mean_reversion_v4,
    mean_reversion_targets,
    mean_reversion_v2_targets,
    mean_reversion_v3_targets,
)

ROOT = Path(__file__).resolve().parents[1]
V1 = {
    "ema_trend": ema_trend_targets,
    "breakout": breakout_targets,
    "mean_reversion": mean_reversion_targets,
}
V2 = {
    "ema_trend_v2": ema_trend_v2_targets,
    "breakout_v2": breakout_v2_targets,
    "mean_reversion_v2": mean_reversion_v2_targets,
}
V3 = {
    "mean_reversion_v3": mean_reversion_v3_targets,
    "breakout_v3": breakout_v3_targets,
}
TIMEFRAME_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "60m": 60}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=None)
    parser.add_argument("--instrument", default="BTCUSDT")
    parser.add_argument("--timeframes", default="1m", help="comma list: 1m,5m,15m,60m")
    parser.add_argument("--variants", default="v1", help="v1/v2/v3/v4/both or comma list")
    parser.add_argument("--funding", type=Path, default=None, help="funding JSON (required for v4)")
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
    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    unknown = [t for t in timeframes if t not in TIMEFRAME_MINUTES]
    if unknown:
        print(f"UNSUPPORTED_TIMEFRAME: {unknown}")
        return 2
    strategies: dict = {}
    tokens = {t.strip() for t in args.variants.split(",") if t.strip()}
    if "both" in tokens:
        tokens = {"v1", "v2", "v3", "v4"}
    variant_sets: dict[str, dict] = {"v1": V1, "v2": V2, "v3": V3}
    if "v4" in tokens:
        if args.funding is None or not args.funding.exists():
            print(f"FUNDING_NOT_FOUND: {args.funding}")
            return 2
        f_times, f_rates = load_funding(args.funding)
        variant_sets["v4"] = {"mean_reversion_v4": make_mean_reversion_v4(f_times, f_rates)}
    if not tokens or not tokens <= set(variant_sets):
        print(f"UNSUPPORTED_VARIANTS: {args.variants}")
        return 2
    for token in sorted(tokens):
        strategies.update(variant_sets[token])

    bars_1m = csv_to_bars(csv_path.read_bytes())
    grid: dict[str, dict] = {}
    for tf in timeframes:
        minutes = TIMEFRAME_MINUTES[tf]
        bars = aggregate_bars(bars_1m, source_minutes=1, target_minutes=minutes)
        per_day = bars_per_day(minutes)
        cadence = funding_interval_bars(minutes)
        costs = [
            replace(BASE, name=f"base-{tf}", funding_interval_bars=cadence),
            replace(PESSIMISTIC, name=f"pessimistic-{tf}", funding_interval_bars=cadence),
        ]
        grid[tf] = evaluate_walk_forward(
            bars,
            strategies,
            costs,
            train_size=int(args.train_days * per_day),
            test_size=int(args.test_days * per_day),
            step=int(args.step_days * per_day),
            holdout_bars=int(args.holdout_days * per_day),
            base_quantity=args.base_quantity,
        )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = ROOT / "reports" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"walk-forward-{stamp}.json"
    out_path.write_text(json.dumps({"dataset_csv": str(csv_path), "grid": grid}, indent=2))
    print(f"WROTE: {out_path}")
    for tf, res in grid.items():
        print(
            f"[{tf}] bars={res['bars_total']} ({res['dataset_start_ts']} .. "
            f"{res['dataset_end_ts']}); holdout from {res['holdout_start_ts']} "
            f"(evaluated={res['holdout_evaluated']})"
        )
        for name, by_cost in res["results"].items():
            for cost_name, agg in by_cost.items():
                print(
                    f"  {name:18s} {cost_name:16s} folds={agg['folds']:3d} "
                    f"win_rate={agg['win_rate']:.2f} "
                    f"total_realized={agg['total_realized_pnl']:>16s} "
                    f"fees={agg['total_fees']:>12s} fills={agg['total_fills']}"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
