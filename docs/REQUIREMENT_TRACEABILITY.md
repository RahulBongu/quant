# Requirement traceability matrix

Sources: **PB** = Build Playbook PDF/DOCX (identical content, verified by
extraction: DOCX 24,573 chars, 4 embedded flowchart images); **FC-01..04** =
flowcharts in `quant_trading_flowcharts_source.zip` (PNG+DOT inspected);
**MI** = governing master instruction in the user prompt.

## Source inventory (what each document defines)

| Source | Defines |
|---|---|
| PB pp.1–2 | Scope, first-milestone rule, 8-step build order, 2.x pre-release caveat |
| PB p.3 / FC-01 | System architecture boundaries and feedback edges |
| PB p.4 / FC-02 | Recursive learning loop rules; LLM never changes risk/secrets |
| PB p.5–6 / FC-03 | Multi-strategy shared-risk order flow; execution behaviour table |
| PB p.7 / FC-04 | Phase roadmap 0–8 and gates |
| PB p.8 | Phase table exit conditions |
| PB pp.8–10 | Day-1 setup: WSL, uv, repo layout, .gitignore, Phase 0 exit gate |
| PB p.11–12 | Phase 1–4 checklists; worker allow/deny table |
| PB p.13 | Risk gateway controls table; paper-trading checklist |
| PB p.14 | Tool installation order; deferred tools gate |
| PB p.15 | Phase-0-only coding-agent prompt; "what to ask after Phase 0" |
| PB p.16 | Release gates, first-week plan, out-of-scope list |
| PB p.17 | Official references (Nautilus version status) |
| MI §1–10 | Traceability/docs set, autonomy with hard gates, safety defaults, verification list |

## Requirements → implementation → evidence

