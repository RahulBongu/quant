# Changelog

## 0.23.0 — 2026-12-10 (supply-chain and CI hardening from upstream research)

- **GitHub Actions:** `checks` and `codeql` workflows now pin every action
  to a full commit SHA (verified via the GitHub API); read-only token
  permissions retained; no `pip install --upgrade` (lockfile is canonical).
- **Dependabot:** weekly pip + GitHub Actions updates (`dependabot.yml`).
- **CodeQL:** Python analysis on push/PR/weekly schedule with read-only
  defaults and `security-events: write` only where required.
- **Security policy:** added `SECURITY.md` (private reporting path, secret
  handling, research-integrity boundary). Serialized model artifacts
  (`*.pkl`, `*.joblib`, `*.onnx`) are now gitignored.
- **ML determinism:** ML-H01 now sets `early_stopping=False` explicitly.
  scikit-learn otherwise enables early stopping automatically at ≥10,000
  rows, which would silently violate the frozen 200-iteration contract.
  (Future calibration work, e.g. `CalibratedClassifierCV`, would be a new
  frozen hypothesis — not retrofitted onto ML-H01.)
- **No evaluation changes:** no holdout spent, no consumed segment reused,
  no thresholds/params retuned. Live/mainnet DISABLED.

## 0.22.0 — 2026-12-10 (reliability hardening; no strategy/holdout changes)

- **Data invariants:** `Bar` now rejects non-finite/non-positive prices,
  negative volume, and OHLC envelope violations at construction;
  canonical CSV parsing rejects schema drift, duplicates, and
  non-chronological rows; manifest building rejects duplicates and
  mixed instrument/venue pairs. Aggregation rejects mixed venues too.
- **Accounting safety:** `Ledger.equity()` fails closed on missing or
  invalid marks for open positions; `Fill` requires finite values while
  still allowing negative maker-rebate fees.
- **Simulator boundaries:** taker/maker/paper targets must be integers
  in `{-1,0,1}`; base quantities and cost fields must be finite (costs
  non-negative except signed maker fees/rebates).
- **Registry durability:** JSON saves are atomic (tmp + replace),
  `allow_nan=False`, and loads validate payload shape.
- **ML boundaries:** finite OHLCV required for features/labels; labels
  must be binary; recursive probabilities must lie in `[0,1]`.
- **Packaging/CI/docs:** package version aligned to 0.22.0; heavy
  dependencies moved to optional extras (`ml`, `nautilus`, `parquet`)
  with the full pinned lockfile unchanged for WSL; GitHub Actions
  checks workflow added; architecture/traceability/README synchronized
  (ML module, current test counts).
- **No evaluation changes:** no holdout spent, no consumed segment
  reused, no strategy/risk semantics changed beyond input validation.
  Live/mainnet DISABLED.

## 0.21.0 — 2026-12-08 (recursive ML learner built; ML-H01 holdout unspent)

- Owner-directed new system: **recursive learning** from historical
  data. Hypothesis **ML-H01** frozen in ATTEMPT2_PROTOCOL Appendix B
  *before* any new outcomes were fetched (HistGradientBoosting
  direction classifier @1h, BTC-USD only, expanding-window weekly
  refits with embargoed labels; D-013).
- New package `src/quant_lab/ml/` (causal features proven by
  prefix-invariance; next-bar labels; frozen model params; recursive
  engine with train-before-test discipline) + `scripts/ml_collect.py`
  (frozen Coinbase 1m window [2024-01-01, 2026-01-01), write-once
  pages) + `scripts/ml_recursive_eval.py` (metadata default, `--dev`
  walk-forward on pre-holdout region only, marker-guarded one-shot
  `--spend-holdout`).
- scikit-learn 1.9.0 (+scipy/joblib/narwhals/cloudpickle/threadpoolctl)
  pinned in pyproject + lockfile (D-006 scoped deviation, D-013).
