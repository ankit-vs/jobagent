#!/usr/bin/env bash
# Milestone M1 verification. Run from the repo root with the venv active.
#   bash scripts/verify_m1.sh          # offline checks (unit tests, synthetic-page browser tests, migration)
#   bash scripts/verify_m1.sh --live   # also READ your real LinkedIn Saved tab (no Apply clicks)
# Prints PASS/FAIL per step. Exit code 0 only if everything passed.
# The live step that clicks Apply (resolve-apply --click) is deliberately NOT automated: see the runbook.
set -u

PY="$(command -v python || command -v python3)"
export JOBAGENT_HOME="${JOBAGENT_HOME:-$HOME/.job-agent}"
LIVE=0
[ "${1:-}" = "--live" ] && LIVE=1
PASSED=0
FAILED=0
ok()   { echo "PASS  $1"; PASSED=$((PASSED + 1)); }
bad()  { echo "FAIL  $1"; [ -n "${2:-}" ] && printf '      %s\n' "$2"; FAILED=$((FAILED + 1)); }
note() { echo "NOTE  $1"; }
jq_() {  # jq_ <dotted.key> (JSON on stdin)
  "$PY" -c 'import sys, json
v = json.load(sys.stdin)
for k in sys.argv[1].split("."):
    v = None if v is None else v.get(k)
print(v)' "$1"
}
stats() { agent jobs --stats --json 2>/dev/null; }

echo "== M1 verification (home: $JOBAGENT_HOME) =="

# 1. version
VER_OUT="$(agent --version 2>&1)"; FILE_VER="$(cat VERSION 2>/dev/null || true)"
if [ "$VER_OUT" = "jobagent $FILE_VER" ] && [[ "$FILE_VER" == 0.[23].* ]]; then ok "agent CLI is M1 ($VER_OUT)"; else bad "agent CLI version" "got '$VER_OUT', VERSION file '$FILE_VER' (expected 0.2.x or 0.3.x; re-run: pip install -e .)"; fi

# 2. migration to schema v4, data preserved, re-runnable
BEFORE="$(agent status --json 2>/dev/null)"
OUT="$(agent init 2>&1)"; RC=$?
AFTER="$(agent status --json 2>/dev/null)"
AGAIN="$(agent init 2>&1)"
if [ $RC -eq 0 ] && [ "$(jq_ schema_version <<<"$AFTER")" -ge 4 ] 2>/dev/null \
   && grep -q "already up to date" <<<"$AGAIN" \
   && { [ "$(jq_ runs <<<"$BEFORE")" = "None" ] || [ "$(jq_ runs <<<"$BEFORE")" = "$(jq_ runs <<<"$AFTER")" ]; }; then
  ok "database schema is current (v4 or newer); init is re-runnable and kept existing rows"
else
  bad "migration to current schema" "$OUT / before: $BEFORE / after: $AFTER"
fi

# 3. doctor
OUT="$(agent doctor 2>&1)"; RC=$?
if [ $RC -eq 0 ]; then ok "agent doctor"; else bad "agent doctor" "$OUT"; fi

# 4. unit tests
if "$PY" -c 'import pytest' 2>/dev/null; then
  OUT="$("$PY" -m pytest 2>&1)"; RC=$?
  if [ $RC -eq 0 ]; then ok "unit tests ($(tail -1 <<<"$OUT"))"; else bad "unit tests" "$(tail -20 <<<"$OUT")"; fi
  OUT="$(JOBAGENT_BROWSER_TESTS=1 "$PY" -m pytest tests/test_scanner_browser.py 2>&1)"; RC=$?
  if [ $RC -eq 0 ]; then ok "scanner tests on synthetic pages in headless Chrome ($(tail -1 <<<"$OUT"))"; else bad "synthetic browser tests" "$(tail -25 <<<"$OUT")"; fi
else
  note "pytest not installed (pip install -e '.[dev]'): skipped unit and browser tests"
fi

# 5. M0 regression: lock / STOP behaviour still works
if [ -f scripts/verify_m0.sh ]; then
  OUT="$(bash scripts/verify_m0.sh 2>&1)"; RC=$?
  if [ $RC -eq 0 ]; then ok "M0 checks still pass ($(grep RESULT <<<"$OUT"))"; else bad "M0 regression" "$(tail -15 <<<"$OUT")"; fi
