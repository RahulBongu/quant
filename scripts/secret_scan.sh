#!/usr/bin/env bash
# Pattern-based secret scan (worktree + every git revision).
# Not a gitleaks replacement: it catches credential-shaped assignments for
# the key names this project could ever use. .env.example is names-only and
# therefore excluded by path.
set -uo pipefail
cd "$(dirname "$0")/.."

PATTERN='(api[_-]?key|secret[_-]?key|private[_-]?key|passphrase|password|access[_-]?token)[[:space:]]*[:=]'
status=0

echo "== worktree =="
if git grep -nEi "$PATTERN" -- . ':(exclude).env.example'; then
  echo "POTENTIAL SECRET ASSIGNMENTS FOUND"
  status=1
else
  echo "none"
fi

echo "== history =="
found=0
for rev in $(git rev-list --all); do
  if git grep -nEi "$PATTERN" "$rev" -- . ':(exclude).env.example'; then
    found=1
  fi
done
if [ "$found" -eq 1 ]; then
  echo "POTENTIAL SECRET ASSIGNMENTS FOUND IN HISTORY"
  status=1
else
  echo "none"
fi

echo "== .env.example (names only) =="
cat .env.example
exit "$status"
