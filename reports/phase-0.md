# Phase 0 report — foundation spike (2026-12-06)

## Environment (verified by running, not assumed)

| Item | Value |
|---|---|
| Host | Windows 11 build 26300; repo `C:\quant-lab` (empty git repo, no commits yet) |
| Execution | WSL2, Ubuntu 26.04 LTS, kernel 6.18.33.2 |
| Python | 3.13.18 (uv CPython, WSL) |
| uv | 0.13.13 |
| git | 2.55.0.windows.3 (host) / 2.53.0 (WSL) |
| nautilus_trader | **2.0.0rc10** (`import nautilus_trader; __version__` → `2.0.0rc10`) |
| pandas / pyarrow | 3.1.2 / 26.0.1 (pandas required by rc10 report generation — found by failure) |
| pytest / ruff | 9.2.0 / 0.17.6 |

## Commands and outcomes

1. Inspected supplied PDF (17 pp.), DOCX (extracted text identical),
   flowchart ZIP (4×PNG + 4×DOT + README — all viewed/read).
2. `uv venv --python 3.13 .venv` in `/mnt/c/quant-lab` — OK.
3. `uv pip install nautilus_trader==2.0.0rc10 pytest ruff` — OK.
4. `.venv/bin/python scripts/nautilus_spike.py` — after two recorded
   failures (StrategyConfig positional-arg misuse; pandas missing for
   reports) and one assertion fix: **SPIKE_PASS**, exit 0.
   Evidence: BUY fill 1 @ 1.10010 (commission 2.50 USD), SELL fill 1 @
   1.10070 (commission 2.50 USD), 1 position opened and closed,
   account/order-fills/positions reports generated, engine disposed cleanly.
5. `bash scripts/run_checks.sh` — **42 passed; Ruff all checks passed**.
6. `git status --ignored` — `.venv/`, caches, `data/`, `reports/generated/`
   ignored; `.env.example` (names only) is the only env file present.

## Phase 0 exit gate (playbook §5)

| Check | Evidence | Result |
|---|---|---|
| Environment documented + reproducible | README table + requirements.lock.txt; fresh `run_checks.sh` passes | PASS |
| Engine imports and prints exact version | `2.0.0rc10` | PASS |
| Minimal official-API backtest completes | adapted rc10 synthetic example, SPIKE_PASS | PASS |
| pytest + Ruff, no unexplained failures | 42 passed / clean (initial failures explained in TEST_REPORT) | PASS |
| No secrets/local datasets tracked; report saved | gitignore verified; this file | PASS |

Known limitation: rc10 is pre-release (research/paper only). Native Windows
is not the runtime target; the stdlib core also passes there (39/3-skip).
Phase 1 proceeded only after this gate passed (D-007).
