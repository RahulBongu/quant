# Implementation status (updated 2026-12-10, v0.22.0 reliability hardening)

**Live trading: DISABLED** (`LIVE_TRADING_ENABLED=False`, no mainnet adapter;
optional Spot Testnet instrumentation only, fake funds).

## Current phase

Phases 0–3, 5 and 6 PASS; Phase 4 PARTIAL (functional tracker, heavy tooling
deferred D-006); Phase 7 NOT READY (maker candidate failed the spent
holdout 2026-12-08; no candidate promoted); Phase 8
DISABLED by design. See IMPLEMENTATION_ROADMAP.md.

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
- Phase 6: PaperRuntime (replay + live), stale/disconnect fault injection,
  bounded public-feed polling source (`data/live_feed.py`: closed bars only,
  dedupe, gap/stale/malformed ⇒ FeedIntegrityError stop), online targets,
  and `scripts/paper_session.py`. Verified live 2026-12-07: predeclared
  45-minute BTCUSDT session, 45 polls, 346 bars, 3 simulated fills,
  0 incidents, 0 rejections, exit 0; artifacts in
  `reports/generated/paper-session-20261207T124104Z/` (local-only).
- Dataset + walk-forward (2026-12-07): paginated 30-day BTCUSDT 1m history
  (43,200 bars, validation ok=true, per-page immutable raw archive) and
  rolling-origin evaluation (`backtest/walkforward.py`, 16 folds, 7d holdout
  reserved untouched). Result: all baselines lose in ~every fold under base
  costs (win_rate 0.00–0.06); costs + 1m churn dominate. No promotion.
- Timeframe × turnover grid (2026-12-07): complete-bucket aggregation to
  5m/15m/60m (`data/aggregation.py`) + v2 dead-band/margin/flat-through
  rules (`*_v2_targets`, `v2_specs()`). Losses shrink ~10× per timeframe
  step; v2 cuts 1m unit turnover sharply (ema fees 95k→14k). Best cell
  mean_reversion_v2@60m: base +2,327 / pessimistic −208 over 15 folds —
  noise-level, single falling-market regime. Still no gate-passing
  candidate; holdout UNSPENT.
- 90-day replication (2026-12-07): 129,600 bars; 75 folds at 15m/60m.
  The 30d-positive cells do not replicate (MRv2@60m base +1,213 win 0.35,
  pessimistic −12,071). Gross signal ≈ costs — no candidate promoted.
  Paper-session machinery extended for aggregated timeframes (streaming
  complete buckets, paginated warmup fetch >1000 bars).
- 60m paper session #1 (2026-12-07): 90 clean polls, 2 live buckets, flat
  targets, 0 fills — then a transient DNS failure stopped the run
  fail-closed (exit 3, kill switch engaged): the safety path verified live.
  Bounded poll retries added (logged; exhaustion still stops everything).
- 60m paper session #2 (2026-12-07): clean completion after the retry fix
  — 120/120 polls, exit 0, 0 incidents, 2 live hourly buckets (flat, 0 fills).
- 180d + regime-filtered v3 (2026-12-07): 259,200 bars; trend-gated MRv3
  and vol-gated breakout_v3 (params predeclared in specs before the run).
  165 folds: filters cut costs ~25% and pessimistic losses, but no edge —
  best cells (MRv2/MRv3@60m) base-positive ~+80/fold noise-level,
  pessimistic-negative. Baselines remain comparators; holdout UNSPENT.
- Funding-gate hypothesis (2026-12-07): perp funding plumbing (540 records,
  180d) + MRv4 (MRv3 + funding-sign entry gate, predeclared pass bar).
  Rejected: fails both criteria @60m (base +1,845 < MRv3 +13,247;
  pessimistic −12,624 < 0). Funding sign alone carries no usable edge here.
- MR sensitivity study (2026-12-07): predeclared 3×4 grid (entry_z ×
  trend_tolerance) @60m/180d. **12/12 cells base-positive (plateau, anchor
  tol=1.0 reproduces MRv2 exactly), 12/12 pessimistic-negative.** Robust
  but tiny gross edge (~+0.01–0.12%/fold) surviving only base costs —
  costs, not parameters, are the binding constraint. No promotion.
- Cross-instrument replication (2026-12-07): ETHUSDT + SOLUSDT 180d.
  MR@60m sensitivity 12/12 base-positive on BOTH (36/36 cells across
  BTC/ETH/SOL) — tiny gross>base-costs edge is family-real; pessimistic
  ≈0-to-negative everywhere. Still no gate-passing candidate.
