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
