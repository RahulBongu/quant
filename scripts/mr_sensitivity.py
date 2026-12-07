"""Predeclared MR sensitivity study (entry_z x trend_tolerance) @60m.

Question: is MR@60m's near-breakeven a robust plateau or a lucky spike?
Grid (fixed before running): entry_z {2.0, 2.5, 3.0} x trend_tolerance
{0.01, 0.02, 0.05, 1.0}. tolerance=1.0 disables the trend gate and must
reproduce MRv2@60m fold totals (sanity anchor). Same 180d dataset, same
165 folds, same costs as the v2/v3 grid; holdout (final 7d) untouched.

Plateau rule (predeclared): >= 9/12 cells base-positive with contiguity.
This is a sensitivity analysis, NOT candidate selection: no cell may be
promoted from this grid (that would be post-hoc selection on eval folds).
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
from quant_lab.data.store import csv_to_bars
from quant_lab.strategies.baselines import mean_reversion_v3_targets

ROOT = Path(__file__).resolve().parents[1]
ENTRY_ZS = [2.0, 2.5, 3.0]
TOLERANCES = [0.01, 0.02, 0.05, 1.0]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=None)
    parser.add_argument("--instrument", default="BTCUSDT")
    parser.add_argument("--minutes", type=int, default=60)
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
    bars_1m = csv_to_bars(csv_path.read_bytes())
    bars = aggregate_bars(bars_1m, source_minutes=1, target_minutes=args.minutes)
    per_day = bars_per_day(args.minutes)
    cadence = funding_interval_bars(args.minutes)
    costs = [
        replace(BASE, name=f"base-{args.minutes}m", funding_interval_bars=cadence),
        replace(
            PESSIMISTIC,
            name=f"pessimistic-{args.minutes}m",
            funding_interval_bars=cadence,
        ),
    ]
    strategies = {
        f"mr_ez{ez}_tol{tol}": (
            lambda b, ez=ez, tol=tol: mean_reversion_v3_targets(
                b, entry_z=ez, trend_tolerance=tol
            )
        )
        for ez in ENTRY_ZS
        for tol in TOLERANCES
    }
    result = evaluate_walk_forward(
        bars,
        strategies,
        costs,
        train_size=7 * per_day,
        test_size=per_day,
        step=per_day,
        holdout_bars=7 * per_day,
        base_quantity=Decimal("1"),
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = ROOT / "reports" / "generated" / f"mr-sensitivity-{stamp}.json"
    out_path.write_text(
        json.dumps({"dataset_csv": str(csv_path), **result}, indent=2)
    )
    print(f"WROTE: {out_path}")
    print(
        f"bars={result['bars_total']} holdout_from={result['holdout_start_ts']} "
        f"evaluated={result['holdout_evaluated']}"
    )
    base_cost = f"base-{args.minutes}m"
    pess_cost = f"pessimistic-{args.minutes}m"
    print(f"{'tol\\ez':>8} " + "".join(f"{ez:>22}" for ez in ENTRY_ZS))
    positive = 0
    for tol in TOLERANCES:
        cells = []
        for ez in ENTRY_ZS:
            agg = result["results"][f"mr_ez{ez}_tol{tol}"][base_cost]
            pess = result["results"][f"mr_ez{ez}_tol{tol}"][pess_cost]
            val = Decimal(agg["total_realized_pnl"])
            positive += val > 0
            cells.append(f"{val:>10.0f}/{Decimal(pess['total_realized_pnl']):>9.0f}")
        print(f"{tol:>8} " + " ".join(cells))
    print(f"base-positive cells: {positive}/12 (plateau rule: >=9 with contiguity)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