- 11 new offline tests (features causality, labels, embargo/fold
  discipline, gates, marker single-use, spec freeze, model E2E, full
  synthetic `run_dev` pipeline).
- Frozen window downloaded+validated (1,052,640 1m bars, ok=true;
  17,544h). **Development walk-forward FAILED**: optimistic +6,353 /
  base −61,911 / pessimistic −237,334 (948 fills, 51 refits) — recorded
  in registry; no promotion.
- **Holdout (final 336 hourly bars) UNSPENT** — spend requires explicit
  owner authorization; expected to confirm the dev verdict.
- Live/mainnet DISABLED (unchanged); ML module asserts the gate.

## 0.20.0 — 2026-12-08 (transfer-run holdout spent: A2-XFER-01 FAILS)

- Single-use spend of the frozen Coinbase BTC-USD 1h holdout (final
  336 bars; marker claimed before PnL; refusal verified):
  maker-base **+689.22** (18 fills, meaning gates met) /
  maker-pessimistic **−5.53** → frozen pass bar **NOT met**.
- Transfer hypothesis rejected; no promotion (D-012). Second
  independent dataset rejecting the MRv3-maker candidate.
- Holdout consumed; never retune on the spent segment. Forward
  Binance collection unaffected. Live/mainnet DISABLED.

## 0.19.0 — 2026-12-08 (attempt-#2 transfer run implemented; holdout UNSPENT)

