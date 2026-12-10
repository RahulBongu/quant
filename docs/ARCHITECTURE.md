# Architecture (implemented)

Boundaries follow FC-01/02/03 exactly: **research proposes, deterministic
gates dispose, the risk gateway alone authorizes, paper fills only.** An
LLM/worker has no path to risk config, secrets, or order submission.

```mermaid
flowchart TB
    RS[Research sources] --> SPEC[Versioned StrategySpec]
    MD[Binance/Coinbase public history] --> ING[Ingestion + validation<br/>immutable raw, UTC, gaps]
    SPEC --> REG[Registry + experiment tracker<br/>failures retained]
    ML[ML features + recursive refits<br/>simulation targets only] --> SIM
    ING --> SIM[Event simulator<br/>next-bar execution, costs]
    REG --> GATE{Predeclared gates<br/>validation + holdout + pessimistic}
    SIM --> GATE
    GATE -->|pass only| PAPER[Paper runtime<br/>REPLAY / polling public feed]
    PAPER --> RISK[Independent risk gateway<br/>fail-closed, kill switch]
    RISK -->|allow / reject| OM[Order manager<br/>state machine, dedup, reconcile]
    OM --> LED[Ledger<br/>fills, fees, funding, P&L, drawdown]
    LED --> TEL[Telemetry<br/>latency p50/95/99, daily report, incidents]
    TEL -->|diagnose, one-change hypothesis| SPEC
    NT[NautilusTrader 2.0.0rc10 spike<br/>isolated, synthetic only] -.->|compatibility proof| SIM
```

## Modules

| Package | Responsibility | May not |
|---|---|---|
| `data` | Public loaders, polling feed (closed bars only, gap/stale stop), validation, immutable archive, manifests, Parquet | invent/alter raw data |
| `strategies` | StrategySpec + pure causal target functions | access future bars, place orders |
| `backtest` | Cost presets, next-bar simulator, chronological splits, holdout guard | shuffle time, evaluate holdout twice |
| `portfolio` | Average-cost ledger, realized/unrealized P&L, funding, drawdown | net across instruments silently |
| `risk` | Single fail-closed gateway for all strategies | be bypassed by research/AI code |
| `execution` | Order states, idempotent IDs, bounded retries, reconciliation, snapshot recovery; optional Spot Testnet-only order path (host-allowlisted, fake funds) | blind-retry UNKNOWN; touch mainnet |
| `research` | Registry, gates (max PAPER_APPROVED), failure taxonomy | promote to live (raises) |
| `monitoring` | Latency, alert dedup, paper runtime (replay + live), fault injection, daily report | place mainnet/live orders (no such adapter) |
| `ml` | Causal features/labels, frozen HistGradientBoosting model, expanding-window refits | tune on holdouts, place orders, enable live trading |
| `workflows` | Reserved; LangGraph deferred per D-006 | — |

## Key contracts

- **Timing:** signal at bar t (info ≤ t) → execute t+1 open. Enforced in
  simulator and paper runtime; proven by truncation-invariance tests.
- **Money:** Decimal everywhere in data/ledger/risk. Strategies compute in
  float internally; that boundary is explicit in `baselines.py`.
- **Identity:** every intent/order carries a mandatory client_order_id;
  resubmission returns the existing order (no duplicate exposure).
- **Fail-closed:** missing/malformed risk limit, missing data ts, stale
  feed, kill switch, duplicate ID ⇒ REJECT with reasons logged.
- **Unknown state:** reconciliation mismatch/missing/unknown ⇒ report
  `ok=False`; callers must stop opening risk (paper runtime engages the
  kill switch on feed faults).
- **Live/paper feed:** polls public REST klines, emits only closed bars,
  deduplicates by timestamp, and treats gap/stale/malformed payload as
  `FeedIntegrityError` — the runtime stops new risk rather than trading on
  uncertain state. `scripts/paper_session.py` freezes the run config first
  and always writes events, incident log, daily report and result JSON.
- **Testnet execution (instrumentation only):** `scripts/maker_testnet_session.py`
  uses the same MRv3 decisions/feed but posts resting limits on Binance Spot
  Testnet (`--execute`, fake funds) via `execution/binance_testnet.py`.
  Fills are read back from the venue (`executedQty`), never simulated; the
  runner keeps one order, expires/cancels it, and fails closed on uncertain
  state. The client's host allowlist makes a mainnet request impossible.
  Testnet prices/liquidity differ from mainnet, so results are fill-mechanics
  evidence, not PnL/strategy evidence.
- **Recursive ML (research only):** `scripts/ml_recursive_eval.py --dev`
  slices the development region before causal feature construction,
  refits the frozen HistGradientBoosting classifier on expanding
  windows with a one-bar label embargo, and submits only simulation
  targets `{‐1,0,+1}` to the existing taker simulator. It cannot place
  orders; the holdout path is marker-guarded and was not spent in the
  v0.22.0 hardening pass.
