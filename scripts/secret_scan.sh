#!/usr/bin/env bash
# Pattern-based secret scan (worktree + every git revision).
# Not a gitleaks replacement: it catches credential-shaped literal
# assignments (>=20-char quoted or unquoted values) for the key names this
# project could ever use. Variable names, type annotations, the redacted
# repr, env-name constants (ALL_CAPS values) and short dummy test values
# are not literals and do not match. .env.example is names-only and
# therefore excluded by path.
set -uo pipefail
cd "$(dirname "$0")/.."

NAMES='(api[_-]?key|secret[_-]?key|private[_-]?key|passphrase|password|access[_-]?token)'
PATTERN="${NAMES}[\"']?[[:space:]]*[:=][[:space:]]*[\"'][A-Za-z0-9_+\/=.-]{20,}[\"']|${NAMES}[[:space:]]*=[[:space:]]*[A-Za-z0-9_-]{20,}"
# Env-name constants such as ENV_API_KEY = "QUANT_LAB_..." are names, not
# secrets (all-caps/underscore quoted values).
FILTER='"[A-Z_]{8,}"|'\''[A-Z_]{8,}'\''|super-secret-key'
status=0

scan() {
  # $1 = git grep rev spec ("--" worktree or a revision); prints matches.
  if [ "$1" = "--" ]; then
    git grep -nEi "$PATTERN" -- . ':(exclude).env.example' 2>/dev/null
  else
    git grep -nEi "$PATTERN" "$1" -- . ':(exclude).env.example' 2>/dev/null
  fi | grep -vEi "$FILTER" || true
}

echo "== worktree =="
if [ -n "$(scan --)" ]; then
  scan --
  echo "POTENTIAL SECRET ASSIGNMENTS FOUND"
  status=1
else
  echo "none"
fi

echo "== history =="
found=0
for rev in $(git rev-list --all); do
  if [ -n "$(scan "$rev")" ]; then
    scan "$rev"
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