- Owner-authorized (no-wait directive): external-venue transfer test on
  public **Coinbase BTC-USD 1h** history — venue never used in
  attempt #1. Hypothesis **A2-XFER-01** frozen in
  `docs/ATTEMPT2_PROTOCOL.md` Appendix A *before* any historical
  download: exact MRv3 defaults + maker scenarios; window
  [2025-06-01, 2026-06-01] (8,761 bars, wholly pre-attempt-#1);
  holdout = final 336 bars; pass bar + meaning gates predeclared.
- New `data/coinbase_public.py` (descending arrays reversed),
  `scripts/attempt2_xfer_collect.py` (write-once pages; integrity
  validation only, **no PnL computed**), `scripts/attempt2_xfer_eval.py`
  (marker-guarded one-shot spend; metadata-only default mode).
- Download verified: 8,761 bars, validation ok=true, manifest +
  SHA-256 recorded; data gitignored. Machinery validated byte-exact
  on the development region (24/24 fields); 6 new tests; WSL 135 passed.
- **Holdout NOT spent.** Spend requires explicit owner authorization.
- Live/mainnet DISABLED (unchanged).

## 0.18.0 — 2026-12-08 (attempt #2 foundation: forward collection + frozen protocol)

- New `scripts/attempt2_collect.py`: isolated append-only forward
  archive (`data/attempt2/`) for BTC/ETH/SOL @1m; write-once raw
  pages; atomic CSV/manifest/state per run; seed = last 7d as
  already-observed warmup only (NOT untouched); no evaluation path.
- Head-bar correction rule: the provisional seed head bar may be
  corrected once by its sealed re-fetch within head−1m..head;
  sealed-history conflicts fail loudly and write nothing. (Found
  live: Binance re-prints the forming candle; WSL clock skew made
  wall-clock tolerances unreliable — tolerance is head-anchored.)
- New `docs/ATTEMPT2_PROTOCOL.md` (FROZEN): holdout = final 14d by
  archive position, reserved by rule; ≥56d forward bars required
  before any spend; hypothesis template deliberately EMPTY (no
  selection yet); spend procedure mirrors attempt #1 discipline.
- 6 new offline tests. **Zero evaluation of attempt-#2 data.**
- Live/mainnet DISABLED (unchanged).

## 0.17.0 — 2026-12-08 (maker holdout spent: candidate FAILS, no promotion)

- `maker_eval.py --spend-holdout`: marker-guarded one-shot evaluation of
  the final-7d holdouts @60m (marker claimed before any PnL; segment
  mechanics validated byte-exact vs known folds pre-spend; 6 new tests,
  suite 123 passed).
- Results: BTC base −1,664.07 / pessimistic −2,060.85 FAIL; ETH
  +33.76/+33.26 nominal pass (noise scale); SOL −2.12/−2.14 FAIL.
  Overall predeclared pass bar NOT met.
- No promotion (Phase 7 NOT READY). Holdout consumed; second invocation
  verified refused (computed nothing). Never retune on the spent segment.
- Close-out: `docs/LESSONS_LEARNED.md` added; final verification
  (WSL 123 passed, Windows 120 passed/3 skipped, Ruff + secret scan
  clean); release tagged v0.17.0. Candidate parked as documented
  negative evidence (D-011).
- Live/mainnet DISABLED (unchanged).

## 0.16.0 — 2026-12-08 (Spot Testnet probe #2 completed clean)

- Testnet probe #2 (`maker-testnet-probe2`): exit 0, cleanup_ok, 120/120
  polls, 0 incidents; 2 orders posted and venue-FILLED (maker, 3.5–5.1s,
  zero testnet commission), 0 canceled/expired; round trip −0.2325 USDT;
  session position flat; 0 open orders verified post-run.
- Mechanics validated end-to-end; mainnet queue/adverse-selection still
  unvalidated (TEST_REPORT row 45). No promotion; holdouts UNSPENT.
- `secret_scan.sh` tuned to credential-shaped literals (>=20-char values):
  variable names/annotations/dummy test values were false positives.
  Detection verified with a planted probe (flagged, then removed).
- No strategy/risk code changes; live/mainnet DISABLED.

## 0.15.0 — 2026-12-08 (paper fill-probe completed; testnet probe #1 abort recorded)

- 2h paper fill-probe @15m/entry_z=1.0 completed clean (120/120 polls):
  1 live simulated fill, position open at end, 0 live exits.
- Testnet probe #1 aborted by operator timeout (recorded honestly);
  its single order venue-filled before the kill. Probe #2 running.
- No code changes to strategy/risk; live/mainnet DISABLED.

## 0.14.0 — 2026-12-08 (optional Spot Testnet fill-mechanics path)

- New `execution/binance_testnet.py`: HMAC-signed REST, hard testnet host
  allowlist (mainnet unreachable), scoped env/.env credentials, secret
  redaction, symbol-filter quantization.
- New `execution/testnet_maker.py`: venue-truth resting-order lifecycle —
  fills read from `executedQty`, expiry, duplicate-ID adoption, lost-order
  guard; no simulated fills.
- New `scripts/maker_testnet_session.py`: `--check` setup validation,
  dry-run default, explicit `--execute` (testnet only), risk gateway on
  every order, stale-order block, cancel on exit/SIGTERM.
- 17 offline tests added; full WSL suite 117 passed, Ruff clean.
- Docs: D-010, risk/security, architecture, traceability updated.
- No testnet orders placed yet (owner keys pending); live/mainnet DISABLED.

## 0.13.0 — 2026-12-08 (maker @15m: pessimistic fails; 60m stands)

- maker_eval generalized to decision timeframe (--decision-minutes).
- @15m: base positive everywhere, pessimistic negative BTC/ETH — denser
  decisions scale adverse costs. 60m config remains the candidate.
- 2h live maker session completed clean (0 live triggers/fills).

## 0.12.0 — 2026-12-08 (maker paper session completed; zero live triggers)

- 2h live maker paper session completed cleanly (120/120 polls, exit 0):
  machinery proven live unattended; both live hourly targets flat →
  0 live fills (warmup replay 4/4 filled). Live fill validation still
  pending actual entries. Earlier aborted attempts recorded honestly.

## 0.11.0 — 2026-12-07 (maker stress tests: survives individually, breaks stacked)

- Streaming MakerEngine extracted (batch totals bit-identical); live
  maker paper session built, smoke-tested, then aborted by owner decision
  after ~2 min (warmup replay only) in favour of historical stress tests.
- Volume participation caps in maker model; sweeps over offset/touch/
  adverse/cap/fee: breakeven ≈15bps adverse; combined-worst −5,416.
  100 tests pass.

## 0.10.0 — 2026-12-07 (maker execution flips the sign — paper validation next)

- Limit-order maker simulator on 1m bars (trades-through/touch fills,
  expiry, adverse-selection haircut, rebate scenarios) + forward-fill
  alignment of hourly decisions.
- MRv3@60m under maker fills: pass bar (base>0 AND pessimistic>0) met on
  BTC/ETH/SOL all scenarios (BTC +25,774/+20,629 vs taker +13,247/−14,703).
- Caveats recorded: queue/latency unmodelled; fill assumptions need live
  paper validation. No promotion; holdouts unspent. 98 tests pass.

## 0.9.0 — 2026-12-07 (cross-instrument replication: plateau generalizes)

- ETHUSDT + SOLUSDT 180d datasets (259,200 bars each, ok=true).
- MR@60m sensitivity replicates: 12/12 base-positive cells on EACH of
  ETH and SOL (36/36 across instruments). Tiny gross edge over base
  costs is family-real; pessimistic ≈ 0-to-negative everywhere.
- No promotion (pessimistic gate unmet); holdouts unspent per instrument.

## 0.8.0 — 2026-12-07 (MR sensitivity study: plateau under base, negative pessimistic)

- Predeclared 3×4 sensitivity grid (entry_z × trend_tolerance) for MRv3@60m
  on 180d/165 folds; tol=1.0 anchor reproduces MRv2 exactly.
- 12/12 cells base-positive (+1.1k…+19.9k; plateau rule met), 12/12
  pessimistic-negative. Robust-but-tiny gross edge; costs decide viability.
- No candidate selected or promoted from the grid (anti-selection rule).

## 0.7.0 — 2026-12-07 (funding-rate gate hypothesis — rejected)

- Regime breakdown: MR@60m base-positive every month Jun–Nov (diffuse,
  not single-regime).
- Perp funding history (540 records/180d) + loader; MRv4 = MRv3 +
  funding-sign entry gate with predeclared pass bar (pessimistic > 0 and
  base > MRv3, same folds).
- Result: fails both criteria @60m (base +1,845 vs +13,247; pessimistic
  −12,624). Hypothesis rejected on evidence; no promotion. 91 tests pass.

## 0.6.0 — 2026-12-07 (180d dataset + regime-filtered v3)

- 180-day paginated history (259,200 bars, validation ok=true).
- v3 variants with predeclared params: trend-gated mean reversion
  (blocks entries >2% against the 100-bar SMA side), vol-gated breakout
  (short/long vol ratio gate). Causality + gate tests.
- 165-fold grid @15m/60m: filters cut costs ~25% and pessimistic losses
  but no edge emerges (best MR@60m cells base ≈ +80/fold, pessimistic
  negative). No promotion; holdout unspent. 85 tests pass.

## 0.5.0 — 2026-12-07 (90d replication + aggregated-timeframe paper machinery)

- 90-day dataset (129,600 bars, ok=true) + 75-fold grid at 15m/60m:
  30d-positive cells do not replicate (MRv2@60m base +1,213 win 0.35,
  pessimistic −12,071). No gate-passing candidate; holdout unspent.
- Paper sessions now support aggregated timeframes: streaming complete
  buckets (`iter_completed_buckets`), paginated warmup fetch for
  >1000 source bars, v2 strategies selectable. Funding is not applied
  inside the paper runtime (recorded in session config).
- 60m paper sessions: #1 stopped fail-closed on a transient DNS fault
  (safety path verified live); bounded poll retries added; #2 completed
  cleanly (120/120 polls, exit 0, 0 incidents, flat targets, 0 fills).

## 0.4.0 — 2026-12-07 (timeframe × turnover grid)

- Complete-bucket bar aggregation 1m→5m/15m/60m (`data/aggregation.py`),
  funding cadence scaled per timeframe (8h).
- Turnover-reduced v2 rules: EMA dead-band sticky, margin breakout with
  flat-through exits, rarer-entry mean reversion (`*_v2_targets`,
  `v2_specs()`); truncation-invariance + unit-turnover tests.
- Grid evidence (30d, holdout unspent): losses fall ~10× per timeframe
  step; v2 cuts 1m fees ~7× (ema). Best cell MRv2@60m base +2,327 /
  pessimistic −208 over 15 folds — noise-level; no promotion (D-009).

## 0.3.0 — 2026-12-07 (30d dataset + walk-forward)

- Paginated history fetch (`fetch_bars_range`, per-page immutable raw
  archive): 43,200 BTCUSDT 1m bars, validation ok=true.
- Rolling-origin walk-forward (`backtest/walkforward.py`): 16 folds,
  7d holdout reserved unspent. All baselines lose in ~every fold under
  base costs (win_rate 0.00–0.06); pessimistic ≈2.9× worse. Costs and
  1m churn dominate — recorded as evidence, no promotion (D-009 stands).
- 60 tests pass (WSL), Ruff clean; 57 passed / 3 skipped (Windows).

## 0.2.0 — 2026-12-07 (Phase 6 live paper session)

- Bounded public-feed polling source (`data/live_feed.py`): closed bars
  only, dedupe, gap/stale/malformed ⇒ FeedIntegrityError stop.
- `OnlineTargetFeed` + `scripts/paper_session.py`: predeclared frozen
  session config, per-bar events, incident log, daily report, result JSON.
- Verified live: 45-min BTCUSDT session, 45 polls, 346 bars, 3 simulated
  fills, 0 incidents/rejections, exit 0 (realized −15.12 — operational
  evidence, no edge claim). 52 tests pass, Ruff clean.
- Hardening: `pip-audit` clean; `scripts/secret_scan.sh` clean over
  worktree + history.
- Bugs found by new tests: zero-warmup full-history slice; fixed-size poll
  window false gap alarms on slow polls.

Explicitly not included: live trading (disabled), MLflow/LangGraph/Optuna
(D-006), Phase 7 promotion (no candidate passes gates).

## 0.1.0 — 2026-12-06 (Phases 0–6 core, session 1)

- Phase 0: WSL/uv/Python 3.13.18 environment, pinned
  `nautilus_trader==2.0.0rc10`, adapted official synthetic backtest spike
  (`scripts/nautilus_spike.py`, SPIKE_PASS), pytest/ruff harness.
- Phase 1: Binance public BTCUSDT 1m loader, immutable raw archive,
  deterministic CSV + Parquet normalization, SHA-256 manifests, validation
  (duplicates/gaps/monotonic/OHLC/outliers). Verified on 500 live bars.
- Phase 2: StrategySpec + causal EMA-trend/breakout/mean-reversion baselines.
- Phase 3: Decimal ledger (fees/funding/P&L/drawdown), optimistic/base/
  pessimistic cost simulator with next-bar execution and partial fills,
  chronological splits + holdout guard.
- Phase 4: strategy registry, append-only experiment tracker, predeclared
  paper-only promotion gates, deterministic failure diagnosis.
- Phase 5: fail-closed portfolio risk gateway, kill switch, order state
  machine, idempotent order manager, reconciliation, restart snapshots.
- Phase 6: replay paper runtime with stale/disconnect fault injection and
  structured operational reports.
- Docs: roadmap, traceability, decisions (D-001..D-009), architecture,
  risk/security, test report, phase-0 report.

Explicitly not included: live trading (disabled), MLflow/LangGraph/Optuna
(D-006), sustained live-feed paper run (next step).
