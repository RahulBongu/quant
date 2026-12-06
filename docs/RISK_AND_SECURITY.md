# Risk and security

## Operating posture

Research/backtest/paper only. `LIVE_TRADING_ENABLED = False`; there is **no**
live exchange adapter, order-submission network path, withdrawal capability,
or credential usage anywhere in this codebase. Phase 8 (restricted live
pilot) is intentionally unimplemented and requires venue/legal/operational
gates plus explicit manual authorisation that does not exist.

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
- **Data safety**: UTC timestamps enforced; validation rejects (in reports)
  duplicates/gaps/non-monotonic/invalid OHLC/outliers; gateway stops entries
  on stale/absent feed timestamps.
- **Research containment**: registry caps status at PAPER_APPROVED;
  `promote_to_live` raises unconditionally. Diagnosis module can only
  propose single-change hypotheses. No code path lets AI/research mutate
  RiskConfig.
- **Secrets hygiene**: `.env.example` has names only; `.gitignore` excludes
  `.env*`, `.venv/`, `data/raw/`, `data/processed/`, generated reports;
  verified with `git status --ignored` (see TEST_REPORT). No keys were
  created or requested at any point.

## Not yet done / NOT VERIFIED

- Sustained paper run on a live feed (Phase 6 exit condition) — replay-only
  fault drills pass; live polling source + multi-hour run still to do.
- Dependency vulnerability scan (e.g. pip-audit) — **not run** in this session.
- Secrets scanning of history (gitleaks etc.) — **not run** yet; history is
  currently a single root commit, so adding a scan now is cheap.
- Backups, disk-full behaviour, DB-unavailability drills (no DB yet by design).
- The pinned NautilusTrader 2.0.0rc10 is a **pre-release**: it must never be
  treated as production-ready; reassess stable before any live consideration.
- Paper fills differ from live execution (playbook warning): paper success
  would not prove live safety.

## Cost/risk honesty

Verified on the 500-bar sample: all baselines lose under base costs and the
synthetic demo shows sign flips optimistic→pessimistic. Costs, not signals,
are currently the binding constraint — exactly what the gates exist to catch.
