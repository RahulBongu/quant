# Decisions, assumptions, conflicts

## D-001 Engine version — see docs/decisions/0001-engine-version.md
Pin `nautilus_trader==2.0.0rc10`, Python 3.13.18, WSL2 Ubuntu 26.04.
Research/paper only; 2.x is pre-release. No 1.x/2.x mixing.

## D-002 Repository location (CONFLICT resolved in favour of owner instruction)
Playbook prefers the repo inside the WSL home directory, not under `/mnt/c`.
Owner instruction: everything in `C:\quant-lab`. Resolution: repo stays at
`C:\quant-lab`; all execution runs in WSL via `/mnt/c/quant-lab`.
Observed consequence: uv cannot hardlink cache→venv across filesystems and
falls back to full copies (slower installs, still correct). Reversible:
move the directory into the WSL home later without code changes.

## D-003 Lean stdlib core
Core `quant_lab` modules (data validation, strategies, ledger, simulator,
risk, orders, registry, paper) use only the Python standard library.
Heavy dependencies (NautilusTrader, pandas, pyarrow) are pinned in
`pyproject.toml`/`requirements.lock.txt` and imported only by isolated
adapters/scripts/tests. Rationale: 7.4 GiB laptop, must stay testable and
reproducible; verified by native-Windows run (39 passed, 3 skipped).

## D-004 First benchmark instrument
Binance public BTCUSDT 1-minute klines (`api.binance.com/api/v3/klines`),
no credentials, read-only. One venue/instrument per playbook Phase 1.
Verified fetch: 500 bars, validation `ok=true` (see TEST_REPORT).

## D-005 Simulator timing and cost presets
Signals use bars ≤ t; execution at t+1 open. Presets (taker fee / half-spread
+ slippage bps / funding per 8h-equivalent interval on 1m bars):
optimistic 0.02% / 0.5 / 0; base 0.05% / 4.5 / 0.01%; pessimistic 0.10% /
17.5 / 0.03%. Funding sign: longs pay when rate > 0, shorts receive.
Partial fills: `fill_fraction` of the remaining delta per bar (geometric).

## D-006 Deferred heavy research tooling (deviation from playbook tool list)
MLflow, LangGraph, Optuna, VectorBT, PostgreSQL, Streamlit are **not**
installed in this session. Substitutions: JSON append-only experiment
tracker (`research/registry.py`), deterministic diagnose module, stdlib
simulator. Reason: playbook itself orders these for later phases "when
justified"; the Phase 4 exit condition (reproducible from version+config+
data ID) is met without them. Revisit when a sustained paper run or a real
parameter search creates the need. Rakazo/Agenta: not required by any
source document — not introduced.

## D-007 Phase progression conflict
Playbook §9 says "Stop after Phase 0". The governing master instruction says
continue through the first eligible milestone and proceed to the next safe
milestone. Resolution: strict per-phase gates — Phase 0 spike had to pass
before any Phase 1 code, and each later phase has its own tests; work stops
at the Phase 6 live-feed / Phase 7 promotion / Phase 8 live gates, which are
**not** passed. Safer interpretation chosen wherever documents conflict.

## D-008 Environment versions
Playbook asks Ubuntu 22.04+; installed WSL Ubuntu is 26.04 LTS — satisfies
"22.04 or later". Python 3.13.18 via uv (playbook target 3.13).
Host Windows Python 3.13.14 also verified for the stdlib core.

## D-009 No candidate is promoted
On the verified 500-bar sample all three baselines lose money under base
costs (see TEST_REPORT). No promotion gate is met for any candidate.
Baseline parameters are the playbook-style defaults, never tuned on the
holdout sampled here.

## D-010 Spot Testnet fill-mechanics instrumentation (fake funds)
Owner-approved bounded exception for the remaining evidence gap: orders may
be submitted to **Binance Spot Testnet only** (`testnet.binance.vision`,
fake funds) to observe real resting-order/queue behaviour. Hard guards:
the client rejects every non-testnet host before building a request, keys
come from environment or a locally scoped `.env` load (never logged, never
committed), dry-run is the default, `--execute` is explicit, the risk
gateway gates every order, and cleanup cancels on exit. Testnet fills are
venue truth but testnet liquidity/price basis differs from mainnet: this is
fill-mechanics evidence only, not strategy/PnL evidence, never a promotion
input, and it does not create a mainnet path. `LIVE_TRADING_ENABLED` stays
`False`; Phase 8 remains disabled.

## D-011 Holdout spent 2026-12-08 — maker candidate fails, no promotion
Owner authorized the single-use spend of the final-7d holdouts (BTC/ETH/SOL)
at the 60m candidate config under the predeclared maker pass bar
(maker-base realized > 0 AND maker-pessimistic > 0, per instrument).
Implementation is marker-guarded (`maker_eval.py --spend-holdout` claims an
exclusive marker before computing; a second invocation was verified to
refuse). Results (TEST_REPORT #46): BTC FAIL (base −1,664.07, pessimistic
−2,060.85), ETH nominal pass (+33.76 / +33.26, noise scale), SOL FAIL
(−2.12 / −2.14). Overall pass bar NOT met. The MRv3-maker candidate is NOT
promoted; Phase 7 remains NOT READY. The spent segment is consumed
evidence: it must never be reused for tuning or selection. Any future
candidate requires new untouched data with a fresh holdout reserved in
advance. `LIVE_TRADING_ENABLED` stays `False`.

## D-012 Transfer-run holdout spent 2026-12-08 — A2-XFER-01 FAILS on the pessimistic bar
Owner authorized the single-use spend of the Coinbase BTC-USD 1h holdout
(final 336 bars, 2026-05-18T01:00Z–2026-06-01T00:00Z) for hypothesis
A2-XFER-01 (exact MRv3 defaults + maker scenarios, frozen pre-download
in ATTEMPT2_PROTOCOL Appendix A). Marker claimed before any PnL;
second invocation verified refused (computed nothing). Results
(TEST_REPORT #50): maker-base **+689.22** (18/18 filled, final equity
100,689.22, max DD 2,339.88) — meaning gates met; maker-pessimistic
**−5.53** (16 fills, final equity 99,994.47) — fails the predeclared
`> 0` bar by 5.53 USDT on 100k. **Overall pass bar NOT met → transfer
hypothesis rejected; no promotion.** Reading: on this venue/window the
candidate's gross edge (~+963 before pessimistic haircuts) is fully
consumed by pessimistic adverse/offset costs; combined with attempt
#1's Binance failure, two independent datasets now reject this
candidate. The Coinbase holdout segment is consumed — never retune on
it. Forward Binance collection (attempt #2 main body) unaffected.
`LIVE_TRADING_ENABLED` stays `False`.

## D-013 Recursive ML learning run (ML-H01) — owner-directed 2026-12-08
Owner requested a system that learns from historical internet data and
recursively retrains as newer data arrives. Approved as a research-only
experiment under the same evidence discipline: hypothesis ML-H01
(HistGradientBoosting direction classifier @1h, BTC-USD only, frozen
window/holdout in ATTEMPT2_PROTOCOL Appendix B) is recorded before any
new historical outcomes are inspected. Recursive = expanding-window
walk-forward retraining with embargoed labels; every prediction is
out-of-sample for its fold. scikit-learn becomes a pinned ML dependency
(deviation from D-006 deferred tooling is justified by this explicit
owner request and bounded to this experiment). No live path is created;
Phase 7 promotion still requires the one-shot holdout pass plus
independent review. `LIVE_TRADING_ENABLED` stays `False`.
