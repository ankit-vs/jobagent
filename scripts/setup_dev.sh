#!/usr/bin/env bash
# One-time developer setup after cloning (safe to re-run):
#   bash scripts/setup_dev.sh                 # venv + dev install + git hook + local scan blocklist
#   bash scripts/setup_dev.sh --no-venv       # only the git hook and the blocklist template
#   bash scripts/setup_dev.sh --replace-hooks # also replace a core.hooksPath you already use
set -eu
cd "$(dirname "$0")/.."

VENV=1
REPLACE_HOOKS=0
for arg in "$@"; do
  case "$arg" in
    --no-venv) VENV=0 ;;
    --replace-hooks) REPLACE_HOOKS=1 ;;
    -h|--help) sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

py_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; }

if [ "$VENV" = 1 ]; then
  if [ -d .venv ]; then
    if [ ! -x .venv/bin/python ] || [ ! -f .venv/bin/activate ] || ! py_ok .venv/bin/python; then
      echo "FAIL  .venv exists but is incomplete or older than Python 3.12." >&2
      echo "      Delete it yourself (rm -rf .venv), then run this script again." >&2
      exit 1
    fi
  else
    PY=""
    for cand in python3.12 python3; do
      if command -v "$cand" >/dev/null 2>&1 && py_ok "$(command -v "$cand")"; then
        PY=$(command -v "$cand"); break
      fi
    done
    if [ -z "$PY" ]; then
      echo "FAIL  Python 3.12 or newer not found. Install it (for example: brew install python@3.12)." >&2
      exit 1
    fi
    "$PY" -m venv .venv
  fi
  # shellcheck disable=SC1091
  . .venv/bin/activate
  pip install -q -e '.[dev]'
  echo "OK    dev install ($(python --version))"
fi

CURRENT=$(git config --get core.hooksPath || true)
if [ -n "$CURRENT" ] && [ "$CURRENT" != "scripts/githooks" ] && [ "$REPLACE_HOOKS" = 0 ]; then
  echo "WARN  core.hooksPath is already '$CURRENT'; left unchanged, so the personal-data hook is NOT"
  echo "      enabled. Run again with --replace-hooks to switch to scripts/githooks."
else
  git config core.hooksPath scripts/githooks
  echo "OK    git pre-commit hook enabled (blocks personal data and forbidden files)"
fi

BL="${JOBAGENT_SCAN_BLOCKLIST:-$HOME/.job-agent/blocklist.txt}"
if [ ! -f "$BL" ]; then
  if [ ! -d "$(dirname "$BL")" ]; then
    mkdir -p "$(dirname "$BL")"
    chmod 700 "$(dirname "$BL")"
  fi
  printf '%s\n' "# Optional. One term per line (case-insensitive): your full name, home town, employer" \
    "# names, your phone number in unusual formats. Emails, + numbers, common Indian mobile formats" \
    "# and secret keys are caught without this file. Never commit it." > "$BL"
  chmod 600 "$BL"
  echo "OK    created $BL (edit it to add your name and other terms)"
else
  echo "OK    blocklist exists: $BL"
fi

python3 scripts/scan_personal.py
if [ "$VENV" = 1 ]; then
  echo "Next: source .venv/bin/activate && agent init && agent doctor"
else
  echo "Next: activate your venv, then: agent init && agent doctor"
fi
