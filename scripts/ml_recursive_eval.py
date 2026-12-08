"""ML-H01 recursive evaluation: development walk-forward + one-shot spend.

Modes:
- (default) metadata only: dataset shape + reserved-holdout bounds.
  NEVER computes strategy outcomes.
- `--dev`: expanding-window recursive walk-forward on the
  DEVELOPMENT region only (bars [0, n-336)). Fits the frozen model,
  refits every 168 bars, feeds targets to the taker simulator under
  optimistic/base/pessimistic presets. Records the experiment in the
  JSON registry (failures retained). Holdout bars are never touched.
- `--spend-holdout`: ONE-TIME evaluation of the final 336 bars.
  Marker (`reports/generated/ml-h01-spent.json`) claimed BEFORE any
  model is fit or PnL computed; a second invocation refuses and
  computes nothing.

Frozen spec: docs/ATTEMPT2_PROTOCOL.md Appendix B (ML-H01).
Simulation only — this script can never place orders.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from quant_lab import LIVE_TRADING_ENABLED
from quant_lab.backtest.simulator import BASE, OPTIMISTIC, PESSIMISTIC, simulate
from quant_lab.backtest.walkforward import STARTING_EQUITY
from quant_lab.data.aggregation import aggregate_bars
from quant_lab.data.store import csv_to_bars
from quant_lab.ml.features import WARMUP_BARS, causal_features, direction_labels
from quant_lab.ml.model import FROZEN_PARAMS, train_predict_proba
from quant_lab.ml.recursive import (
    INITIAL_TRAIN_END,
    RETRAIN_STEP,
    recursive_predictions,
)
from quant_lab.research.registry import (
    ExperimentRecord,
    StrategyRegistry,
    now_iso,
)
from quant_lab.strategies.spec import StrategySpec, canonical_hash

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "ml-h01"
HOLDOUT_BARS = 336  # frozen (14 days of hourly bars)
EXPECTED_1H_BARS = 17_544  # 731 days x 24: [2024-01-01, 2026-01-01) hourly completeness
MIN_HOLDOUT_FILLS = 30  # frozen meaning gate
HOLDOUT_MARKER = ROOT / "reports" / "generated" / "ml-h01-spent.json"
REGISTRY_PATH = ROOT / "reports" / "generated" / "ml-experiments.json"
PRODUCT = "BTC-USD"

COSTS = [OPTIMISTIC, BASE, PESSIMISTIC]


def ml_spec() -> StrategySpec:
    return StrategySpec(
        name="recursive_hist_gradient_boosting_direction",
        version="1.0.0",
        thesis=(
            "Conditional 1h direction contains learnable nonlinear "
            "interactions (momentum, mean-reversion, volatility, "
            "volume, time-of-day); recursive expanding-window refits "
            "keep every prediction out-of-sample."
        ),
        inputs=("close", "open", "high", "low", "volume"),
        entry_rule="p_up>=0.60 -> long target +1; p_up<=0.40 -> short target -1",
        exit_rule="otherwise flat target 0 (threshold dead-band)",
        sizing_interface="unit target via existing simulator (1 unit)",
        expected_holding_period="hours (next-bar execution, weekly refits)",
        failure_modes=(
            "regime shifts faster than weekly refits",
            "costs exceeding directional edge",
            "nonstationary feature-label relationships",
        ),
        params={
            "model": "HistGradientBoostingClassifier",
            "model_params": dict(FROZEN_PARAMS),
            "initial_train_end": INITIAL_TRAIN_END,
            "retrain_step": RETRAIN_STEP,
            "warmup_bars": WARMUP_BARS,
            "embargo_bars": 1,
            "long_threshold": 0.60,
            "short_threshold": 0.40,
            "holdout_bars": HOLDOUT_BARS,
        },
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", default=PRODUCT)
    parser.add_argument("--csv", type=Path, default=None, help="override 1m dataset path")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dev",
        action="store_true",
        help="development-region recursive walk-forward (never touches holdout)",
    )
    mode.add_argument(
        "--spend-holdout",
        action="store_true",
        help="ONE-TIME: evaluate the frozen final-336-bar holdout; marker-guarded",
    )
    return parser.parse_args(argv)


def newest_dataset(product: str) -> Path | None:
    prefix = product.replace("-", "") + "_1m_"
    candidates = sorted(DATA_DIR.glob(f"{prefix}*.csv"), key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else None


def load_hourly(csv_path: Path):
    bars_1m = csv_to_bars(csv_path.read_bytes())
    bars_1h = aggregate_bars(bars_1m, source_minutes=1, target_minutes=60)
    return bars_1h


def _segment_metrics(bars, targets, start: int, end: int) -> dict:
    """Simulate [start, end) fresh-flat under every taker preset."""
    out: dict[str, dict] = {}
    for costs in COSTS:
        res = simulate(bars[start:end], targets[start:end], costs=costs)
        out[costs.name] = {
            "segment_start_ts": bars[start].ts.isoformat(),
            "segment_end_ts": bars[end - 1].ts.isoformat(),
            "bars": end - start,
            "realized_pnl": str(res.realized_pnl),
            "final_equity": str(res.final_equity),
            "profitable_segment": res.final_equity > STARTING_EQUITY,
            "fees": str(res.total_fees),
            "funding": str(res.total_funding),
            "max_drawdown_amount": str(res.max_drawdown_amount),
            "turnover_notional": str(res.turnover_notional),
            "fills": res.num_fills,
        }
    return out


def _assert_dev_only_end(n: int) -> int:
    dev_end = n - HOLDOUT_BARS
    if dev_end <= INITIAL_TRAIN_END:
        raise ValueError("dataset too short: no development folds fit before holdout")
    return dev_end


def run_dev(bars) -> dict:
    """Development-region recursive walk-forward (holdout untouched)."""
    dev_end = _assert_dev_only_end(len(bars))
    # Slice first: development features/labels are constructed without
    # ever passing reserved-holdout bars into the feature pipeline.
    dev_bars = bars[:dev_end]
    names, X = causal_features(dev_bars)
    y = direction_labels(dev_bars)
    result = recursive_predictions(X, y, dev_end=len(dev_bars), fit_predict=train_predict_proba)
    targets = [int(t) for t in result["targets"]]
    segments = _segment_metrics(dev_bars, targets, INITIAL_TRAIN_END, len(dev_bars))
    # Per-fold segment PnL is intentionally NOT sliced per fold here:
    # one continuous out-of-sample stream from a fresh flat start at
    # INITIAL_TRAIN_END is the walk-forward PnL (positions carry across
    # refit boundaries exactly as a live recursive learner would).
    metrics = {
        "features": names,
        "folds": result["folds"],
        "dev_segment": segments,
        "holdout_evaluated": False,
        "live_trading_enabled": LIVE_TRADING_ENABLED,
    }
    return metrics


def record_dev_experiment(csv_path: Path, bars, metrics: dict) -> None:
    spec = ml_spec()
    registry = (
        StrategyRegistry.load_json(REGISTRY_PATH) if REGISTRY_PATH.exists() else StrategyRegistry()
    )
    registry.register(spec)
    from quant_lab.data.store import sha256_hex

    data_hash = sha256_hex(csv_path.read_bytes())
    dev = metrics["dev_segment"]
    record_metrics = {
        "base_realized_pnl": dev["base"]["realized_pnl"],
        "pessimistic_realized_pnl": dev["pessimistic"]["realized_pnl"],
        "base_final_equity": dev["base"]["final_equity"],
        "base_fills": dev["base"]["fills"],
        "folds": len(metrics["folds"]),
    }
    registry.record_experiment(
        ExperimentRecord(
            experiment_id=f"ml-h01-dev-{canonical_hash({'d': data_hash, 's': spec.spec_hash})[:8]}",
            spec_name=spec.name,
            spec_version=spec.version,
            spec_hash=spec.spec_hash,
            data_sha256=data_hash,
            params=dict(spec.params),
            metrics=record_metrics,
            cost_model="taker optimistic/base/pessimistic",
            git_commit="",
            ts=now_iso(),
            hypothesis="ML-H01 (ATTEMPT2_PROTOCOL Appendix B): recursive HGB direction classifier",
        )
    )
    registry.save_json(REGISTRY_PATH)


def claim_holdout(marker_path: Path, payload: dict) -> None:
    """Atomically claim the single-use holdout spend (exclusive create)."""
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    with marker_path.open("x", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.flush()
        fh.write("\n")


def pass_bar(results: dict) -> tuple[bool, list[str]]:
    """Frozen meaning gates on the holdout segment."""
    reasons: list[str] = []
    base_pnl = Decimal(results["base"]["realized_pnl"])
    pess_pnl = Decimal(results["pessimistic"]["realized_pnl"])
    if base_pnl <= 0:
        reasons.append(f"base realized_pnl={base_pnl} not > 0")
    if pess_pnl <= 0:
        reasons.append(f"pessimistic realized_pnl={pess_pnl} not > 0")
    if results["base"]["fills"] < MIN_HOLDOUT_FILLS:
        reasons.append(
            f"base fills={results['base']['fills']} below minimum {MIN_HOLDOUT_FILLS}"
        )
    if Decimal(results["base"]["final_equity"]) <= STARTING_EQUITY:
        reasons.append("base final_equity not > starting equity 100000")
    return (not reasons), reasons


def spend_holdout(args: argparse.Namespace, bars, csv_path: Path) -> int:
    """ONE-TIME holdout spend. Marker claimed BEFORE any model fit."""
    if len(bars) != EXPECTED_1H_BARS:
        print(
            f"DATASET_SHAPE_REFUSED: expected exactly {EXPECTED_1H_BARS} hourly "
            f"bars for the frozen window, got {len(bars)}"
        )
        return 2
    if HOLDOUT_MARKER.exists():
        print(
            "HOLDOUT_ALREADY_SPENT: marker exists "
            f"({HOLDOUT_MARKER}); refusing to evaluate again"
        )
        return 3
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    claim_holdout(
        HOLDOUT_MARKER,
        {
            "claimed_at": datetime.now(UTC).isoformat(),
            "command": "ml_recursive_eval.py --spend-holdout",
            "protocol": "docs/ATTEMPT2_PROTOCOL.md Appendix B (ML-H01)",
            "product": args.product,
            "dataset_csv": str(csv_path),
            "holdout_bars": HOLDOUT_BARS,
            "pass_bar": "base and pessimistic realized > 0, base fills >= 30, "
            "base final_equity > 100000",
            "note": "single-use ML holdout spend; claimed before evaluation",
        },
    )
    print(f"HOLDOUT CLAIMED ({HOLDOUT_MARKER}); evaluating final {HOLDOUT_BARS} bars once...")
    # Recursive learner over the FULL series, but predictions are only
    # consumed/emitted for the holdout block (dev folds were already
    # produced by the --dev run; recomputing them here is deterministic
    # and keeps the holdout folds' training data complete).
    _, X = causal_features(bars)
    y = direction_labels(bars)
    n = len(bars)
    holdout_start = n - HOLDOUT_BARS
    result = recursive_predictions(
        X, y, dev_end=n, fit_predict=train_predict_proba
    )
    targets = [int(t) for t in result["targets"]]
    segments = _segment_metrics(bars, targets, holdout_start, n)
    passed, reasons = pass_bar(segments)
    payload = {
        "spent_at": stamp,
        "marker": str(HOLDOUT_MARKER),
        "result": {
            "instrument": args.product,
            "venue": "coinbase",
            "bars_1h": n,
            "holdout_start_ts": bars[holdout_start].ts.isoformat(),
            "holdout_end_ts": bars[-1].ts.isoformat(),
            "holdout_bars": HOLDOUT_BARS,
            "starting_equity": str(STARTING_EQUITY),
            "segments": segments,
            "pass_bar": {"passed": passed, "failure_reasons": reasons},
            "dataset_csv": str(csv_path),
        },
    }
    out_path = ROOT / "reports" / "generated" / f"ml-h01-holdout-{stamp}.json"
    out_path.write_text(json.dumps(payload, indent=2))
    print(
        f"[ML-H01 HOLDOUT] segment={payload['result']['holdout_start_ts']}.."
        f"{payload['result']['holdout_end_ts']} bars={HOLDOUT_BARS}"
    )
    for name, row in segments.items():
        print(
            f"  {name:14s} realized={row['realized_pnl']:>16s} "
            f"final_equity={row['final_equity']:>16s} "
            f"profitable={row['profitable_segment']} fills={row['fills']:4d}"
        )
    print(f"  PASS_BAR passed={passed} reasons={reasons}")
    print(f"WROTE: {out_path}")
    return 0


def dataset_info(product: str, csv_path: Path | None) -> int:
    """Metadata ONLY (no features/model/PnL)."""
    if csv_path is None or not csv_path.exists():
        print(f"DATASET_NOT_FOUND: {product}: {csv_path}")
        return 2
    bars = load_hourly(csv_path)
    if not bars:
        print("DATASET_EMPTY")
        return 2
    holdout_start = max(len(bars) - HOLDOUT_BARS, 0)
    print(
        f"[ML-H01 {product} 1h] bars={len(bars)} "
        f"range={bars[0].ts.isoformat()}..{bars[-1].ts.isoformat()} "
        f"holdout_reserved_from={bars[holdout_start].ts.isoformat()} "
        f"expected_bars={EXPECTED_1H_BARS} complete={len(bars) == EXPECTED_1H_BARS}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    if LIVE_TRADING_ENABLED:
        print("REFUSED: live trading is disabled in this codebase")
        return 4
    args = parse_args(argv)
    csv_path = args.csv or newest_dataset(args.product)
    if args.spend_holdout:
        if csv_path is None or not csv_path.exists():
            print(f"DATASET_NOT_FOUND: {args.product}: {csv_path}")
            return 2
        bars = load_hourly(csv_path)
        return spend_holdout(args, bars, csv_path)
    if args.dev:
        if csv_path is None or not csv_path.exists():
            print(f"DATASET_NOT_FOUND: {args.product}: {csv_path}")
            return 2
        bars = load_hourly(csv_path)
        try:
            metrics = run_dev(bars)
        except Exception as exc:  # noqa: BLE001 - CLI boundary: report + exit 2
            print(f"DEV_RUN_FAILED: {type(exc).__name__}: {exc}")
            return 2
        record_dev_experiment(csv_path, bars, metrics)
        dev = metrics["dev_segment"]
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out_path = ROOT / "reports" / "generated" / f"ml-h01-dev-{stamp}.json"
        out_path.write_text(json.dumps(metrics, indent=2, default=str))
        print(f"[ML-H01 DEV] folds={len(metrics['folds'])} segment "
              f"{dev['base']['segment_start_ts']}..{dev['base']['segment_end_ts']}")
        for name, row in dev.items():
            print(
                f"  {name:14s} realized={row['realized_pnl']:>16s} "
                f"final_equity={row['final_equity']:>16s} fills={row['fills']:5d}"
            )
        print(f"WROTE: {out_path}")
        print(f"REGISTRY: {REGISTRY_PATH}")
        return 0
    return dataset_info(args.product, csv_path)


if __name__ == "__main__":
    sys.exit(main())