| ID | Requirement (source) | Implementation | Test / evidence | Status |
|---|---|---|---|---|
| REQ-01 | Clean repo, README, .gitignore, empty secrets store (PB §1,§5) | Repo scaffold, `.env.example` names-only | git status shows data/.venv ignored | PASS |
| REQ-02 | Pinned engine version + minimal official backtest (PB §5, FC-04 P0) | `scripts/nautilus_spike.py` (rc10 API) | SPIKE_PASS, 2 fills; reports/phase-0.md | PASS |
| REQ-03 | pytest + Ruff clean (PB §5 Step 6) | pyproject config, run_checks.sh | 42 passed / ruff clean (WSL) | PASS |
| REQ-04 | One venue/instrument loader; immutable raw; UTC (PB §6 P1) | `data/binance_public.py`, `data/store.py` | 500 bars archived sha256 ffad524c…; test_data | PASS |
| REQ-05 | Duplicate/gap/monotonic/OHLC/outlier checks (PB §6 P1) | `data/validation.py` | test_data cases per defect | PASS |
| REQ-06 | Manifest: range, venue, instrument, schema, hash (PB §6 P1) | `DatasetManifest` | manifest 5560919f… in TEST_REPORT | PASS |
| REQ-07 | Features at t use only info ≤ t (PB §6 P1/P2) | causal baselines + next-bar simulator | truncation-invariance tests | PASS |
| REQ-08 | Trend/breakout/mean-reversion baselines + specs (PB §6 P2) | `strategies/baselines.py`, `spec.py` | test_strategies | PASS |
| REQ-09 | Fees/spread/slippage/funding/fills documented+tested (PB §6 P3) | `backtest/simulator.py` presets | test_ledger_simulator; demo sensitivity | PASS |
| REQ-10 | Ledger: P&L, fees, funding, drawdown (MI §3.4) | `portfolio/ledger.py` | exact-value tests (18.00 etc.) | PASS |
| REQ-11 | Structured StrategySpec; versioned experiments; failures retained (PB §6 P4, FC-02) | `research/registry.py` | test_research_paper (save/load) | PASS* (substitute tracker, D-006) |
| REQ-12 | AI never approves itself / bypasses risk / changes limits (PB p.4, FC-01/02) | registry max PAPER_APPROVED; risk config is plain data, gateway fail-closed | promote_to_live raises; gateway tests | PASS |
| REQ-13 | Shared portfolio risk gateway, fail-closed defaults (PB §7, FC-03) | `risk/gateway.py` | test_risk_and_orders rejections | PASS |
| REQ-14 | Order states submitted/ack/partial/filled/canceled/rejected/unknown (PB p.6) | `execution/orders.py` | lifecycle + invalid transition tests | PASS |
| REQ-15 | Unique client IDs, idempotency, bounded retries, no blind retry on unknown (FC-03) | OrderManager submit/retry | dedup + unknown-retry tests | PASS |
| REQ-16 | Reconciliation; unknown ⇒ stop new risk (FC-03) | `reconcile()` report ok=False on mismatch/missing/unknown | reconcile tests | PASS |
| REQ-17 | Restart recovery (PB §7) | snapshot/restore JSON | restore-then-continue test | PASS |
| REQ-18 | Kill switch independent pathway (PB §7) | `KillSwitch` (manual-confirmation reset) | test + paper disconnect drill | PASS |
| REQ-19 | Stale/gapped feed ⇒ no new entries (FC-03) | gateway freshness check; paper stale_at injection | stale rejection test | PASS |
| REQ-20 | Paper runtime: live feed + simulated orders, mode obvious (PB §7) | `monitoring/paper.py` + `data/live_feed.py` polling source | 45-min live session exit 0, 3 fills, 0 incidents; test_live_feed | PASS (bounded window) |
| REQ-21 | Fault injection: reconnect/stale/partial/reject/restart (PB §7) | fault hooks + order tests | disconnect/stale/partial/reject tests | PASS (replay-scoped) |
| REQ-22 | Latency p50/p95/p99 recorded (PB p.6) | `monitoring/metrics.py` | exact percentile test | PASS |
| REQ-23 | Daily report + incident log even with no trades (PB §7) | PaperReport + daily_report_text; session artifacts | 45-min session daily_report.txt + incident_log.txt written | PASS |
| REQ-24 | Predeclared promotion gates; no post-hoc changes (FC-02, PB §4) | `GateCriteria` + pure `evaluate_gates` | gate tests; D-009 no candidate passes | PASS (mechanism); promotion NOT READY |
| REQ-25 | Live disabled by default; separate authorisation (PB §4 P8) | `LIVE_TRADING_ENABLED=False`; no mainnet adapter/path; testnet adapter host-allowlisted | smoke test; host-allowlist tests; testnet probe #2 completed clean (TEST_REPORT #45) | PASS (mainnet non-implementation) |
| REQ-26 | Docs set maintained in-repo (MI §8) | docs/*.md + reports/phase-0.md | this file set | PASS |
| REQ-27 | No secrets/datasets tracked (PB §5) | .gitignore verified via git status | TEST_REPORT | PASS |
| REQ-28 | No Rakazo/Agenta unless required (MI §4, PB p.14 later-only) | not introduced | pyproject/lock inspection | PASS |
| REQ-29 | Fill-mechanics evidence without live trading (owner instruction 2026-12-08) | `execution/binance_testnet.py`, `execution/testnet_maker.py`, `scripts/maker_testnet_session.py` — testnet only, env creds, risk gateway, cleanup | `tests/test_binance_testnet.py` (17 tests); probes #1/#2 (TEST_REPORT #44–45) | IMPLEMENTED + RUN; mechanics only, not mainnet/PnL evidence |
| REQ-30 | Recursive learning from historical data (owner instruction 2026-12-08) | `src/quant_lab/ml/{features,model,recursive}.py`, `scripts/ml_collect.py`, `scripts/ml_recursive_eval.py` — frozen ML-H01, expanding-window refits, embargoed labels | `tests/test_ml_recursive.py`; development walk-forward recorded in TEST_REPORT #51 | IMPLEMENTED + RUN (development); FAIL under base/pessimistic costs; ML holdout UNSPENT |

## Conflicts recorded

See DECISIONS.md D-002 (repo location), D-006 (deferred tooling),
D-007 (Phase-0-only vs proceed-to-next-milestone). *REQ-11 PASS is against
the functional exit condition, with the MLflow tool substitution recorded.
