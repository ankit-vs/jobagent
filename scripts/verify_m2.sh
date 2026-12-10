#!/usr/bin/env bash
# Milestone M2 verification (analyzer: filters, scoring, review). Run from the repo root, venv active.
#   bash scripts/verify_m2.sh          # offline: tests + a scratch-database functional proof (no LinkedIn, no LLM)
#   bash scripts/verify_m2.sh --live   # also: LLM test call + a READ-ONLY analysis of your real saved jobs
# Prints PASS/FAIL per step. Exit code 0 only if everything passed.
set -u

PY="$(command -v python || command -v python3)"
REAL_HOME="${JOBAGENT_HOME:-$HOME/.job-agent}"
LIVE=0
[ "${1:-}" = "--live" ] && LIVE=1
PASSED=0
FAILED=0
ok()   { echo "PASS  $1"; PASSED=$((PASSED + 1)); }
bad()  { echo "FAIL  $1"; [ -n "${2:-}" ] && printf '      %s\n' "$2"; FAILED=$((FAILED + 1)); }
note() { echo "NOTE  $1"; }
jq_() {
  "$PY" -c 'import sys, json
v = json.load(sys.stdin)
for k in sys.argv[1].split("."):
    v = None if v is None else v.get(k)
print(v)' "$1"
}

echo "== M2 verification (real home: $REAL_HOME) =="

# 1. version
VER_OUT="$(agent --version 2>&1)"; FILE_VER="$(cat VERSION 2>/dev/null || true)"
if [ "$VER_OUT" = "jobagent $FILE_VER" ] && [[ "$FILE_VER" == 0.3.* ]]; then ok "agent CLI is M2 ($VER_OUT)"; else bad "agent CLI version" "got '$VER_OUT', VERSION file '$FILE_VER' (expected 0.3.x; run: pip install -e .)"; fi

# 2. migration to schema v5 on the real database, re-runnable, skills.yaml created
OUT="$(JOBAGENT_HOME="$REAL_HOME" agent init 2>&1)"; RC=$?
AGAIN="$(JOBAGENT_HOME="$REAL_HOME" agent init 2>&1)"
V="$(JOBAGENT_HOME="$REAL_HOME" agent status --json 2>/dev/null | jq_ schema_version)"
if [ $RC -eq 0 ] && [ "$V" = "5" ] && grep -q "already up to date" <<<"$AGAIN" && [ -f "$REAL_HOME/skills.yaml" ]; then
  ok "database at schema v5, init re-runnable, skills.yaml present"
else
  bad "migration / skills.yaml" "rc=$RC schema=$V :: $OUT"
fi

# 3. doctor
OUT="$(agent doctor 2>&1)"; RC=$?
if [ $RC -eq 0 ]; then ok "agent doctor"; else bad "agent doctor" "$OUT"; fi

# 4. tests (unit + synthetic pages in headless Chrome)
if "$PY" -c 'import pytest' 2>/dev/null; then
  OUT="$("$PY" -m pytest -q 2>&1)"; RC=$?
  if [ $RC -eq 0 ]; then ok "unit tests ($(tail -1 <<<"$OUT"))"; else bad "unit tests" "$(tail -20 <<<"$OUT")"; fi
  OUT="$(JOBAGENT_BROWSER_TESTS=1 "$PY" -m pytest -q tests/test_scanner_browser.py 2>&1)"; RC=$?
  if [ $RC -eq 0 ]; then ok "synthetic-page browser tests ($(tail -1 <<<"$OUT"))"; else bad "synthetic browser tests" "$(tail -20 <<<"$OUT")"; fi
else
  note "pytest not installed (pip install -e '.[dev]'): skipped tests"
fi

# 5. functional proof on a SCRATCH home (your real data is not touched)
SCR="$(mktemp -d)"
export JOBAGENT_HOME="$SCR"
agent init >/dev/null 2>&1
"$PY" - <<'PYEOF'
from jobagent import db
from jobagent.paths import get_paths
c = db.connect(get_paths().db_file)
rows = [
    ("1", "Senior AI Engineer", "Bengaluru, Karnataka, India (Remote)"),
    ("2", "Lead ML Engineer", "Berlin, Germany (Hybrid)"),
    ("3", "Junior Developer", "Pune, India"),
    ("4", "Senior Software Engineer", "Warsaw, Poland"),
    ("5", "Engineering Manager, AI", "London, United Kingdom"),
]
for jid, title, loc in rows:
    n = db.add_job(c, jid, title=title, company="Acme", location=loc)
    c.execute("UPDATE jobs SET in_saved=1 WHERE id=?", (n,))
PYEOF
OUT="$(agent analyze --no-jd --no-llm 2>&1)"; RC=$?
STATES="$(agent jobs --stats --json | jq_ states)"
if [ $RC -eq 0 ] && grep -q "SKIP .*Junior" <<<"$OUT" && grep -q "ASK .*Warsaw" <<<"$OUT" && grep -q "ASK .*Engineering Manager" <<<"$OUT"; then
  ok "filters: junior skipped; out-of-list location and manager title wait for you"