fi

if [ $LIVE -eq 0 ]; then
  echo "SKIP  live LinkedIn checks (re-run with --live; needs 'agent login' done)"
else
  echo "-- live checks: reading your Saved tab (no Apply is clicked) --"

  # Gentle on LinkedIn: ONE full read of the Saved tab, then a short re-run (2 pages). Always --slow.
  # 6+7. real read into the DB (a complete scan also proves count == "Saved - N" and that paging works)
  OUT="$(agent saved-jobs --slow 2>&1)"; RC=$?
  echo "$OUT" | sed 's/^/        /'
  FOUND="$(sed -n 's/^SAVED JOBS: found \([0-9]*\) of .*/\1/p' <<<"$OUT")"
  SHOWN="$(sed -n 's/^SAVED JOBS: found [0-9]* of \([0-9?]*\) shown.*/\1/p' <<<"$OUT")"
  T1="$(stats | jq_ total)"
  if [ $RC -eq 0 ] && [ -n "$FOUND" ] && [ "$FOUND" = "$SHOWN" ]; then
    ok "read: found $FOUND jobs = $SHOWN shown on LinkedIn (pagination/loading works)"
  else
    bad "count matches LinkedIn" "exit=$RC found='$FOUND' shown='$SHOWN'. Send the output above + 'agent snapshot saved'"
  fi
  if [ -n "$FOUND" ] && [ "${T1:-0}" -ge "$FOUND" ] 2>/dev/null; then ok "saved-jobs wrote the jobs (DB total: $T1)"; else bad "saved-jobs" "exit=$RC total=$T1 :: $(tail -5 <<<"$OUT")"; fi

  # 8. re-run adds no duplicates (limited to ~2 pages: upserts are idempotent, so this proves it cheaply)
  echo "        (re-running a short read of ~20 jobs, about 2 pages, to prove no duplicates; output is summarised)"
  OUT="$(agent saved-jobs --limit 20 --slow 2>&1)"; RC=$?
  T2="$(stats | jq_ total)"
  if [ $RC -eq 0 ] && [ "$T1" = "$T2" ] && grep -q "new: 0 " <<<"$OUT"; then ok "re-run added no duplicates (total still $T2): $(grep -E 'new:' <<<"$OUT" | sed 's/^ *//')"; else bad "idempotent re-run" "exit=$RC before=$T1 after=$T2 :: $(grep -E 'new:|SAVED' <<<"$OUT")"; fi

  # 9. Easy Apply flagged
  EASY="$(stats | jq_ easy_apply)"
  if [ "${EASY:-0}" -gt 0 ] 2>/dev/null; then ok "Easy Apply jobs flagged: $EASY (state SKIPPED_EASY_APPLY)"; else note "0 Easy Apply jobs flagged. Fine if none of your saved jobs use Easy Apply; otherwise tell me (the list cards may not show it until resolve-apply)"; fi

  # 10. dry-run resolve: finds the Apply button on the job pages, clicks nothing
  OUT="$(agent resolve-apply --limit 3 --slow 2>&1)"; RC=$?
  echo "$OUT" | sed 's/^/        /'
  if [ $RC -eq 0 ] && grep -q "RESOLVE DONE: .* 0 failed" <<<"$OUT"; then ok "resolve-apply dry run: Apply buttons found on 3 job pages"; else bad "resolve-apply dry run" "exit=$RC. Send the output above + 'agent snapshot job --job-id <id>'"; fi

  # 11. logged-out run stops cleanly with BLOCKED (fresh, empty Chrome profile)
  TMP="$(mktemp -d)"
  OUT="$(JOBAGENT_HOME="$TMP" agent saved-jobs 2>&1)"; RC=$?
  rm -rf "$TMP"
  if [ $RC -eq 3 ] && grep -q "BLOCKED" <<<"$OUT"; then ok "logged-out run stopped with BLOCKED (exit 3)"; else bad "logged-out run" "exit=$RC (want 3) :: $(tail -4 <<<"$OUT")"; fi
fi

echo
echo "RESULT: $PASSED passed, $FAILED failed"
[ $FAILED -eq 0 ]
