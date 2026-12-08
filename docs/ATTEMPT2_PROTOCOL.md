# Attempt #2 protocol — FROZEN 2026-12-08

Status: **SETUP ONLY. No hypothesis selected. No evaluation permitted**
until every gate below is satisfied. This document is the contract;
changing any term requires a new dated decision entry (D-012+) *before*
touching outcomes, and any change after inspecting outcomes voids the
attempt.

## Why a second attempt exists

Attempt #1 (MRv3-maker @60m) failed its spent holdout (TEST_REPORT #46,
D-011). The spent segment (final 7d of the Jun–Dec 2026 datasets) is
consumed evidence and will never be reused for tuning or selection.
Attempt #2 is legitimate only on **genuinely new data** with a **fresh
holdout reserved in advance** and a **new predeclared hypothesis**.

## Data — how it is collected (no evaluation involved)

- Collector: `scripts/attempt2_collect.py` (tests:
  `tests/test_attempt2_collect.py`).
- Archive: `data/attempt2/` — isolated from attempt #1 data.
  Raw pages write-once under `raw/pages/`; normalized
  `<INST>.csv` + `<INST>.manifest.json` + `state/<INST>.json`
  (head_ts, row_count, validation_ok) rewritten atomically per run.
- Instruments: BTCUSDT, ETHUSDT, SOLUSDT @1m (Binance public klines,
  no credentials, read-only).
- **Seed (2026-12-08T17:43Z)**: last 7 days imported as
  **already-observed warmup material only** (10,080 bars/instrument).
  Seed bars are NOT untouched and must never be described as holdout.
- **Forward appends**: subsequent runs append only bars newer than
  the archive head. Append-only rule: sealed-bar conflicts fail
  loudly and write nothing. Sole exception — the current head bar
  (seed captures the still-forming candle) may be corrected once by
  its sealed re-fetch within the head window (head−1m..head);
  open/high/low must still match (enforced by equality on the whole
  bar except inside that window).
- Run cadence: operator-driven (anytime; idempotent — a second run
  within the same minute appends 0). Validation failure exits 3 and
  writes nothing new.

## Reserved holdout — by rule, not by peeking

- The holdout is **the final 14 days (20,160 one-minute bars) of the
  dataset as it exists at spend time**, per instrument.
- It is reserved **by position in the archive**, never by inspecting
  dates/prices. Any evaluation script for attempt #2 must slice
  `[n-20160 : n]` as holdout and `[seed_end : n-20160]` as the only
  evaluable development region. The seed region is warmup-only.
- **No strategy, parameter, feature, or threshold selection may use
  any holdout bar for any purpose** (including "just looking",
  descriptive stats beyond the collector's own integrity checks,
  or sanity peeks).
- Minimum data before a spend may even be considered: **≥ 56 days**
  of forward (post-seed) bars per instrument (42d development +
  14d holdout), at which point the owner must explicitly authorize
  the spend, exactly as in attempt #1.

## Hypothesis — NOT YET SELECTED (template, frozen = empty)

No hypothesis is selected by this setup. When the owner selects one,
it must be recorded below **in full, before any outcome on attempt-#2
data is inspected**, and committed to git:

- Hypothesis ID / name / version:
- Economic rationale (why this should work, causally):
- Instrument(s) and decision timeframe:
- Exact signal definition (all parameters, no ranges, no "to be tuned"):
- Execution model (maker/taker scenarios by name):
- Predeclared primary gate(s) with numeric thresholds:
- Minimum fills/trades for the gate to be meaningful:
- Kill criteria (conditions under which the idea is abandoned unread):
- What would count as failure (must be stated before seeing results):

Rules: parameters frozen at spec (`v3_specs`-style hashes); a
sensitivity grid is permitted **only** if predeclared here in full
before evaluation; "portfolio of near-identical variants, pick the
best" is prohibited — one config, one gate, one spend.

## Spend procedure (when/if reached)

1. Implement the attempt-#2 evaluation mirroring attempt #1's
   discipline: marker-claimed single-use spend (`--spend-holdout`
   pattern in `scripts/maker_eval.py`), fresh 100k segment, causal
   targets computed over the full series and sliced.
2. **Validate the machinery first** on pre-holdout data only
   (reproduce known fold/segment results byte-exact) — as done for
   attempt #1 before its spend (`ebe96a0`).