else
  bad "filters on scratch data" "rc=$RC :: $OUT"
fi
OUT2="$(agent analyze --no-jd --no-llm 2>&1)"; STATES2="$(agent jobs --stats --json | jq_ states)"
if [ "$STATES" = "$STATES2" ] && grep -q "examined 2" <<<"$OUT2"; then ok "re-run changes nothing (idempotent): $STATES2"; else bad "idempotent re-run" "before=$STATES after=$STATES2"; fi
agent review >/dev/null 2>&1; RC=$?
OUT="$(agent review --approve 4 2>&1)"; RC2=$?
OUT3="$(agent review --reject 5 2>&1)"
if [ $RC -eq 0 ] && [ $RC2 -eq 0 ] && grep -q "4: approved" <<<"$OUT" && grep -q "5: rejected" <<<"$OUT3"; then ok "review: approve and reject both work"; else bad "review" "$OUT / $OUT3"; fi
rm -rf "$SCR"
export JOBAGENT_HOME="$REAL_HOME"

# 6. LLM readiness (informational offline)
OUT="$(agent llm status 2>&1)"; RC=$?
if [ $RC -eq 0 ]; then ok "LLM is configured: $(grep -E '^(provider|model)' <<<"$OUT" | tr '\n' ' ')"; else note "LLM not ready yet (needed only for scores with an LLM part): $(tail -1 <<<"$OUT")"; fi

if [ $LIVE -eq 1 ]; then
  echo "-- live checks (real data; reads job pages only, clicks nothing) --"
  # 7. LLM test call (skipped if not ready)
  if [ $RC -eq 0 ]; then
    OUT="$(agent llm test 2>&1)"
    if grep -q "^PASS" <<<"$OUT"; then ok "LLM test call: $OUT"; else bad "LLM test call" "$OUT"; fi
  else
    note "skipped LLM test (not configured)"
  fi
  # 8. dry run on real jobs: writes nothing
  B="$(agent jobs --stats --json | jq_ states)"
  AGENT_RECHECK="$(agent review --recheck 2>&1 | head -1)"; note "$AGENT_RECHECK"
  B="$(agent jobs --stats --json | jq_ states)"
  OUT="$(agent analyze --dry-run --no-jd 2>&1)"; RC=$?
  A="$(agent jobs --stats --json | jq_ states)"
  echo "$OUT" | tail -8 | sed 's/^/        /'
  if [ $RC -eq 0 ] && [ "$B" = "$A" ] && grep -q "ANALYZE DONE" <<<"$OUT"; then ok "dry run on your real jobs wrote nothing"; else bad "dry run" "rc=$RC before=$B after=$A"; fi
  # 9. read 3 real descriptions (3 LinkedIn page loads) and score
  OUT="$(agent analyze --fetch-limit 3 --slow 2>&1)"; RC=$?
  echo "$OUT" | tail -14 | sed 's/^/        /'
  if grep -q "examined 0:" <<<"$OUT"; then
    bad "analyze had nothing to examine" "0 DISCOVERED jobs. If jobs are stuck in AWAITING_DECISION run: agent review --recheck ; then re-run this script"
  elif [ $RC -eq 0 ] && grep -q "ANALYZE DONE" <<<"$OUT"; then ok "analyze read descriptions and scored (see lines above)"; else bad "analyze --fetch-limit 3" "rc=$RC. Send the output + 'agent snapshot job --job-id <id>'"; fi
  # 9b. preferences and rescore (no page loads; dry run writes nothing)
  OUT="$(agent prefs show 2>&1)"; RC=$?
  if [ $RC -eq 0 ] && grep -q "primary focus" <<<"$OUT"; then ok "agent prefs show"; else bad "agent prefs show" "$OUT"; fi
  B="$(agent jobs --stats --json | jq_ states)"
  OUT="$(agent analyze --rescore --dry-run --no-llm 2>&1)"; RC=$?
  A="$(agent jobs --stats --json | jq_ states)"
  if [ $RC -eq 0 ] && [ "$B" = "$A" ] && grep -q "RESCORE DONE" <<<"$OUT"; then ok "rescore dry run changed nothing"; else bad "rescore dry run" "rc=$RC :: $(tail -5 <<<"$OUT")"; fi
  # 10. no-JD-fetch re-run changes nothing for already analysed jobs
  B="$(agent jobs --stats --json | jq_ states)"
  agent analyze --fetch-limit 0 >/dev/null 2>&1
  A="$(agent jobs --stats --json | jq_ states)"
  if [ "$B" = "$A" ]; then ok "re-run without fetching changed nothing"; else bad "idempotent re-run (real data)" "before=$B after=$A"; fi
fi

echo
echo "RESULT: $PASSED passed, $FAILED failed"
[ $FAILED -eq 0 ]
