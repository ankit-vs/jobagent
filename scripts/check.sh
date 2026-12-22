#!/usr/bin/env bash
# Developer gate: formatting, lint, types, import contract and tests. Run before every release.
#   bash scripts/check.sh            (unit tests only)
#   JOBAGENT_BROWSER_TESTS=1 bash scripts/check.sh   (also the ~3 minute browser tests)
set -u
cd "$(dirname "$0")/.."
FAIL=0
step() { if "$@"; then echo "PASS  $*"; else echo "FAIL  $*"; FAIL=1; fi; }
step ruff check .
step ruff format --check .
if command -v mypy >/dev/null 2>&1; then step mypy; else echo "SKIP  mypy (not installed: pip install mypy)"; fi
if command -v lint-imports >/dev/null 2>&1; then step lint-imports; else echo "SKIP  lint-imports (not installed: pip install import-linter)"; fi
step python -m pytest
python scripts/docs_check.py --reminders-only || true   # advice only: docs your changes still need
[ $FAIL -eq 0 ] && echo "CHECK OK" || { echo "CHECK FAILED"; exit 1; }
