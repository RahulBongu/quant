"""Attempt #2 transfer-run evaluation (Coinbase BTC-USD 1h, frozen).

Protocol: docs/ATTEMPT2_PROTOCOL.md Appendix A — hypothesis frozen
BEFORE any historical data was downloaded. This script evaluates the
exact attempt-#1 candidate (MRv3 defaults + maker scenarios) on the
frozen window's final-336-bar holdout segment ONLY, via
`--spend-holdout`, guarded by an exclusive marker claimed BEFORE any
PnL is computed. A second invocation refuses without computing.

Without `--spend-holdout`, the script reports dataset integrity
metadata only (bar counts, window bounds) — NEVER strategy outcomes.
Development-region evaluation exists solely in tests (synthetic /
direct-slice reproduction), not as a CLI mode.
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
    simulate_maker,
)
from quant_lab.backtest.walkforward import STARTING_EQUITY
from quant_lab.data.store import csv_to_bars
from quant_lab.strategies.baselines import mean_reversion_v3_targets

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS: list[MakerCostModel] = [MAKER_OPTIMISTIC, MAKER_BASE, MAKER_PESSIMISTIC]
HOLDOUT_BARS = 336  # final 14 days of hourly bars (frozen protocol)
MIN_BASE_FILLS = 10  # meaning gate (frozen protocol)
PRODUCT = "BTC-USD"
HOLDOUT_MARKER = ROOT / "reports" / "generated" / "attempt2-xfer-spent.json"
DATA_DIR = ROOT / "data" / "attempt2-xfer"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", default=PRODUCT)
    parser.add_argument("--csv", type=Path, default=None, help="override dataset path")
    parser.add_argument(
        "--spend-holdout",
        action="store_true",
        help="ONE-TIME: evaluate the frozen final-336-bar holdout segment; "
        "marker-guarded, refuses any second run",
    )
    return parser.parse_args(argv)


def newest_dataset(product: str) -> Path | None:
    stem_prefix = product.replace("-", "") + "_1h_"
    candidates = sorted(DATA_DIR.glob(f"{stem_prefix}*.csv"), key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else None


def evaluate_segment(bars, targets, start: int, end: int) -> dict:
    """Simulate one fresh 100k segment [start, end) under every scenario."""
    if not (0 <= start < end <= len(bars)):
        raise ValueError(f"invalid segment [{start}, {end}) of {len(bars)} bars")
    if len(targets) != len(bars):
        raise ValueError("targets must align 1:1 with bars")
    out: dict[str, dict] = {}
    for costs in SCENARIOS:
        res = simulate_maker(bars[start:end], targets[start:end], costs=costs)
        sim = res.sim
        out[costs.name] = {
            "segment_start_ts": bars[start].ts.isoformat(),
            "segment_end_ts": bars[end - 1].ts.isoformat(),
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


def pass_bar(results: dict) -> tuple[bool, list[str]]:
    """Frozen protocol gate: base>0 AND pessimistic>0, plus meaning gates."""
    reasons: list[str] = []
    base = Decimal(results["maker-base"]["realized_pnl"])
    pess = Decimal(results["maker-pessimistic"]["realized_pnl"])
    if base <= 0:
        reasons.append(f"maker-base realized_pnl={base} not > 0")
    if pess <= 0:
        reasons.append(f"maker-pessimistic realized_pnl={pess} not > 0")
    if results["maker-base"]["fills"] < MIN_BASE_FILLS:
        reasons.append(
            f"maker-base fills={results['maker-base']['fills']} "
            f"below minimum {MIN_BASE_FILLS} (gate not meaningful)"
        )
    if Decimal(results["maker-base"]["final_equity"]) <= STARTING_EQUITY:
        reasons.append("maker-base final_equity not > starting equity 100000")
    return (not reasons), reasons


def evaluate_holdout(bars, product: str = PRODUCT) -> dict:
    """The single-use holdout evaluation (final 336 bars, MRv3 defaults)."""
    if len(bars) <= HOLDOUT_BARS:
        raise ValueError("dataset too short to contain a 336-bar holdout plus history")
    targets = mean_reversion_v3_targets(bars)
    eval_n = len(bars) - HOLDOUT_BARS
    results = evaluate_segment(bars, targets, eval_n, len(bars))
    passed, reasons = pass_bar(results)
    return {
        "instrument": product,
        "venue": "coinbase",
        "bars_1h": len(bars),
        "dataset_start_ts": bars[0].ts.isoformat(),
        "dataset_end_ts": bars[-1].ts.isoformat(),
        "holdout_start_ts": bars[eval_n].ts.isoformat(),
        "holdout_end_ts": bars[-1].ts.isoformat(),
        "holdout_bars": HOLDOUT_BARS,
        "holdout_evaluated": True,
        "starting_equity": str(STARTING_EQUITY),
        "signal": "mean_reversion_v3 defaults (lookback=20, entry_z=2.5, "
        "exit_z=0.5, regime_lookback=100, trend_tolerance=0.02) @1h",
        "results": results,
        "pass_bar": {"passed": passed, "failure_reasons": reasons},
    }


def claim_holdout(marker_path: Path, payload: dict) -> None:
    """Atomically claim the single-use spend (exclusive create)."""
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    with marker_path.open("x", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.flush()
        fh.write("\n")


def spend_holdout(args: argparse.Namespace) -> int:
    """ONE-TIME holdout evaluation. Marker claimed BEFORE any PnL exists."""
    if HOLDOUT_MARKER.exists():
        print(
            "HOLDOUT_ALREADY_SPENT: marker exists "
            f"({HOLDOUT_MARKER}); refusing to evaluate again"
        )
        return 3
    csv_path = args.csv or newest_dataset(args.product)
    if csv_path is None or not csv_path.exists():
        print(f"DATASET_NOT_FOUND: {args.product}: {csv_path}")
        return 2
    bars = csv_to_bars(csv_path.read_bytes())
    if len(bars) != 8761:
        print(
            f"DATASET_SHAPE_REFUSED: expected exactly 8761 hourly bars "
            f"for the frozen window [start, end] inclusive of both "
            f"hour-aligned endpoints, got {len(bars)}"
        )
        return 2
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    claim_holdout(
        HOLDOUT_MARKER,
        {
            "claimed_at": datetime.now(UTC).isoformat(),
            "command": "attempt2_xfer_eval.py --spend-holdout",
            "protocol": "docs/ATTEMPT2_PROTOCOL.md Appendix A (A2-XFER-01)",
            "product": args.product,
            "dataset_csv": str(csv_path),
            "holdout_bars": HOLDOUT_BARS,
            "pass_bar": "maker-base and maker-pessimistic realized > 0, "
            "base fills >= 10, base final_equity > 100000",
            "note": "single-use transfer-run spend; claimed before evaluation",
        },
    )
    print(f"HOLDOUT CLAIMED ({HOLDOUT_MARKER}); evaluating final 336 bars once...")
    result = evaluate_holdout(bars, args.product)
    result["dataset_csv"] = str(csv_path)
    payload = {"spent_at": stamp, "marker": str(HOLDOUT_MARKER), "result": result}
    out_path = ROOT / "reports" / "generated" / f"attempt2-xfer-{stamp}.json"
    out_path.write_text(json.dumps(payload, indent=2))
    print(
        f"[Coinbase {args.product} 1h HOLDOUT] segment="
        f"{result['holdout_start_ts']}..{result['holdout_end_ts']} "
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
    print(f"  PASS_BAR passed={pb['passed']} reasons={pb['failure_reasons']}")
    print(f"WROTE: {out_path}")
    return 0


def dataset_info(product: str, csv_path: Path | None) -> int:
    """Integrity metadata ONLY (no strategy computation, no PnL)."""
    if csv_path is None or not csv_path.exists():
        print(f"DATASET_NOT_FOUND: {product}: {csv_path}")
        return 2
    bars = csv_to_bars(csv_path.read_bytes())
    if not bars:
        print("DATASET_EMPTY")
        return 2
    eval_n = len(bars) - HOLDOUT_BARS
    print(
        f"[Coinbase {product} 1h] bars={len(bars)} "
        f"range={bars[0].ts.isoformat()}..{bars[-1].ts.isoformat()} "
        f"holdout_reserved_from={bars[max(eval_n, 0)].ts.isoformat() if eval_n >= 0 else 'N/A'} "
        f"validation_note=see collector manifest"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.spend_holdout:
        return spend_holdout(args)
    return dataset_info(args.product, args.csv or newest_dataset(args.product))


if __name__ == "__main__":
    sys.exit(main())
