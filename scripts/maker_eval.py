"""Maker-execution evaluation: MRv3@60m decisions, 1m limit-order fills.

Same 180d datasets and fold windows as the taker grids (7d buffer / 1d
tests / 1d step, final 7d holdout reserved untouched per instrument).
Hourly MRv3 targets are forward-filled to 1m execution bars; resting
limit orders are simulated under optimistic/base/pessimistic maker
scenarios. Predeclared pass bar: maker-base total > 0 AND
maker-pessimistic total > 0 (the bar taker execution failed).

Reference (same folds, taker): BTC MRv3@60m base +13,247 / pessimistic
-14,703. This script measures whether maker fills change the sign.

Holdout spend (single-use): `--spend-holdout` evaluates ONLY the final 7d
segment per instrument under the same pass bar, guarded by an exclusive
marker file claimed BEFORE any PnL is computed. A second invocation
refuses without computing anything. 60m candidate config only.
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
HOLDOUT_1M_BARS = 7 * EXEC_PER_DAY
HOLDOUT_MARKER = ROOT / "reports" / "generated" / "holdout-spent.json"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--instruments", default="BTCUSDT,ETHUSDT,SOLUSDT", help="comma list"
    )
    parser.add_argument("--csv", type=Path, default=None, help="override (single instrument)")
    parser.add_argument("--decision-minutes", type=int, default=60, choices=[5, 15, 60])
    parser.add_argument(
        "--spend-holdout",
        action="store_true",
        help="ONE-TIME: evaluate the reserved final-7d holdout (60m only); "
        "marker-guarded, refuses any second run",
    )
    return parser.parse_args(argv)


def newest_dataset(instrument: str) -> Path | None:
    processed = ROOT / "data" / "processed"
    candidates = sorted(
        processed.glob(f"{instrument}_1m_*.csv"), key=lambda p: p.stat().st_mtime
    )
    return candidates[-1] if candidates else None


def targets_for(bars_1m, decision_minutes: int = 60) -> list[int]:
    """Causal MRv3 targets per 1m bar (indicators use bars up to each close)."""
    decision_bars = aggregate_bars(
        bars_1m, source_minutes=1, target_minutes=decision_minutes
    )
    decision_targets = mean_reversion_v3_targets(decision_bars)
    return forward_fill_targets(
        decision_bars, decision_targets, bars_1m, target_minutes=decision_minutes
    )


def evaluate_instrument(instrument: str, bars_1m, decision_minutes: int = 60) -> dict:
    targets_1m = targets_for(bars_1m, decision_minutes)
    eval_n = len(bars_1m) - HOLDOUT_1M_BARS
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


def evaluate_segment(bars_1m, targets_1m, start: int, end: int) -> dict:
    """Simulate one fresh 100k segment [start, end) under every scenario.

    Identical mechanics to a walk-forward fold: flat start, no resting
    order, targets precomputed causally over the full series.
    """
    if not (0 <= start < end <= len(bars_1m)):
        raise ValueError(f"invalid segment [{start}, {end}) of {len(bars_1m)} bars")
    if len(targets_1m) != len(bars_1m):
        raise ValueError("targets must align 1:1 with bars")
    out: dict[str, dict] = {}
    for costs in SCENARIOS:
        res = simulate_maker(bars_1m[start:end], targets_1m[start:end], costs=costs)
        sim = res.sim
        out[costs.name] = {
            "segment_start_ts": bars_1m[start].ts.isoformat(),
            "segment_end_ts": bars_1m[end - 1].ts.isoformat(),
            "bars": end - start,
            "realized_pnl": str(sim.realized_pnl),
            "final_equity": str(sim.final_equity),
            "profitable_segment": sim.final_equity > STARTING_EQUITY,
            "fees": str(sim.total_fees),
            "funding": str(sim.total_funding),
            "max_drawdown_amount": str(sim.max_drawdown_amount),
            "turnover_notional": str(sim.turnover_notional),
            "fills": sim.num_fills,
            "orders_posted": res.orders_posted,
            "orders_fully_filled": res.orders_fully_filled,
            "orders_expired": res.orders_expired,
            "quantity_filled": str(res.quantity_filled),
        }
    return out


def evaluate_holdout_instrument(
    instrument: str, bars_1m, decision_minutes: int = 60
) -> dict:
    """The single-use final-7d evaluation for one instrument (candidate 60m)."""
    if len(bars_1m) <= HOLDOUT_1M_BARS:
        raise ValueError("dataset too short to contain a 7d holdout plus history")
    targets_1m = targets_for(bars_1m, decision_minutes)
    eval_n = len(bars_1m) - HOLDOUT_1M_BARS
    results = evaluate_segment(bars_1m, targets_1m, eval_n, len(bars_1m))
    base_ok = Decimal(results["maker-base"]["realized_pnl"]) > 0
    pess_ok = Decimal(results["maker-pessimistic"]["realized_pnl"]) > 0
    return {
        "instrument": instrument,
        "decision_minutes": decision_minutes,
        "bars_1m": len(bars_1m),
        "dataset_start_ts": bars_1m[0].ts.isoformat(),
        "dataset_end_ts": bars_1m[-1].ts.isoformat(),
        "holdout_start_ts": bars_1m[eval_n].ts.isoformat(),
        "holdout_end_ts": bars_1m[-1].ts.isoformat(),
        "holdout_bars": HOLDOUT_1M_BARS,
        "holdout_evaluated": True,
        "starting_equity": str(STARTING_EQUITY),
        "results": results,
        "pass_bar": {
            "maker-base>0": base_ok,
            "maker-pessimistic>0": pess_ok,
            "passed": base_ok and pess_ok,
        },
    }


def claim_holdout(marker_path: Path, payload: dict) -> None:
    """Atomically claim the single-use holdout spend (exclusive create)."""
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    with marker_path.open("x", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.flush()
        fh.write("\n")


def spend_holdout(args: argparse.Namespace, instruments: list[str]) -> int:
    """ONE-TIME holdout evaluation. Marker claimed BEFORE any PnL exists."""
    if args.decision_minutes != 60:
        print("HOLDOUT_SPEND_REFUSED: candidate config is 60m decisions only")
        return 2
    if HOLDOUT_MARKER.exists():
        print(
            "HOLDOUT_ALREADY_SPENT: marker exists "
            f"({HOLDOUT_MARKER}); refusing to evaluate again"
        )
        return 3
    # Pre-validate datasets resolve (no PnL computed yet).
    paths: dict[str, Path] = {}
    for instrument in instruments:
        csv_path = args.csv or newest_dataset(instrument)
        if csv_path is None or not csv_path.exists():
            print(f"DATASET_NOT_FOUND: {instrument}: {csv_path}")
            return 2
        paths[instrument] = csv_path
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    claim_holdout(
        HOLDOUT_MARKER,
        {
            "claimed_at": datetime.now(UTC).isoformat(),
            "command": "maker_eval.py --spend-holdout",
            "decision_minutes": args.decision_minutes,
            "instruments": instruments,
            "pass_bar": "maker-base realized_pnl > 0 AND maker-pessimistic > 0 (per instrument)",
            "note": "single-use holdout spend; claimed before evaluation",
        },
    )
    print(f"HOLDOUT CLAIMED ({HOLDOUT_MARKER}); evaluating final 7d once...")
    payload: dict = {
        "spent_at": stamp,
        "decision_minutes": args.decision_minutes,
        "marker": str(HOLDOUT_MARKER),
        "instruments": {},
    }
    overall_passed = True
    for instrument in instruments:
        result = evaluate_holdout_instrument(
            instrument,
            csv_to_bars(paths[instrument].read_bytes()),
            args.decision_minutes,
        )
        result["dataset_csv"] = str(paths[instrument])
        payload["instruments"][instrument] = result
        overall_passed = overall_passed and result["pass_bar"]["passed"]
        print(
            f"[{instrument} @{args.decision_minutes}m HOLDOUT] "
            f"segment={result['holdout_start_ts']}..{result['holdout_end_ts']} "
            f"bars={result['holdout_bars']}"
        )
        for name, row in result["results"].items():
            print(
                f"  {name:18s} realized={row['realized_pnl']:>16s} "
                f"final_equity={row['final_equity']:>16s} "
                f"profitable={row['profitable_segment']} "
                f"fills={row['fills']:4d} posted={row['orders_posted']:4d} "
                f"expired={row['orders_expired']:3d} dd={row['max_drawdown_amount']}"
            )
        pb = result["pass_bar"]
        print(
            f"  PASS_BAR maker-base>0={pb['maker-base>0']} "
            f"maker-pessimistic>0={pb['maker-pessimistic>0']} passed={pb['passed']}"
        )
    payload["overall_pass_bar_passed"] = overall_passed
    out_path = ROOT / "reports" / "generated" / f"maker-holdout-{stamp}.json"
    out_path.write_text(json.dumps(payload, indent=2))
    print(f"OVERALL_PASS_BAR_PASSED={overall_passed}")
    print(f"WROTE: {out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    instruments = [s.strip() for s in args.instruments.split(",") if s.strip()]
    if args.spend_holdout:
        return spend_holdout(args, instruments)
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