- Maker execution (2026-12-07): resting-limit simulator on 1m bars
  (hourly MRv3 decisions forward-filled; touch/trades-through fills,
  expiry, adverse-selection haircuts, rebate scenarios). **Pass bar met
  on BTC/ETH/SOL under all scenarios** (BTC base +25,774 / pessimistic
  +20,629 vs taker +13,247 / −14,703). Execution model was the binding
  constraint. Caveat: fill assumptions unvalidated live — paper
  validation required before any gate use. Holdouts still UNSPENT.
- Maker stress tests (2026-12-07; 12h live session aborted by owner
  decision after ~2 min, warmup replay only): edge survives each
  individual stress (offset ≤10bp, touch=0, adverse ≤10bp breakeven ≈15bp,
  queue caps to 0.05% of volume, fee +5bp); combined-worst stacked
  extremes break it (−5,416). Streaming MakerEngine extracted from batch
  simulator with bit-identical totals.
- Maker paper 2h attempt (2026-12-07): aborted by owner after ~33 min
  live (1 flat decision, 0 live fills; warmup replay 4 fills). Relaunched
  at owner request to complete the live-fill validation.
- Maker paper 2h completed (2026-12-08): clean exit 0, 120/120 polls,
  0 incidents; live targets flat both hours → **0 live fills** (machinery
  proven live; live fill behaviour still unvalidated — no triggers fired).
- Maker paper 12h (2026-12-08): aborted by owner after ~2 min (system
  cannot stay on 12h; warmup replay only). Replaced by lowered-threshold
  fill-probe (15m, entry_z=1.0) to measure live fill mechanics in ~2h.
- Maker @15m decisions (2026-12-08): base-positive all instruments but
  pessimistic FAILS on BTC (−3,653) and ETH (−59) — denser decisions scale
  adverse costs. 60m remains the candidate config; 15m not justified live.
- Spot Testnet execution path (2026-12-08): optional fill-mechanics
  instrumentation (`execution/binance_testnet.py`, `execution/testnet_maker.py`,
  `scripts/maker_testnet_session.py`). Testnet host allowlist only, keys from
  env/scoped `.env` (never logged), dry-run default, `--execute` explicit,
  risk gateway on every order, one resting order, expiry + exit cleanup.
  17 offline tests (signing, host guard, redaction, filters, fill/expiry/
  lost-order state machine); dry-run and missing-credential paths smoke-run.
  Owner-supplied testnet keys validated (`--check` OK, 2026-12-08); two
  probe sessions have run (below). Mainnet remains impossible.
- Fill-probe (2026-12-08): 2h paper session at 15m decisions, entry_z=1.0
  (labelled instrumentation, not strategy evidence) COMPLETED clean (exit 0,
  120/120 polls, 0 incidents): 8 live decisions, 1 order posted+filled
  (BUY 1.0 @ 46,989.37 simulated), position open at end, 0 live exits.
- Spot Testnet probe #1: aborted ~2 min into live phase by an operator
  shell-timeout error; its single order had venue-FILLED before the kill
  (verified clean: 0 open orders).
