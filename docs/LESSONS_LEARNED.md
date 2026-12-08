# Lessons learned — close-out (2026-12-08, release v0.17.0)

One-page record of what was built, what the evidence actually showed, and
what would be required before any future attempt. Final state:
`master` @ v0.17.0, WSL **123 tests passed**, Windows **120 passed /
3 skipped**, Ruff clean, secret scan clean. Phases 0–3, 5–6 PASS;
Phase 4 PARTIAL (JSON tracker, D-006); Phase 7 NOT READY;
Phase 8 DISABLED. `LIVE_TRADING_ENABLED = False` throughout.

## What was built

A local-first, research/paper-only quant platform in `C:\quant-lab`
(WSL2 Ubuntu, Python 3.13, stdlib core, pinned lockfile): immutable
public-data archive with SHA-256 manifests, causal strategy specs,
next-bar taker simulator, resting-limit maker simulator, chronological
walk-forward evaluation, fail-closed risk gateway, paper runtime,
and an optional Binance **Spot Testnet** (fake-funds) execution path
that is hard-allowlisted to `testnet.binance.vision`. Mainnet has
never been reachable from this codebase.

## What the evidence showed

1. **Taker execution loses.** EMA-trend, breakout and mean-reversion
   baselines lose money after realistic costs at every timeframe
   tested (30d and 180d walk-forwards). Costs, not signals, bind.
2. **Maker execution looked positive in-sample.** MRv3 @60m with
   resting-limit fills met the predeclared bar (base > 0 AND
   pessimistic > 0) across 166 folds on BTC/ETH/SOL
   (BTC +25,774 base / +20,629 pessimistic summed over folds;
   per-fold ≈ +0.16% on 100k).
3. **It failed untouched data.** The single-use final-7d holdout
   (spent 2026-12-08 under owner authorization, marker-guarded):
   BTC **FAIL** (−1,664 base / −2,061 pessimistic), ETH nominal pass
   (+34/+33, noise scale, 6 fills), SOL FAIL (−2.1/−2.1).
   Overall pass bar **not met → no promotion**. Honest reading:
   a single 7-day segment is noisy (6–15 fills per instrument),
   but the BTC failure is large, not borderline, and the bar was
   predeclared — the in-sample edge was period/regime-specific
   or noise, not a durable edge.
4. **Fill mechanics ≠ fill economics.** Paper and testnet probes
   validated the software path end-to-end (signing, risk gating,
   venue read-back, cleanup). Testnet fills were instant and
   commission-free (`3/3` within seconds): they say almost
   nothing about mainnet queue priority or adverse selection.
   The simulator's pessimistic assumptions (touch-fill 0,
   adverse 5 bps) remain unvalidated by venue evidence.

## Process lessons (what worked, what bit us)

- **Predeclare, then guard.** Written pass bars + a marker-claimed
  single-use holdout prevented post-hoc selection. A second spend
  invocation refused and computed nothing — verified, not assumed.
- **Validate the instrument before spending it.** The holdout
  segment evaluator reproduced known fold results byte-exact
  (48/48 fields) on pre-holdout data before the spend was allowed.
- **Fail closed.** Stale/gapped feeds, lost orders, contradictory
  venue state all stop new risk instead of guessing.
- Incidents, honestly: an operator shell timeout killed testnet
  probe #1 mid-live-phase (its order had already filled; relaunched
  clean); WSL clock was ~23 s ahead of venue time (fixed with
  server-time sync + periodic resync); the secret scanner cried
  wolf on variable names/dummy values (retuned to literal-shaped
  patterns, detection re-verified with a planted probe).

## What we do NOT claim

No profitability, no live readiness, no HFT capability. Paper/testnet
success would not have proven live safety (playbook warning), and
in any case the candidate failed before that question became relevant.

## Required conditions if research ever resumes

1. **Fresh untouched data** collected from a new freeze date, with a
   **fresh holdout reserved in advance**. The spent segment is
   consumed evidence — never tune or select on it.
2. A **new hypothesis predeclared in writing** (logic, params, gates)
   before any outcome on the new data is inspected.
3. The same discipline: fold-validated machinery, marker-guarded
   single-use holdout, independent review before any status change.
4. Longer paper evidence before promotion talk; mainnet remains out
   of scope without explicit authorization plus venue/legal/
   operational gates (Phase 8), none of which exist today.

## Bottom line

The platform succeeded as a research instrument: it can build,
backtest, stress, paper-trade and (on testnet) rehearse execution —
and it correctly refused to promote a strategy whose edge did not
survive untouched data. That refusal is the system working as
designed, not a failure of the build.
