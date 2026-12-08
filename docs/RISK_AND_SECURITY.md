# Risk and security

## Operating posture

Research/backtest/paper only. `LIVE_TRADING_ENABLED = False`; there is **no**
mainnet exchange adapter, mainnet order-submission path, withdrawal
capability, or mainnet credential usage anywhere in this codebase. An
optional Binance **Spot Testnet** (fake funds) order path exists solely for
fill-mechanics instrumentation (D-010): it is hard-allowlisted to
`testnet.binance.vision` and cannot reach `api.binance.com`. Phase 8
(restricted live pilot) is intentionally unimplemented and requires
venue/legal/operational gates plus explicit manual authorisation that does
not exist.

## Controls implemented and tested

- **Fail-closed risk gateway** (`risk/gateway.py`): every intent checked for
  allowed instrument/order-type, order notional, per-instrument and gross
  notional vs configured limits, leverage vs equity, daily-loss and
  drawdown stops (risk-reducing orders exempt from loss stops only), feed
  staleness, and duplicate client_order_ids. Invalid/missing config ⇒ reject.
- **Independent kill switch**: engaged state blocks all new risk; reset
  requires explicit manual confirmation. Paper runtime engages it on feed
  disconnect.
- **Order safety**: unique client IDs with idempotent submit, explicit
  state machine (invalid transitions raise), bounded retries, refusal to
  blind-retry UNKNOWN, reconciliation report, JSON snapshot/restore for
  restart recovery.
- **Testnet containment**: `execution/binance_testnet.py` checks
  scheme/host/port and refuses any base URL other than
  `https://testnet.binance.vision` before building a request; requests are
  HMAC-SHA256 signed; keys come from environment or a scoped `.env` load of
  only the two testnet names (existing env wins), are never logged, and
  never appear in errors. `scripts/maker_testnet_session.py` is dry-run by
  default, requires explicit `--execute`, applies the risk gateway to every
  order, keeps at most one resting order, expires it after a bar budget,
  and cancels on exit (including SIGTERM). Tests:
  `tests/test_binance_testnet.py` (host allowlist, signing, redaction,
  filters, fill/expiry/lost-order state machine).
- **Data safety**: UTC timestamps enforced; validation rejects (in reports)
  duplicates/gaps/non-monotonic/invalid OHLC/outliers; gateway stops entries
  on stale/absent feed timestamps.
- **Research containment**: registry caps status at PAPER_APPROVED;
  `promote_to_live` raises unconditionally. Diagnosis module can only
  propose single-change hypotheses. No code path lets AI/research mutate
  RiskConfig.
- **ML containment (ML-H01)**: `src/quant_lab/ml/` imports assert
  `LIVE_TRADING_ENABLED is False`; models emit simulation targets only
  and have no order path. Training uses expanding-window folds only
  (train indices strictly before test indices minus a 1-bar label
  embargo; enforced by `fold_bounds` + tests, incl. feature
  prefix-invariance). The holdout spend is marker-guarded and claimed
  before any fit; `--dev` never touches holdout bars. sklearn is
  pinned (1.9.0) in pyproject + lockfile; no model artifact is
  committed (data/models are local-only, gitignored).
- **Secrets hygiene**: `.env.example` has names only; `.gitignore` excludes
  `.env*`, `.venv/`, `data/raw/`, `data/processed/`, generated reports;
  verified with `git status --ignored` (see TEST_REPORT). Optional testnet
  key names are documented; values are owner-supplied and scoped to the two
  testnet environment names, never logged or committed. No mainnet keys
  exist or are requested.

## Not yet done / NOT VERIFIED

- Longer (multi-hour/overnight) live-feed paper runs — a bounded predeclared
  45-min live session passed 2026-12-07 (0 incidents, exit 0); longer runs
  still to accumulate as operational evidence.
- Gitleaks-grade secret-history scan — pattern-based `scripts/secret_scan.sh`
  is clean over worktree + all revisions; full scanner not yet run.
- Backups, disk-full behaviour, DB-unavailability drills (no DB yet by design).
- The pinned NautilusTrader 2.0.0rc10 is a **pre-release**: it must never be
  treated as production-ready; reassess stable before any live consideration.
- Spot Testnet order path is implemented, unit-tested, and has been run
  with owner-supplied fake-funds keys (probes #1/#2, 2026-12-08: 3 orders,
  all filled within seconds, zero testnet commission). Testnet liquidity/
  price basis differs from mainnet, so its fills are fill-mechanics
  evidence only and do not validate mainnet queue/adverse-selection
  assumptions.
- Paper fills differ from live execution (playbook warning): paper success
  would not prove live safety.

## Cost/risk honesty

Verified on the 500-bar sample: all baselines lose under base costs and the
synthetic demo shows sign flips optimistic→pessimistic. Costs, not signals,
are currently the binding constraint — exactly what the gates exist to catch.
