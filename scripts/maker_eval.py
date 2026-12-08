"""Maker-execution evaluation: MRv3@60m decisions, 1m limit-order fills.

Same 180d datasets and fold windows as the taker grids (7d buffer / 1d
tests / 1d step, final 7d holdout reserved untouched per instrument).
Hourly MRv3 targets are forward-filled to 1m execution bars; resting
limit orders are simulated under optimistic/base/pessimistic maker
scenarios. Predeclared pass bar: maker-base total > 0 AND
maker-pessimistic total > 0 (the bar taker execution failed).

Reference (same folds, taker): BTC MRv3@60m base +13,247 / pessimistic
-14,703. This script measures whether maker fills change the sign.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab.backtest.maker import (
    MAKER_BASE,
    MAKER_OPTIMISTIC,
    MAKER_PESSIMISTIC,
    MakerCostModel,
    forward_fill_targets,
    simulate_maker,
)
from quant_lab.backtest.walkforward import STARTING_EQUITY, rolling_folds
from quant_lab.data.aggregation import aggregate_bars
from quant_lab.data.store import csv_to_bars
from quant_lab.strategies.baselines import mean_reversion_v3_targets

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS: list[MakerCostModel] = [MAKER_OPTIMISTIC, MAKER_BASE, MAKER_PESSIMISTIC]
EXEC_PER_DAY = 1440  # 1m bars


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--instruments", default="BTCUSDT,ETHUSDT,SOLUSDT", help="comma list"
    )
    parser.add_argument("--csv", type=Path, default=None, help="override (single instrument)")
    parser.add_argument("--decision-minutes", type=int, default=60, choices=[5, 15, 60])
    return parser.parse_args(argv)


def newest_dataset(instrument: str) -> Path | None:
    processed = ROOT / "data" / "processed"
    candidates = sorted(
        processed.glob(f"{instrument}_1m_*.csv"), key=lambda p: p.stat().st_mtime
    )
    return candidates[-1] if candidates else None


def evaluate_instrument(instrument: str, bars_1m, decision_minutes: int = 60) -> dict:
    decision_bars = aggregate_bars(
        bars_1m, source_minutes=1, target_minutes=decision_minutes
    )
    decision_targets = mean_reversion_v3_targets(decision_bars)
    targets_1m = forward_fill_targets(
        decision_bars, decision_targets, bars_1m, target_minutes=decision_minutes
    )
    eval_n = len(bars_1m) - 7 * EXEC_PER_DAY
    folds = rolling_folds(eval_n, 7 * EXEC_PER_DAY, EXEC_PER_DAY, EXEC_PER_DAY)
    results: dict[str, dict] = {}
    for costs in SCENARIOS:
        fold_rows = []
        for fold in folds:
            res = simulate_maker(
                bars_1m[fold.test_start : fold.test_end],
                targets_1m[fold.test_start : fold.test_end],
                costs=costs,
            )
            sim = res.sim
            fold_rows.append(
                {
                    "test_start_ts": bars_1m[fold.test_start].ts.isoformat(),
                    "fills": sim.num_fills,
                    "fees": str(sim.total_fees),
                    "realized_pnl": str(sim.realized_pnl),
                    "final_equity": str(sim.final_equity),
                    "orders_posted": res.orders_posted,
                    "orders_fully_filled": res.orders_fully_filled,
                    "orders_expired": res.orders_expired,
                }
            )
        realized = [Decimal(r["realized_pnl"]) for r in fold_rows]
        wins = sum(1 for r in fold_rows if Decimal(r["final_equity"]) > STARTING_EQUITY)
        results[costs.name] = {
            "folds": len(fold_rows),
            "winning_folds": wins,
            "win_rate": wins / len(fold_rows),
            "total_realized_pnl": str(sum(realized, Decimal("0"))),
            "total_fees": str(sum((Decimal(r["fees"]) for r in fold_rows), Decimal("0"))),
            "total_fills": sum(r["fills"] for r in fold_rows),
            "orders_posted": sum(r["orders_posted"] for r in fold_rows),
            "orders_expired": sum(r["orders_expired"] for r in fold_rows),
            "fold_detail": fold_rows,
        }
    holdout = bars_1m[eval_n:]
    return {
        "instrument": instrument,
        "decision_minutes": decision_minutes,
        "bars_1m": len(bars_1m),
        "dataset_start_ts": bars_1m[0].ts.isoformat(),
        "dataset_end_ts": bars_1m[-1].ts.isoformat(),
        "holdout_start_ts": holdout[0].ts.isoformat() if holdout else None,
        "holdout_evaluated": False,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    instruments = [s.strip() for s in args.instruments.split(",") if s.strip()]
    payload: dict[str, dict] = {}
    for instrument in instruments:
        csv_path = args.csv or newest_dataset(instrument)
        if csv_path is None or not csv_path.exists():
            print(f"DATASET_NOT_FOUND: {instrument}: {csv_path}")
            return 2
        result = evaluate_instrument(
            instrument, csv_to_bars(csv_path.read_bytes()), args.decision_minutes
        )
        result["dataset_csv"] = str(csv_path)
        payload[instrument] = result
        print(
            f"[{instrument} @{args.decision_minutes}m] bars1m={result['bars_1m']} "
            f"holdout_from={result['holdout_start_ts']} evaluated=False"
        )
        for name, agg in result["results"].items():
            print(
                f"  {name:18s} folds={agg['folds']:3d} win_rate={agg['win_rate']:.2f} "
                f"total_realized={agg['total_realized_pnl']:>14s} "
                f"fees={agg['total_fees']:>12s} fills={agg['total_fills']:5d} "
                f"posted={agg['orders_posted']:5d} expired={agg['orders_expired']:5d}"
            )
        base_ok = Decimal(result["results"]["maker-base"]["total_realized_pnl"]) > 0
        pess_ok = Decimal(result["results"]["maker-pessimistic"]["total_realized_pnl"]) > 0
        print(f"  PASS_BAR maker-base>0={base_ok} maker-pessimistic>0={pess_ok}")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = ROOT / "reports" / "generated" / f"maker-eval-{stamp}.json"
    out_path.write_text(json.dumps(payload, indent=2))
    print(f"WROTE: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