3. Commit implementation + tests; run full suite green.
4. Owner explicitly authorizes the spend ("spend holdout" wording).
5. Single invocation; record verdict in TEST_REPORT (next row #),
   D-decision, CHANGELOG. Second invocation must refuse (verified).
6. Verdict applies as predeclared. **No promotion on a marginal/
   noise-scale pass without independent review** (Phase 7 rules).

## Absolute prohibitions

- Never evaluate, tune, or select on attempt-#1's spent segment
  (final 7d of Jun–Dec 2026 datasets) again — marker already claimed.
- Never describe seed bars (2026-12-01→2026-12-08) as untouched.
- Never backfill attempt-#2 bars from before the seed date into the
  development region (that data was observed during attempt #1).
- No mainnet anything. `LIVE_TRADING_ENABLED` stays `False`.
  Testnet remains mechanics-only (D-010), never a selection input.

## Appendix A — External-venue transfer run (owner-authorized 2026-12-08)

Owner decision: proceed immediately rather than wait ~56d for forward
data. This run uses **public Coinbase Exchange BTC-USD hourly candles**
— a venue/instrument never downloaded, evaluated, or used for any
selection in attempt #1 (Binance-only). This is a *different-evidence*
test, not a re-run: the frozen hypothesis below is the exact attempt-#1
candidate (specificity), evaluated on history nobody inspected.

### Frozen hypothesis (recorded before any historical download)

- **ID:** A2-XFER-01 `mean_reversion_v3@1h + maker execution` (v0.3.0 spec).
- **Rationale (causal, pre-stated):** if MRv3's edge is a real
  short-horizon mean-reversion phenomenon rather than a Binance-
  Jun–Nov-period artifact, the identical signal+maker mechanics should
  produce positive realized PnL on an independent venue's BTC history
  under the same cost scenarios. Failure anywhere = transfer rejected.
- **Signal (exact, frozen):** `mean_reversion_v3_targets` defaults —
  lookback=20, entry_z=2.5, exit_z=0.5, regime_lookback=100,
  trend_tolerance=0.02, on 1h bars. No parameter search, no grid.
- **Execution:** `simulate_maker` on the SAME 1h bars (decision and
  execution timeframe both 1h — no 1m forward-fill; Coinbase 1h is the
  finest granularity used). Resting limits post at decision-bar close;
  never fill on posting bar (next-bar contract); expiry `max_rest_bars=60`
  execution bars (=60h) as in attempt #1's spec.
- **Cost scenarios:** `MAKER_OPTIMISTIC`, `MAKER_BASE`,
  `MAKER_PESSIMISTIC` exactly as defined in `backtest/maker.py`
  (fee −1bp/0/0; touch-fill 1.0/0.5/0; adverse 0/2/5 bps;
  offset 0/0/2.5 bps; funding 0/0/0.03% per 480 bars — noted: Coinbase
  spot has no funding; the pessimistic scenario keeps it as a stress).
- **Dataset window (frozen by calendar, chosen blind):**
  Coinbase BTC-USD 1h candles, `[2025-06-01T00:00Z, 2026-06-01T00:00Z]`
  inclusive = 8,761 bars (Coinbase returns both endpoints; boundary
  behavior verified at download, validation ok). **Holdout = final
  336 bars** `[2026-05-18T01:00Z, 2026-06-01T00:00Z]` (14d).
  Development region = preceding 8,425 bars.
  Rationale for pre-Jun-2026 window: entirely precedes attempt #1's
  dataset start (2026-06-10) — zero bar overlap with anything seen.
- **Pass bar (predeclared, unchanged):** holdout-segment
  `realized_pnl > 0` under maker-base **AND** maker-pessimistic.
  Plus meaning gates (any failure ⇒ FAIL regardless of sign):
  ≥10 base-scenario fills in the holdout segment, and
  `final_equity > 100,000` under base (guards realized-vs-mark quirk).
- **Kill criteria:** data validation failure; <336 holdout bars
  returned; any gate above fails; machinery reproduction check fails.
- **Failure definition:** non-positive base or pessimistic realized
  PnL, OR fewer than 10 base fills, OR base final_equity ≤ 100,000.
  A pass = "transfer hypothesis survives one independent venue test"
  — still **not** promotion (Phase 7 + independent review required,
  and attempt #1's Binance failure stands as separate evidence).

### Procedure (mirrors attempt #1 discipline)

1. Download+validate the frozen window ONLY (collector:
   `scripts/attempt2_xfer_collect.py`; descending Coinbase arrays
   reversed; raw pages write-once; manifest+SHA-256). Integrity
   validation only — **no strategy/PnL computation**.
2. Build `scripts/attempt2_xfer_eval.py` (segment eval + marker-guarded
   `--spend-holdout`, marker `reports/generated/attempt2-xfer-spent.json`,
   claimed BEFORE any PnL). Validate machinery on the development
   region byte-exact vs direct `simulate_maker` slices; tests green.
3. Commit implementation + tests + this freeze; push.
4. Owner explicitly authorizes ("spend holdout").
5. Single invocation; verdict recorded (TEST_REPORT row, D-012,
   CHANGELOG, STATUS). Second invocation must refuse (verified).
- Forward Binance collection (main body above) continues in parallel
  and is unaffected; its protocol remains fully in force.

## Appendix B — Recursive ML learning run (owner-authorized 2026-12-08)

Owner directive: build a system that sees historical data, learns
causal patterns, and recursively retrains on newer data as it arrives.
This appendix **supersedes Appendix A for future work** (Appendix A
remains the historical record of the spent transfer run). The frozen
ML hypothesis below is recorded **before any new historical outcomes
are downloaded or inspected for this run**.

### Frozen hypothesis ML-H01

- **ID:** `ML-H01` — `recursive_hist_gradient_boosting_direction@1h`
  (scikit-learn `HistGradientBoostingClassifier`).
- **Rationale (causal, pre-stated):** conditional crypto short-horizon
  direction may contain learnable nonlinear interactions (momentum,
  mean-reversion, volatility, volume and time-of-day context) that
  fixed rules miss. The model is trained only on information available
  at each decision bar and retrained recursively (expanding window)
  so every prediction is out-of-sample relative to its training fold.
- **Universe:** Coinbase BTC-USD 1m candles only (single instrument,
  user-selected). One-minute bars are aggregated causally to complete
  UTC-aligned 1h bars.
- **Frozen window:** `[2024-01-01T00:00Z, 2026-01-01T00:00Z)` =
  17,544 hourly bars (731 days; 2024 is a leap year). This window is
  chosen by calendar before download; no endpoint has been inspected
  for this ML run. (Constant corrected post-download from an initial
  arithmetic slip — 17,520 — after validation proved 17,544 complete
  bars with zero gaps; window dates unchanged.)
- **Holdout:** final **336 hourly bars** (14 days), reserved by
  position before any model fitting. Development region = preceding
  bars. No ML feature, threshold, parameter, or model selection may
  use holdout bars.
- **Features (causal; computed from bars ≤ decision bar only):**
  lagged log returns over 1/3/6/12/24/72/168 bars; rolling volatility
  over 24/72/168 bars; rolling mean-reversion z-scores over 20/100
  bars; EMA trend gaps over 12/26/50 bars; volume z-scores over
  24/168 bars; range and body ratios; hour-of-day and day-of-week
  cyclic encodings. No future values, no centered windows.
- **Label:** `1` iff next-bar return `log(close[t+1]/close[t]) > 0`,
  else `0`. The final bar of any evaluation segment has no usable
  label and is excluded from training metrics.
- **Model (exact, frozen):**
  `HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05,
  max_leaf_nodes=31, min_samples_leaf=50, l2_regularization=0.1,
  random_state=42)`. No tuning grid for ML-H01.
- **Recursive protocol:** expanding-window walk-forward. Initial
  training uses the first 8,760 hourly bars; then retrain every
  168 bars on all prior labeled data (embargo = label horizon, 1 bar)
  and predict the next 168 bars. Each fold's predictions are strictly
  out-of-sample. Probability calibration/threshold frozen at
  `p(up) ≥ 0.60 → long`, `p(up) ≤ 0.40 → short`, otherwise flat.
- **Execution/backtest:** targets from fold predictions are fed to the
  existing taker simulator (`simulate`, next-bar-open contract) under
  optimistic/base/pessimistic presets. Base-quantity contract matches
  prior experiments (1 unit target). This is simulation evidence only.
- **Primary pass bar (development + holdout discipline):** recursive
  walk-forward must be reported in full; promotion requires the
  **separate one-shot holdout spend** below, with:
  base AND pessimistic realized PnL > 0, ≥30 fills under base,
  final equity > 100,000, and no fold-training leakage (tests must
  prove target causality + train-before-test index discipline).
- **Kill criteria:** data validation failure; model import unavailable
  in the pinned environment; look-ahead/causality test failure;
  any gate fails. A development-region pass alone is **not** promotion.
- **Failure definition:** any primary-pass condition fails on the
  one-shot holdout, or leakage is found. Marginal/noise-scale passes
  still require independent review and cannot authorize live trading.

### Procedure

1. Download+validate the frozen 1m window ONLY (collector:
   `scripts/ml_collect.py`; write-once raw pages; normalized 1m
   CSV/Parquet + manifest+SHA-256; no aggregation at download).
   Integrity checks only at download; causal complete-1h aggregation
   occurs later in the evaluator.
2. Implement causal features/labels + recursive learner + simulator
   bridge (`src/quant_lab/ml/`, `scripts/ml_recursive_eval.py`) with
   offline tests proving: feature causality (prefix invariance),
   label horizon/embargo, fold index discipline (train indices always
   < test indices), and no-holdout access in development mode.
3. Run development walk-forward on the pre-holdout region only;
   record experiment in the JSON registry (failures retained).
4. Commit implementation + tests + this freeze; run full suite green.
5. Owner explicitly authorizes the one-shot holdout spend.
6. Single invocation (`--spend-holdout`, marker claimed BEFORE PnL);
   verify refusal on second invocation; record verdict.
- Forward Binance collection (main body above) continues in parallel
  and remains governed by its own rules; ML-H01 holdout bars are
  disjoint from it.

## Current state at freeze

- Archive seeded 2026-12-08T17:43Z; heads advancing via forward
  collection thereafter.
- Collector: 6 offline tests; append/conflict/idempotence verified
  live (no-op second runs append 0; head correction applied once).
- **Zero evaluation of attempt-#2 data has occurred.** The only
  computations run are integrity validation and descriptive
  head/row-count state — no strategy, no returns-based selection.
- Next milestone is purely temporal: accumulate ≥56d forward bars,
  select+freeze a hypothesis (empty template above), then §Spend.
