"""Rolling-origin (walk-forward) evaluation over a bar series.

Baselines have fixed parameters (nothing is fit), so walk-forward here is
rolling-origin out-of-sample evaluation: fold k simulates only its test
window, starting flat, using targets computed causally on the full series
(targets at bar t use only bars <= t — proven by truncation-invariance
tests). The final `holdout_bars` are reserved and NEVER simulated by this
module; the caller decides if/when to spend them exactly once.

Returns JSON-ready dicts (money as strings) for experiment records.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from quant_lab.backtest.simulator import CostModel, simulate
from quant_lab.data.models import Bar

STARTING_EQUITY = Decimal("100000")


@dataclass(frozen=True)
class Fold:
    train_start: int
    train_end: int
    test_start: int
    test_end: int


def rolling_folds(n: int, train_size: int, test_size: int, step: int) -> list[Fold]:
    """Expanding-history folds: train [0, train_end), test right after."""
    if train_size <= 0 or test_size <= 0 or step <= 0:
        raise ValueError("train_size, test_size, step must be > 0")
    folds: list[Fold] = []
    test_start = train_size
    while test_start + test_size <= n:
        folds.append(
            Fold(
                train_start=0,
                train_end=test_start,
                test_start=test_start,
                test_end=test_start + test_size,
            )
        )
        test_start += step
    if not folds:
        raise ValueError(
            f"no fold fits: n={n}, train_size={train_size}, test_size={test_size}"
        )
    return folds


def evaluate_walk_forward(
    bars: list[Bar],
    target_fns: dict[str, Callable[[list[Bar]], list[int]]],
    cost_models: list[CostModel],
    *,
    train_size: int,
    test_size: int,
    step: int,
    holdout_bars: int = 0,
    base_quantity: Decimal = Decimal("1"),
) -> dict:
    """Evaluate every strategy x cost model over rolling test windows."""
    if holdout_bars < 0 or holdout_bars >= len(bars):
        raise ValueError("holdout_bars must be >= 0 and leave bars to evaluate")
    eval_n = len(bars) - holdout_bars
    folds = rolling_folds(eval_n, train_size, test_size, step)
    targets_by_strategy = {
        name: fn(bars) for name, fn in target_fns.items()  # causal; sliced per fold
    }
    results: dict[str, dict[str, dict]] = {}
    for name, targets in targets_by_strategy.items():
        results[name] = {}
        for costs in cost_models:
            fold_rows = []
            for fold in folds:
                result = simulate(
                    bars[fold.test_start : fold.test_end],
                    targets[fold.test_start : fold.test_end],
                    costs=costs,
                    base_quantity=base_quantity,
                )
                fold_rows.append(
                    {
                        "test_start_ts": bars[fold.test_start].ts.isoformat(),
                        "test_end_ts": bars[fold.test_end - 1].ts.isoformat(),
                        "fills": result.num_fills,
                        "fees": str(result.total_fees),
                        "funding": str(result.total_funding),
                        "realized_pnl": str(result.realized_pnl),
                        "final_equity": str(result.final_equity),
                        "max_drawdown": str(result.max_drawdown_amount),
                        "turnover_notional": str(result.turnover_notional),
                    }
                )
            realized = [Decimal(r["realized_pnl"]) for r in fold_rows]
            wins = sum(1 for r in fold_rows if Decimal(r["final_equity"]) > STARTING_EQUITY)
            results[name][costs.name] = {
                "folds": len(fold_rows),
                "winning_folds": wins,
                "win_rate": wins / len(fold_rows),
                "total_realized_pnl": str(sum(realized, Decimal("0"))),
                "mean_realized_pnl": str(sum(realized, Decimal("0")) / len(realized)),
                "worst_fold_realized_pnl": str(min(realized)),
                "total_fees": str(
                    sum((Decimal(r["fees"]) for r in fold_rows), Decimal("0"))
                ),
                "total_fills": sum(r["fills"] for r in fold_rows),
                "worst_fold_max_drawdown": str(
                    max(Decimal(r["max_drawdown"]) for r in fold_rows)
                ),
                "fold_detail": fold_rows,
            }
    holdout = bars[eval_n:]
    return {
        "bars_total": len(bars),
        "dataset_start_ts": bars[0].ts.isoformat(),
        "dataset_end_ts": bars[-1].ts.isoformat(),
        "train_size": train_size,
        "test_size": test_size,
        "step": step,
        "starting_equity_per_fold": str(STARTING_EQUITY),
        "base_quantity": str(base_quantity),
        "holdout_bars": holdout_bars,
        "holdout_start_ts": holdout[0].ts.isoformat() if holdout else None,
        "holdout_end_ts": holdout[-1].ts.isoformat() if holdout else None,
        "holdout_evaluated": False,
        "results": results,
    }
