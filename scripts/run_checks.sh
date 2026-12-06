#!/usr/bin/env bash
# Phase 0-6 verification: pytest + ruff. Run inside WSL Ubuntu:
#   bash scripts/run_checks.sh
set -u
cd "$(dirname "$0")/.." || exit 99
.venv/bin/python -m pytest -q
pytest_code=$?
.venv/bin/python -m ruff check src tests scripts
ruff_code=$?
echo "PYTEST_EXIT:$pytest_code"
echo "RUFF_EXIT:$ruff_code"
if [ "$pytest_code" -ne 0 ] || [ "$ruff_code" -ne 0 ]; then
  exit 1
fi
