"""Maker assumption stress tests on historical tape (BTCUSDT 180d).

Sweeps the generous assumptions behind the maker pass:
- price offset behind the decision close {0,1,2.5,5,10} bps
- touch-fill fraction {0,0.25,0.5,1.0}
- adverse-selection haircut {0,2,5,10,20} bps
- participation cap {None,1%,0.1%,0.05%} of bar volume per bar
- maker fee {-1bp,0,+5bp}
Same MRv3@60m decisions and 166 folds as maker_eval; holdout untouched.
Read: where do totals cross zero? (breakevens, not a search for winners)
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab.backtest.maker import (
    MAKER_BASE,
    MakerCostModel,
    forward_fill_targets,
    simulate_maker,
)
from quant_lab.backtest.walkforward import rolling_folds
from quant_lab.data.aggregation import aggregate_bars
from quant_lab.data.store import csv_to_bars
from quant_lab.strategies.baselines import mean_reversion_v3_targets

ROOT = Path(__file__).resolve().parents[1]
EXEC_PER_DAY = 1440


def scenarios() -> list[MakerCostModel]:
    base = MAKER_BASE
    out: list[MakerCostModel] = []
    for off in ("0", "1", "2.5", "5", "10"):
        out.append(replace(base, name=f"offset-{off}", price_offset_bps=Decimal(off)))
    for tf in ("0", "0.25", "1"):
        out.append(
            replace(base, name=f"touch-{tf}", touch_fill_fraction=Decimal(tf))
        )
    for adv in ("0", "5", "10", "20"):
        out.append(replace(base, name=f"adverse-{adv}", adverse_bps=Decimal(adv)))
    for cap in ("0.01", "0.001", "0.0005"):
        out.append(
            replace(base, name=f"cap-{cap}", participation_cap=Decimal(cap))
        )
    for fee in ("-0.0001", "0.0005"):
        out.append(replace(base, name=f"fee-{fee}", maker_fee_rate=Decimal(fee)))
    # combined worst case: everything unfavourable at once
    out.append(
        replace(
            base,
            name="combined-worst",
            price_offset_bps=Decimal("5"),
            touch_fill_fraction=Decimal("0"),
            adverse_bps=Decimal("10"),
            participation_cap=Decimal("0.001"),
            maker_fee_rate=Decimal("0.0002"),
        )
    )
    return out


def main() -> int:
    processed = ROOT / "data" / "processed"
    csvs = sorted(
        processed.glob("BTCUSDT_1m_*.csv"), key=lambda p: p.stat().st_mtime
    )
    if not csvs:
        print("DATASET_NOT_FOUND")
        return 2
    csv_path = csvs[-1]
    bars_1m = csv_to_bars(csv_path.read_bytes())
    hourly = aggregate_bars(bars_1m, source_minutes=1, target_minutes=60)
    hourly_targets = mean_reversion_v3_targets(hourly)
    targets_1m = forward_fill_targets(hourly, hourly_targets, bars_1m)
    eval_n = len(bars_1m) - 7 * EXEC_PER_DAY
    folds = rolling_folds(eval_n, 7 * EXEC_PER_DAY, EXEC_PER_DAY, EXEC_PER_DAY)
    volumes = sorted(float(b.volume) for b in bars_1m)
    median_vol = volumes[len(volumes) // 2]
    print(f"dataset={csv_path.name} bars1m={len(bars_1m)} folds={len(folds)} "
          f"median_1m_volume={median_vol:.2f} BTC")
    rows: dict[str, dict] = {}
    for costs in scenarios():
        total = Decimal("0")
        fees = Decimal("0")
        fills = posted = expired = 0
        for fold in folds:
            res = simulate_maker(
                bars_1m[fold.test_start : fold.test_end],
                targets_1m[fold.test_start : fold.test_end],
                costs=costs,
            )
            total += res.sim.realized_pnl
            fees += res.sim.total_fees
            fills += res.sim.num_fills
            posted += res.orders_posted
            expired += res.orders_expired
        rows[costs.name] = {
            "total_realized_pnl": str(total),
            "total_fees": str(fees),
            "fills": fills,
            "orders_posted": posted,
            "orders_expired": expired,
        }
        print(
            f"{costs.name:18s} realized={total:>16} fees={fees:>12} "
            f"fills={fills:5d} posted={posted:5d} expired={expired:4d}"
        )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = ROOT / "reports" / "generated" / f"maker-stress-{stamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "dataset_csv": str(csv_path),
                "median_1m_volume_btc": median_vol,
                "holdout_evaluated": False,
                "scenarios": rows,
            },
            indent=2,
        )
    )
    print(f"WROTE: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
