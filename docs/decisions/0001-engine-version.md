# D-0001 / DECISIONS D-001 — Engine version spike (Phase 0)

## Decision

Pin **`nautilus_trader==2.0.0rc10`** with **Python 3.13.18** in WSL2 Ubuntu
26.04, for research/paper prototyping only. Do not mix 1.x and 2.x examples.
Reassess the stable line before any production/live decision.

## Why this version

- Playbook §5 Step 4: test `2.0.0rc10` in an isolated environment as the
  current documented release candidate (checked 7 Dec 2026); pin exact version.
- PyPI verified live during setup: `2.0.0rc10` exists (latest stable shown by
  PyPI was `1.231.0`); `requires_python >=3.13,<3.16`; Linux x86_64 wheel used.
- Playbook caveat honoured: 2.x is pre-release, **not production-ready**,
  research/paper-only in this repo.

## Official API sources used (exact version)

GitHub repo `nautechsystems/nautilus_trader`, tag `v2.0.0rc10`:

- `examples/backtest/synthetic_data_pnl_test.py` — `BacktestEngine(BacktestEngineConfig)`,
  `add_venue/add_instrument/add_data/add_strategy`, `PerContractFeeModel`, reports.
- `docs/tutorials/ema_cross.py` — `StrategyConfig.__init__` pattern and
  `Strategy.on_bar/submit_order` usage.

`scripts/nautilus_spike.py` is an adapted minimal version of that pattern
(synthetic 6E.SIM bars, buy bar 1 / sell bar 7). Verified result 2026-12-06:
`SPIKE_PASS`, 2 fills (1.10010 buy / 1.10070 sell, 2.50 USD commission each),
position opened and closed, account report generated. Report generation
requires pandas in rc10 — recorded as a dependency finding.

Alternative considered: stable `1.231.0`. Rejected for the spike because the
playbook directs testing the documented rc10 candidate first; switching
lines later requires redoing the spike against 1.x-only examples.