- Attempt #2 transfer run (2026-12-08, owner no-wait directive):
  hypothesis A2-XFER-01 frozen pre-download (ATTEMPT2_PROTOCOL App. A);
  Coinbase BTC-USD 1h window [2025-06-01, 2026-06-01] downloaded +
  validated (8,761 bars, ok=true) — integrity only, **no PnL computed**;
  marker-guarded evaluator built + machinery byte-exact on development
  region. **Holdout SPENT 2026-12-08** (owner authorization, marker-
  guarded, refusal verified): base +689.22 (18 fills, meaning gates met)
  but pessimistic −5.53 → frozen pass bar NOT met → **transfer
  hypothesis REJECTED, no promotion** (TEST_REPORT #50, D-012). Segment
  consumed; never retune on it.
- Recursive ML run ML-H01 (2026-12-08, owner-directed): hypothesis frozen
  pre-download (ATTEMPT2_PROTOCOL Appendix B, D-013) — HistGradientBoosting
  direction classifier @1h on Coinbase BTC-USD, causal features +
  expanding-window weekly refits with embargoed labels. Package
  `src/quant_lab/ml/` + `scripts/ml_collect.py` +
  `scripts/ml_recursive_eval.py` built; 11 offline tests (causality
  prefix-invariance, embargo/fold discipline, gates, marker, full
  synthetic `run_dev` pipeline); sklearn 1.9.0 pinned. Frozen window
  downloaded+validated (1,052,640 1m bars, ok=true). **Development
  walk-forward FAILED decisively** (51 refits): optimistic +6,353 /
  base −61,911 / pessimistic −237,334 (948 fills) — turnover costs swamp
  any directional edge. Experiment recorded; **holdout (final 336 bars)
  UNSPENT** (marker absent); no promotion possible.
- Attempt #2 foundation (2026-12-08, owner-directed): forward collector
  (`scripts/attempt2_collect.py`) + frozen protocol
  (`docs/ATTEMPT2_PROTOCOL.md`). Isolated `data/attempt2/` archive
  seeded with last 7d as already-observed warmup (NOT untouched);
  append-only forward collection thereafter; holdout (final 14d) reserved
  by rule; ≥56d forward bars required before any spend; hypothesis
  template deliberately empty. **Zero evaluation of attempt-#2 data.**
- Spot Testnet probe #2 COMPLETED clean (2026-12-08, `maker-testnet-probe2`):
  exit 0, cleanup_ok, 120/120 polls, 0 incidents, risk 2 approved/0 rejected.
  2 orders posted, both venue-FILLED as maker within 3.5–5.1s (0 testnet
  commission), 0 canceled/expired; round trip −0.2325 USDT gross; session
  position flat at end; 0 open orders post-run. Mechanics validated
  end-to-end; mainnet queue/adverse-selection behaviour NOT validated
  (see TEST_REPORT row 45).
- Maker holdout SPENT (2026-12-08, owner-authorized, single-use @60m,
  marker-guarded; mechanics pre-validated byte-exact on known folds):
  **BTC FAIL** (base −1,664.07 / pessimistic −2,060.85), ETH nominal pass
  (+33.76/+33.26 — noise scale, 6 fills), SOL FAIL (−2.12/−2.14).
  Overall predeclared pass bar NOT met → **no promotion**; Phase 7 stays
  NOT READY. Holdouts CONSUMED (second invocation verified refused,
  computed nothing); spent segment must not be reused for tuning.
  See TEST_REPORT #46 / D-011.
- Docs: all MI §8 files + reports/phase-0.md + decisions 0001/D-001..D-013.

## Tests

WSL: **150 passed**, Ruff clean. Windows Python (`py -3`): **147 passed,
3 skipped** (Nautilus/Parquet-dependent). Clean-venv install from
`requirements.lock.txt` verified (ML + phase-0 subset green).
Failures encountered and fixed are recorded honestly in TEST_REPORT.md
(spike API misuse, missing pandas for rc10 reports, live-feed fixture bugs,
zero-warmup slicing bug, poll-window gap false-positive).

## Phase acceptance

- P0 PASS · P1 PASS · P2 PASS · P3 PASS · P4 PARTIAL (tool substitution) ·
  P5 PASS · P6 PASS (bounded predeclared 45-min live window, 0 incidents /
  mismatches; longer multi-hour runs still to accumulate) ·
  P7 NOT READY · P8 DISABLED.

## Known defects / limitations / blockers

- `data/raw|processed` and `reports/generated` are local-only (gitignored):
  dataset hashes are recorded, bytes are not in git.
- Ledger equity now fails closed if any open position lacks a finite
  mark (v0.22.0 hardening); daily P&L still attributes the first curve
  point to no day (documented in code).
- v0.22.0 intentionally makes malformed inputs fail earlier: invalid
  `Bar` values, non-canonical CSV, missing equity marks, and
  out-of-domain targets (`{-1,0,1}`) raise instead of propagating.
- NautilusTrader rc10 is pre-release; used only for the isolated spike.
- No MLflow/LangGraph/Optuna (D-006). `pip-audit` clean and pattern-based
  secret scan clean (2026-12-07); no gitleaks-grade history scan yet.
- Spot Testnet fills reflect testnet liquidity/price basis, not mainnet;
  they validate order mechanics but not strategy profitability. Probe
  sessions placed 3 orders total (probe #1: 1; probe #2: 2), all filled
  within seconds at zero testnet commission — that says little about
  mainnet queue priority or adverse selection.
- Baselines lose under base costs on the verified sample — by design they
  are comparators, and no promotion is recommended or possible in-code.
  The 45-min live paper session also lost slightly (realized −15.12 on
  100k, fees 5.86) — operational evidence only, not an edge claim.

## Next concrete step

Holdout verdict is in: the maker candidate FAILS untouched data (BTC-led;
TEST_REPORT #46, D-011) and is not promoted. Holdouts are consumed — do not
retune on the spent segment. **Close-out completed 2026-12-08** (owner
choice): lessons recorded (`docs/LESSONS_LEARNED.md`), release tagged
v0.17.0, candidate parked as documented negative evidence.
**Attempt #2 setup (owner-directed, same day):** forward data collection
running passively into the isolated attempt-#2 archive under a frozen
protocol (`docs/ATTEMPT2_PROTOCOL.md`) — holdout reserved by rule,
hypothesis not yet selected, nothing evaluated there. **Transfer run spent:** A2-XFER-01 FAILED its frozen pessimistic bar
(−5.53; TEST_REPORT #50, D-012) and is rejected; the candidate now has
two independent dataset failures. Forward collection continues in the
background at zero risk; any future attempt needs a new hypothesis on
unconsumed data.
No live trading; live remains DISABLED throughout.
