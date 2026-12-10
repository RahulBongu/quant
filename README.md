# quant-lab

Local-first, risk-controlled quantitative crypto **research and paper-trading**
platform, built phase-gated from the supplied *Autonomous Quant Trading System
Build Playbook* (7 Dec 2026, v1.0) and its four flowcharts.

**Live trading is disabled.** There is no mainnet order path and no mainnet
credentials; `quant_lab.LIVE_TRADING_ENABLED` is `False`. An optional
**Spot Testnet** adapter (fake funds, `testnet.binance.vision` only) exists
solely to measure fill mechanics; it cannot reach a real-money venue.
Nothing here is a claim of profitability or HFT capability.

## Environment (verified 2026-12-06)

| Component | Verified value |
|---|---|
| Host OS | Windows 11 (build 26300), repo at `C:\quant-lab` |
| Execution OS | WSL2 Ubuntu 26.04 LTS (playbook-supported Linux target) |
| Python | 3.13.18 (uv-managed CPython in WSL) |
| uv | latest available in the verified environment |
| NautilusTrader | **2.0.0rc10** (pinned, pre-release: research/paper only) |
| pandas / pyarrow | 3.1.2 / 26.0.1 |
| NumPy / scikit-learn | 2.5.5 / 1.9.0 |
| pytest / ruff | 9.2.0 / 0.17.6 |

Exact resolved versions: `requirements.lock.txt`. Rationale and official API
sources: `docs/decisions/0001-engine-version.md`.

## Setup (WSL Ubuntu)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.13
cd /mnt/c/quant-lab          # C:\quant-lab per owner instruction (see D-002)
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -r requirements.lock.txt
```

## Run / verify

```bash
bash scripts/run_checks.sh                                   # pytest + ruff
bash scripts/secret_scan.sh                                  # credential pattern scan (worktree + history)
.venv/bin/python scripts/nautilus_spike.py                   # Phase 0 spike (synthetic)
PYTHONPATH=src .venv/bin/python scripts/demo_backtest.py     # synthetic demo, 3 cost presets
PYTHONPATH=src .venv/bin/python scripts/fetch_binance_sample.py   # public BTCUSDT 1m -> data/
PYTHONPATH=src .venv/bin/python scripts/run_baselines_on_dataset.py
PYTHONPATH=src .venv/bin/python scripts/paper_session.py --minutes 45 --poll-seconds 60
                                                             # live public feed, PAPER fills only
PYTHONPATH=src .venv/bin/python scripts/fetch_binance_history.py --days 30   # paginated history -> data/
PYTHONPATH=src .venv/bin/python scripts/walk_forward.py      # rolling-origin eval, holdout unspent
PYTHONPATH=src .venv/bin/python scripts/maker_testnet_session.py --check
                                                             # optional Spot Testnet setup check (fake funds)
PYTHONPATH=src .venv/bin/python scripts/ml_collect.py        # ML-H01 frozen-window download (integrity only)
PYTHONPATH=src .venv/bin/python scripts/ml_recursive_eval.py --dev
                                                             # recursive ML walk-forward (pre-holdout region only)
```

Current verified state: **146 tests pass in WSL**; see
`docs/IMPLEMENTATION_STATUS.md` for the Windows count and honest limitations.
Phase gates and next steps: `docs/IMPLEMENTATION_STATUS.md`.

## Spot Testnet probe (optional; fake funds only)

Fill mechanics cannot be proven by candle simulation. If you want venue
truth, create a free **Spot Testnet** key at
<https://testnet.binance.vision> (GitHub login), put only these two names in
your local `.env` (never mainnet keys), then:

```bash
PYTHONPATH=src .venv/bin/python scripts/maker_testnet_session.py --check
PYTHONPATH=src .venv/bin/python scripts/maker_testnet_session.py --execute --hours 2
```

The session is dry-run by default, applies the risk gateway, places at most
one resting limit order, cancels on exit, and refuses any non-testnet host.
Testnet fills are instrumentation evidence, not strategy/PnL evidence.

## Layout

`src/quant_lab/{data,strategies,backtest,portfolio,risk,execution,research,workflows,monitoring,ml}`
— see `docs/ARCHITECTURE.md`. Project records: `docs/IMPLEMENTATION_ROADMAP.md`,
`docs/REQUIREMENT_TRACEABILITY.md`, `docs/DECISIONS.md`, `docs/TEST_REPORT.md`,
`docs/RISK_AND_SECURITY.md`, `docs/CHANGELOG.md`, `reports/phase-0.md`.
