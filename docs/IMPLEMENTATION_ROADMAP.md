# Implementation roadmap (phases, gates, evidence)

Canonical sequence: Build Playbook §4/§6 + Flowchart 04_build_roadmap
("each stage must pass before the next; tests pass + evidence logged").
Status key: PASS / PARTIAL / BLOCKED / NOT VERIFIED / NOT READY / DISABLED.

| Phase | Build | Exit condition (source) | Status | Evidence |
|---|---|---|---|---|
| 0 Foundation spike | WSL/Linux env, clean repo, pinned versions, tests, one minimal engine example | Reproducible clean install; recorded version; minimal test passes | **PASS** | reports/phase-0.md; spike SPIKE_PASS; 42 tests |
| 1 Data layer | Historical loader, raw immutable archive, UTC normalisation, data checks | Duplicate/gap/outlier report; rerun produces same dataset hash | **PASS** (deterministic normalisation; live window refetch naturally differs) | 500-bar Binance fetch, validation ok=true, manifest+Parquet; test_data.py |
| 2 Baselines | Trend, breakout, mean-reversion | Unit tests; clear signal timing; no future-data leakage | **PASS** | test_strategies.py (truncation invariance) |
| 3 Simulator | Fee, spread, slippage, funding, fill, latency assumptions | Test cases show how each cost/assumption affects results | **PASS** | test_ledger_simulator.py; demo + real-data cost sensitivity |
| 4 Research factory | StrategySpec; sandboxed candidates; experiment tracker | Every run reproducible from version + config + data ID | **PARTIAL** | Specs/registry/tracker/diagnose implemented+tested; MLflow/LangGraph/Optuna deferred (D-006) |
| 5 Safety core | Portfolio risk gateway, order state machine, reconciliation, kill switch | Failure/duplicate/restart tests pass; no agent can bypass it | **PASS** | test_risk_and_orders.py |
| 6 Paper runtime | Live market feed + simulated orders; dashboard/alerts | Sustained paper run, no unexplained state mismatch | **PASS** (bounded window) | 45-min live BTCUSDT session 2026-12-07: 45 polls, 346 bars, 3 fills, 0 incidents/rejections, exit 0; replay fault drills also pass. Longer runs still to accumulate |
| 7 Promotion review | Predeclared statistical + operational criteria; rollback drill | Independent review signs off; criteria not changed post hoc | **NOT READY** | Gate function exists; no candidate meets gates on current evidence (D-009); no independent reviewer |
| 8 Restricted live pilot | Venue/legal/operational gates; separate key + authorisation | Explicit manual authorisation; very small scope; kill-switch path | **DISABLED** | Intentionally not implemented; LIVE_TRADING_ENABLED=False |

## Flowchart-derived requirements baked into the phases

- **01_architecture**: research/data → factory → screening → event simulation →
  independent evaluation gate ("pass only") → registry → runtime → independent
  risk gateway (allow/reject) → paper venue first → telemetry → learning analyst
  proposes hypotheses but never bypasses gates; telemetry also recalibrates
  simulation assumptions (dashed edge).
- **02_learning_loop**: observe → diagnose (labelled hypothesis) → one change
  per experiment → versioned candidate → backtest/stress → independent review →
  predeclared-gates diamond → no: archive with immutable evidence, loop to new
  hypothesis; yes: paper trade → promotion review (no automatic live activation).
- **03_execution_flow**: validated feed → concurrent workers → intent queue →
  portfolio risk check → decision diamond (fail/stale/uncertain → reject logged,
  no blind retry; pass → order manager, unique IDs, bounded retries) → paper
  venue → reconcile (unknown state ⇒ stop new risk) → metrics/audit (dashed
  feedback, not direct self-edit).
- **04_build_roadmap**: Phases 0–8 strictly gated as table above.

## Next concrete steps

1. Fill evidence (done at probe scale, 2026-12-08): Spot Testnet `--check`
   passed with owner-supplied fake-funds keys; paper fill-probe completed
   (1 live simulated fill); testnet probes #1/#2 placed 3 orders total, all
   venue-filled within seconds, zero testnet commission (TEST_REPORT
   43–45). This validates mechanics, not mainnet queue/adverse selection.
   Mainnet remains impossible.
2. Holdout SPENT 2026-12-08 (owner-authorized, single-use, marker-guarded):
   BTC FAIL, ETH nominal noise-scale pass, SOL FAIL → overall predeclared
   pass bar NOT met; candidate NOT promoted (TEST_REPORT #46, D-011).
   Segment consumed — never retune on it. **Attempt #2 foundation set up
   same day** (`docs/ATTEMPT2_PROTOCOL.md` FROZEN,
   `scripts/attempt2_collect.py`): isolated forward archive seeded
   (warmup only, not untouched), holdout = final 14d by rule, ≥56d
   forward bars required, hypothesis template intentionally empty.
   Zero evaluation has occurred on attempt-#2 data.
   **Transfer run (owner no-wait directive, same day):** hypothesis
   A2-XFER-01 frozen pre-download on untouched Coinbase BTC-USD 1h
   history; dataset downloaded+validated; evaluator marker-guarded +
   byte-exact. Holdout SPENT 2026-12-08: base +689.22 but pessimistic
   −5.53 → frozen pass bar NOT met; transfer rejected, no promotion
   (TEST_REPORT #50, D-012). Segment consumed.
3. **Recursive ML run ML-H01 (owner-directed, 2026-12-08):** frozen
   pre-download (ATTEMPT2_PROTOCOL Appendix B, D-013) — HistGradientBoosting
   direction classifier on Coinbase BTC-USD 1h, expanding-window weekly
   refits, embargoed labels. Collector + causal features + recursive
   engine + marker-guarded evaluator built and tested; frozen window
   downloaded+validated (1,052,640 1m bars, ok=true). **Development
   walk-forward FAILED** (base −61,911 / pessimistic −237,334 over 51
   refits) — no promotion; one-shot holdout (final 336 bars) remains
   UNSPENT and would only be spent on explicit owner authorization
   (expected to confirm the dev verdict).
   Forward Binance collection continues in parallel.
4. Accumulate longer paper sessions as operational evidence; keep rules
   frozen per session.
5. Decide MLflow vs JSON tracker based on experiment volume (D-006).
   (Done 2026-12-07: pip-audit clean; pattern secret scan clean;
   30d paginated dataset + walk-forward completed.)
