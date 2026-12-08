# Test report (actual outcomes, 2026-12-06, updated 2026-12-07)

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
| 15 | `bash scripts/run_checks.sh` (live-feed work, 1st) | FAIL: 48 passed, 2 failed + 4 Ruff errors. Failures were fixture bugs: fake exchange returned only closed bars (no in-progress candle to exclude) and dropped the newest bar (refetch still contiguous). Fixed fake to mimic real endpoint + interior-bar drop; Ruff: unused imports/E501 fixed |
| 16 | `bash scripts/run_checks.sh` (final) | **52 passed; Ruff clean**. Bugs found+fixed en route: `warmup_bars=0` sliced to full history (now anchors on latest closed bar); poll window hardcoded 3 bars (now scales with poll interval — slow polls no longer false-positive as gaps); malformed payload ⇒ FeedIntegrityError |
| 17 | Windows `py -3.13 -m pytest -q` | **49 passed, 3 skipped** |
| 18 | `scripts/paper_session.py --minutes 0` (smoke) | OK: 60 warmup bars, all 5 artifacts written, exit 0 |
| 19 | `scripts/paper_session.py --minutes 3 --poll-seconds 20` (live) | OK: 303 bars, 9 polls, 1 simulated fill, 0 incidents, exit 0; latency p50 0.56s / p99 1.12s |
| 20 | `scripts/paper_session.py --minutes 45 --poll-seconds 60` (live evidence run) | **OK, exit 0**: 45 polls, 346 bars (300 warmup + 46 live), 3 simulated fills, 0 rejected, 0 incidents, stopped_on_fault=false; realized −15.12, fees 5.86, final equity 99997.96, max DD 19.11; events=346 lines = bars = equity points. Local dir `reports/generated/paper-session-20261207T124104Z/` |
| 21 | `uvx pip-audit -r requirements.lock.txt` | **No known vulnerabilities found** |
| 22 | `bash scripts/secret_scan.sh` | No credential-shaped assignments in worktree or any git revision; `.env.example` names-only |
| 23 | `bash scripts/run_checks.sh` (pagination/WF work) | 1st run: 59 passed, 1 failed (own fixture bug: stuck-endpoint page filtered empty before progress guard; fixed fixture). Final: **60 passed, Ruff clean** |
| 24 | `scripts/fetch_binance_history.py --days 30` | **OK**: 43,200 BTCUSDT 1m bars (2026-11-07T13:31Z → 2026-12-07T13:30Z), validation ok=true (0 dup/gap/non-monotonic/invalid/outlier); CSV sha256 `42f9e0f9…`, Parquet sha256 `268130ec…`; 44 raw pages archived write-once |
| 25 | `scripts/walk_forward.py` (7d buffer / 1d test / 1d step, 7d holdout reserved) | Completed: 16 folds × 3 strategies × {base, pessimistic}. **All lose in essentially every fold**: win_rate 0.00–0.06. Base-cost totals (placeholder equity resets per fold): ema_trend realized −183,464 (fees 95,478, 1,557 fills), breakout −87,437 (46,342, 760), mean_reversion −128,313 (66,245, 2,111); pessimistic ≈ 2.9× worse. Sanity-checked vs prices (75,914→46,720 over month) and per-fill turnover — no simulator/target misalignment found. Holdout (from 2026-11-30) NOT evaluated |
| 26 | `scripts/walk_forward.py --timeframes 1m,5m,15m,60m --variants both` | Completed (15–16 folds/config, holdout unspent per timeframe). Higher timeframe ⇒ far fewer fills ⇒ losses shrink ~10× per step (ema_trend base: −183k@1m → −38k@5m → −24k@15m → −15k@60m). v2 turnover rules help most at 1m (ema −183k→−25k; breakout −87k→−23k; MRv2 still churns: 1,549 fills). Best config: mean_reversion_v2@60m base +2,327 total (win 0.53) but pessimistic −208 ≈ breakeven — noise-level, single-regime (falling market) evidence, NOT gate-passing. No config promoted; D-009 stands |
| 27 | `fetch_binance_history.py --days 90` + `walk_forward.py --timeframes 15m,60m --variants both` | 129,600 bars, validation ok=true. 75 folds/config: the 30d-positive cells do NOT replicate — mean_reversion_v2@60m base +1,213 (win_rate 0.35), pessimistic −12,071; mean_reversion@60m base +1,667, pessimistic −19,076; all other cells negative (totals −32k…−228k). Gross signal ≈ costs; no gate-passing candidate. Holdout (from 2026-11-30) still unspent |
| 28 | `paper_session.py --minutes 180 --timeframe 60m --warmup-bars 168 --strategy mean_reversion_v2` (live) | Ran 90/180 polls then **transient DNS failure** (`Temporary failure in name resolution`) → fail-closed stop: stopped_on_fault=true, kill switch engaged, exit_code=3 (session_result.json authoritative). 169 buckets (167 warmup + 2 live: 13:00, 14:00), targets flat, 0 fills. Safety path worked live; single blip ending a long session motivated bounded poll retries (below) |
| 29 | Bounded poll retries (`PollingFeedConfig.max_fetch_retries=3`) + tests | Transient poll errors logged and retried (5s×attempt backoff); exhaustion ⇒ FeedIntegrityError (fail-closed preserved); malformed payloads still fail fast. Flaky-fetcher tests: recover-after-2-failures + persistent-failure raises. Checks: **78 passed WSL / 75+3 Windows, Ruff clean** |
| 30 | `paper_session.py --minutes 120 --timeframe 60m --warmup-bars 168 --strategy mean_reversion_v2` (live, session #2) | **Clean completion, exit 0**: 120/120 polls, 169 buckets (167 warmup + 2 live at 15:00/16:00 closes), targets flat, 0 fills/rejections/incidents, stopped_on_fault=false; latency p50 1.38s / p99 1.74s. No DNS blip occurred (retry path covered by unit tests, row 29). Artifacts consistent (bars = events = equity points = 169) |
| 31 | `fetch_binance_history.py --days 180` + `walk_forward.py --timeframes 15m,60m --variants v2,v3` | 259,200 bars, validation ok=true (CSV sha256 `d80921c7…`). 165 folds/config, holdout (final 7d from 2026-11-30T17:xx) unspent. v3 filters cut costs (MR@60m fills 338→257, fees 12.0k→9.2k; pessimistic −20.8k→−14.7k) but create no edge: best cells MRv2@60m base +14,795 (win 0.44) / MRv3@60m base +13,247 (win 0.35), both pessimistic-negative; all other cells −15k…−247k. Gross ≈ costs persists at 180d. No promotion; D-009 stands |
| 32 | Regime breakdown (MR@60m folds by month) + `fetch_funding_history.py --days 180` | MRv2/v3 base-positive every month Jun–Nov across up/down regimes (diffuse small gains, win 0.29–0.53) — not single-regime luck. Funding: 540 records (3/day), rates in [−9.07e-05, +1.0e-04] — unusually compressed range; sign still varied enough to gate ~half of entries |
| 33 | `walk_forward.py --timeframes 15m,60m --variants v3,v4 --funding …` (MRv4 = MRv3 + funding-sign entry gate, params predeclared) | **Hypothesis rejected**: pass bar was pessimistic total > 0 AND base > MRv3 on identical folds. @60m MRv4 base +1,845 (vs MRv3 +13,247), pessimistic −12,624, win 0.20 — fails both. Gate halved fills/fees but blocked base-profitable entries; funding sign carries no usable edge here at 8h cadence. @15m likewise negative. No promotion; holdout still unspent |
| 34 | `scripts/mr_sensitivity.py` (entry_z {2,2.5,3} × tolerance {0.01,0.02,0.05,1.0}, MRv3@60m, 165 folds) | Anchor exact: tol=1.0/ez=2.5 reproduces MRv2 (+14,795 base / −20,823 pessimistic). **12/12 cells base-positive (+1.1k…+19.9k), contiguous — plateau rule met**; **12/12 pessimistic-negative (−10k…−29k)**. Robust-but-tiny gross edge (~+0.01–0.12%/fold) that survives only base costs. Sensitivity ≠ selection: no cell promoted |
| 35 | Cross-instrument replication: fetch 180d ETHUSDT + SOLUSDT (259,200 bars each, ok=true) + v2/v3 grids + MR sensitivity @60m | **Plateau replicates**: ETH 12/12 base-positive (+234…+827; pessimistic −82…−482), SOL 12/12 base-positive (+7…+64; pessimistic −10…+10 ≈ 0). Combined 36/36 cells base-positive across instruments — tiny gross edge is family-real, ~+0.005–0.12%/fold by notional. Pessimistic gate still failed everywhere (SOL +$8/165 folds = noise). No promotion; holdouts (final 7d per instrument) unspent |
| 36 | **Maker-execution evaluation** (`backtest/maker.py`, `scripts/maker_eval.py`): MRv3@60m decisions forward-filled to 1m; resting limit orders at decision close; scenarios optimistic/base/pessimistic (touch-fill 1.0/0.5/0, adverse 0/2/5bps, offset 0/0/2.5bps, rebate −1bp/0/0) | **Pass bar met on all instruments/scenarios** (166 folds each = 1m-space indexing; holdout unspent): BTC +32,050/+25,774/+20,629 (taker reference +13,247/−14,703); ETH +852/+681/+521; SOL +32/+26/+19. Caveats: trades-through fills are queue-sound (price trades through = queue clears), touch fills are the generous assumption (zeroed in pessimistic, still positive); no latency/queue-size modelling; limit=decision-close (offset scenario covers half-spread posting). Fill-rate assumptions require LIVE paper validation before any gate use — not yet promoted |
| 37 | Maker paper session (12h, live) — **aborted by owner decision** after ~2 min (warmup replay only: 167 buckets, 4 replay fills, no live bars traded); replaced by historical stress tests (`scripts/maker_stress.py`, BTC, same folds) | Sweeps vs base +25,774: offset {1,2.5,5,10bps} +25.7k…+27.0k (no breakeven ≤10bp); touch {0,0.25,1} +25.3k…+26.2k (immaterial); adverse {5,10}bps +19.9k/+10.2k, 20bps −9.3k → **breakeven ≈15bps adverse**; participation caps {1%,0.1%,0.05%} of bar volume (median 1m vol 6.21 BTC) +20.6k/+7.0k/+2.8k; fee +5bp +16.0k; **combined-worst (all stacked) −5,416**. Edge survives each stress individually; stacked extremes break it. Anchor re-verified exact after engine refactor (+25,774.4317413125) |
| 38 | Maker paper session 2h attempt #2 (live) — **aborted by owner decision** at 18:28:59Z after ~33 min live phase | Warmup replay complete (167 hourly buckets, 4 fills); live phase: 1 hourly decision (17:00 close $47,329.53, target flat), 0 live fills. Killed cleanly (SIGTERM); events/fills preserved (flushed per write), no session_result (terminated before final write) — recorded as aborted, not completed. Relaunched later same day/next session |

## Coverage map (MI §7)

Data integrity ✓ · look-ahead (truncation invariance) ✓ · fees/funding/P&L/
drawdown exact-value ✓ · sizing/exposure/risk limits ✓ · duplicates/
idempotency ✓ · partial fills/rejects/disconnect/restart/reconcile ✓ ·
versioning/reproducibility (spec hash, manifest hash) ✓ · promotion gates ✓ ·
alert dedup/latency percentiles ✓.

## Not verified

- Longer (multi-hour/overnight) live paper sessions — 45-min bounded window verified; fault drills cover disconnect/stale/gap paths synthetically.
- MLflow/LangGraph/Optuna integration — deferred (D-006), tracker substituted.
- Gitleaks-grade history scan — pattern scan clean (row 22), full scanner not run.
- NautilusTrader beyond the synthetic spike (no crypto-instrument backtest
  on rc10 yet; core simulator is the Phase 3 engine).
- Any profitability claim: none made; sample + live-session evidence is
  negative under base costs.

Generated JSON summaries from commands 11/13 live under
`reports/generated/` (gitignored, local evidence).
