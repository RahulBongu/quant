# Test report (actual outcomes, 2026-12-06)

Environment: WSL2 Ubuntu 26.04, Python 3.13.18, pytest 9.2.0, ruff 0.17.6,
nautilus_trader 2.0.0rc10 (`requirements.lock.txt`).

## Commands run and results

| # | Command | Outcome |
|---|---|---|
| 1 | `uv python install 3.13` (WSL) | Installed CPython 3.13.18 |
| 2 | `uv pip install nautilus_trader==2.0.0rc10 pytest ruff` | OK (7 packages); cross-fs hardlink fallback noted (D-002) |
| 3 | `.venv/bin/python scripts/nautilus_spike.py` (1st run) | FAIL (own bug): positional args into `StrategyConfig.__new__` → `TypeError: 'InstrumentId' object is not an instance of 'StrategyId'`. Fixed to official keyword pattern |
| 4 | spike (2nd run) | Backtest ran (fills at 1.10010/1.10070, PnL 70.00 in engine stats) but report generation failed: `ModuleNotFoundError: pandas` (rc10 requires pandas for reports) |
| 5 | `uv pip install pandas pyarrow` → pandas 3.1.2, pyarrow 26.0.1 | OK |
| 6 | spike (3rd run) | FAIL (own bug): checked `"BUY" in str(DataFrame)` — truncated display. Fixed to row-count assertion |
| 7 | spike (4th run) | **SPIKE_PASS**, exit 0; 2 fills, 1 position opened+closed |
| 8 | `bash scripts/run_checks.sh` (1st) | FAIL: 40 passed, 2 failed + 16 ruff errors. Failures: (a) mean-reversion fixture had zero window variance (std=0 ⇒ no signal — test bug, fixed fixture); (b) partial-fill test expected exactly 1.0 but geometric remainder gives 0.96875 after 5 fills (test expectation corrected to documented semantics). Ruff: line lengths/imports — fixed via `ruff format` + manual string fix |
| 9 | `bash scripts/run_checks.sh` (final) | **42 passed in 12.82s; Ruff: All checks passed** |
| 10 | Windows `py -3.13 -m pytest -q` | **39 passed, 3 skipped** (Nautilus×2 + Parquet absent on Windows — stdlib core is portable) |
| 11 | `scripts/demo_backtest.py` (synthetic seed 42, 1000 bars) | DEMO_PASS. Costs flip signs: e.g. ema_trend realized +5.54 optimistic → −0.58 base → −16.27 pessimistic. Synthetic data — no edge claim |
| 12 | `scripts/fetch_binance_sample.py` | **OK**: 500 BTCUSDT 1m bars; validation ok=true (0 dup/gap/invalid/outlier); raw sha256 `ffad524cdbc87d0f5ecf45b5bc16b33ec99f6f90de2c526cc6a696f8924688a7`; CSV manifest sha256 `5560919f2c1c0efad3ae38bfdd584772f650807afb2ab0f71d2255335dcbab59`; Parquet written |
| 13 | `scripts/run_baselines_on_dataset.py` | Completed. **All three baselines lose under base+pessimistic costs on train/validation/holdout of this 500-bar sample** (e.g. ema_trend holdout realized −761.59 base, −1624.19 pessimistic; mean_reversion validation −55.51 base despite +412.10 optimistic). No candidate meets promotion gates |
| 14 | `git status --short --ignored` | `.venv/`, `data/`, `reports/generated/`, caches correctly ignored; no secrets/datasets tracked |

## Coverage map (MI §7)

Data integrity ✓ · look-ahead (truncation invariance) ✓ · fees/funding/P&L/
drawdown exact-value ✓ · sizing/exposure/risk limits ✓ · duplicates/
idempotency ✓ · partial fills/rejects/disconnect/restart/reconcile ✓ ·
versioning/reproducibility (spec hash, manifest hash) ✓ · promotion gates ✓ ·
alert dedup/latency percentiles ✓.

## Not verified

- Sustained live-feed paper run (Phase 6 exit) — replay drills only.
- MLflow/LangGraph/Optuna integration — deferred (D-006), tracker substituted.
- pip-audit / secret-history scan — not run (see RISK_AND_SECURITY).
- NautilusTrader beyond the synthetic spike (no crypto-instrument backtest
  on rc10 yet; core simulator is the Phase 3 engine).
- Any profitability claim: none made; sample evidence is negative under
  realistic costs.

Generated JSON summaries from commands 11/13 live under
`reports/generated/` (gitignored, local evidence).
