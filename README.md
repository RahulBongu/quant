# quant-lab

Local-first, risk-controlled quantitative crypto **research and paper-trading**
platform, built phase-gated from the supplied *Autonomous Quant Trading System
Build Playbook* (7 Dec 2026, v1.0) and its four flowcharts.

**Live trading is disabled.** There is no live order path, no exchange
credentials are needed or stored, and `quant_lab.LIVE_TRADING_ENABLED` is
`False`. Nothing here is a claim of profitability or HFT capability.

## Environment (verified 2026-12-06)

| Component | Verified value |
|---|---|
| Host OS | Windows 11 (build 26300), repo at `C:\quant-lab` |
| Execution OS | WSL2 Ubuntu 26.04 LTS (playbook-supported Linux target) |
| Python | 3.13.18 (uv-managed CPython in WSL) |
| uv | 0.13.13 |
| NautilusTrader | **2.0.0rc10** (pinned, pre-release: research/paper only) |
| pandas / pyarrow | 3.1.2 / 26.0.1 |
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
```

Current verified state: **100 tests pass in WSL** (97 pass + 3 skip on native
Windows Python, where Nautilus/Parquet are absent). Phase gates, honest
limitations, and next steps: `docs/IMPLEMENTATION_STATUS.md`.

## Layout

`src/quant_lab/{data,strategies,backtest,portfolio,risk,execution,research,workflows,monitoring}`
— see `docs/ARCHITECTURE.md`. Project records: `docs/IMPLEMENTATION_ROADMAP.md`,
`docs/REQUIREMENT_TRACEABILITY.md`, `docs/DECISIONS.md`, `docs/TEST_REPORT.md`,
`docs/RISK_AND_SECURITY.md`, `docs/CHANGELOG.md`, `reports/phase-0.md`.
