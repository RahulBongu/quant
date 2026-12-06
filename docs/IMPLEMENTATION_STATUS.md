# Implementation status (2026-12-06 session)

**Live trading: DISABLED** (`LIVE_TRADING_ENABLED=False`, no live adapter exists).

## Current phase

Phases 0–3 and 5 PASS; Phase 4 PARTIAL (functional tracker, heavy tooling
deferred D-006); Phase 6 PARTIAL (replay paper + fault injection PASS,
sustained live-feed run NOT VERIFIED); Phase 7 NOT READY (no candidate
passes gates); Phase 8 DISABLED by design. See IMPLEMENTATION_ROADMAP.md.

## What was actually implemented

- Phase 0: WSL env, pinned deps + lockfile, `scripts/nautilus_spike.py`
  (official rc10 API pattern, synthetic) — SPIKE_PASS with 2 fills.
- Phase 1: Binance public BTCUSDT 1m loader + fixture parser, immutable raw
  archive, deterministic CSV normalization, manifests w/ SHA-256, Parquet
  export, full validation report. Live fetch verified: 500 bars, ok=true.
- Phase 2: StrategySpec contract + EMA-trend / breakout / mean-reversion
  causal targets with specs (thesis/entry/exit/sizing/horizon/failure modes).
- Phase 3: Decimal ledger (avg-cost, fees, funding, equity, drawdown, daily
  P&L), cost-preset simulator (next-bar execution, spread/slippage, funding,
  partial fills), chronological split + single-use holdout guard.
- Phase 4: Registry + append-only JSON experiment tracker, predeclared
  promotion gates (paper-only ceiling), deterministic failure diagnosis.
- Phase 5: Fail-closed risk gateway (all playbook controls), kill switch,
  order state machine, idempotent OrderManager, reconciliation, snapshot
  restart recovery.
- Phase 6: PaperRuntime over ReplaySource (pending-intent next-bar fills),
  stale/disconnect fault injection, structured PaperReport.
- Docs: all MI §8 files + reports/phase-0.md + decisions 0001/D-001..D-009.

## Tests

WSL: **42 passed**, Ruff clean. Windows Python: 39 passed, 3 skipped.
Failures encountered and fixed are recorded honestly in TEST_REPORT.md
(spike API misuse, missing pandas for rc10 reports, 2 test-fixture bugs).

## Phase acceptance

- P0 PASS · P1 PASS · P2 PASS · P3 PASS · P4 PARTIAL (tool substitution) ·
  P5 PASS · P6 PARTIAL (exit condition “sustained paper run” NOT met) ·
  P7 NOT READY · P8 DISABLED.

## Known defects / limitations / blockers

- No live-feed paper source yet (blocker for P6 exit; no credentials needed
  for public polling — next step below).
- `data/raw|processed` and `reports/generated` are local-only (gitignored):
  dataset hashes are recorded, bytes are not in git.
- Ledger equity skips instruments without a mark; daily P&L attributes the
  first curve point to no day (documented in code).
- NautilusTrader rc10 is pre-release; used only for the isolated spike.
- pip-audit / secret scan not run. No MLflow/LangGraph/Optuna (D-006).
- Baselines lose under base costs on the verified sample — by design they
  are comparators, and no promotion is recommended or possible in-code.

## Next concrete step

Implement a bounded public-feed polling bar source (REST klines, same
parser), run a predeclared multi-hour paper session with daily report +
incident log, then re-run `scripts/run_checks.sh` and update this file.
Only after that: longer paginated dataset + walk-forward evaluation.
