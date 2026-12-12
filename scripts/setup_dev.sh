#!/usr/bin/env bash
# One-time developer setup after cloning (safe to re-run):
#   bash scripts/setup_dev.sh            # venv + dev install + git hooks + local scan blocklist
#   bash scripts/setup_dev.sh --no-venv  # only the git hooks and the blocklist template
set -eu
cd "$(dirname "$0")/.."

if [ "${1:-}" != "--no-venv" ]; then
  if [ ! -d .venv ]; then
    PY=$(command -v python3.12 || command -v python3)
    "$PY" -m venv .venv
  fi
  # shellcheck disable=SC1091
  . .venv/bin/activate
  pip install -q -e '.[dev]'
  echo "OK    dev install ($(python --version))"
fi

git config core.hooksPath scripts/githooks
echo "OK    git pre-commit hook enabled (blocks personal data and forbidden files)"

BL="${JOBAGENT_SCAN_BLOCKLIST:-$HOME/.job-agent/blocklist.txt}"
if [ ! -f "$BL" ]; then
  mkdir -p "$(dirname "$BL")"
  printf '%s\n' "# Optional. One term per line (case-insensitive), e.g. your full name, home town," \
    "# employer names. Emails, phone numbers and secret keys are already caught without this file." \
    "# Never commit this file." > "$BL"
  chmod 600 "$BL"
  echo "OK    created $BL (edit it to add your name and other terms)"
else
  echo "OK    blocklist exists: $BL"
fi

python3 scripts/scan_personal.py
echo "Next: agent init && agent doctor   (see README)"
