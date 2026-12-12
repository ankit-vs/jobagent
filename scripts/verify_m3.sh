#!/usr/bin/env bash
# Milestone M3 verification (profile, answers, question queue, form engine, Greenhouse dry run).
# Run from the repo root with the venv active.
#   bash scripts/verify_m3.sh          # offline: tests + a SCRATCH-home functional proof (synthetic data only)
#   bash scripts/verify_m3.sh --live   # also: your real profile check, offline coverage of your saved forms,
#                                      # and a DRY-RUN fill of real Greenhouse forms (never submits)
# Prints PASS/FAIL per step. Exit code 0 only if everything passed. A step that examined nothing FAILS.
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

echo "== M3 verification (real home: $REAL_HOME) =="

# 1. version
VER_OUT="$(agent --version 2>&1)"; FILE_VER="$(cat VERSION 2>/dev/null || true)"
if [ "$VER_OUT" = "jobagent $FILE_VER" ] && [[ "$FILE_VER" =~ ^0\.([4-9]|[1-9][0-9])\. ]]; then ok "agent CLI is M3 ($VER_OUT)"; else bad "agent CLI version" "got '$VER_OUT', VERSION file '$FILE_VER' (expected 0.4.x or later 0.x; run: pip install -e .)"; fi

# 2. migration to schema v7 on the real database, re-runnable
OUT="$(JOBAGENT_HOME="$REAL_HOME" agent init 2>&1)"; RC=$?
AGAIN="$(JOBAGENT_HOME="$REAL_HOME" agent init 2>&1)"
V="$(JOBAGENT_HOME="$REAL_HOME" agent status --json 2>/dev/null | jq_ schema_version)"
if [ $RC -eq 0 ] && [ "$V" = "7" ] && grep -q "already up to date" <<<"$AGAIN"; then
  ok "database at schema v7 (attempts table), init re-runnable"
else
  bad "migration" "rc=$RC schema=$V :: $OUT"
fi

# 3. doctor
OUT="$(agent doctor 2>&1)"; RC=$?
if [ $RC -eq 0 ]; then ok "agent doctor"; else bad "agent doctor" "$OUT"; fi

# 4. tests (unit + the M3 synthetic Greenhouse page in headless Chrome)
if "$PY" -c 'import pytest' 2>/dev/null; then
  OUT="$("$PY" -m pytest 2>&1)"; RC=$?
  if [ $RC -eq 0 ]; then ok "unit tests ($(tail -1 <<<"$OUT"))"; else bad "unit tests" "$(tail -20 <<<"$OUT")"; fi
  OUT="$(JOBAGENT_BROWSER_TESTS=1 "$PY" -m pytest tests/test_m3_browser.py tests/test_m3_apply_browser.py tests/test_scanner_browser.py 2>&1)"; RC=$?
  if [ $RC -eq 0 ] && ! grep -q "skipped" <<<"$(tail -1 <<<"$OUT")"; then ok "synthetic-page browser tests ($(tail -1 <<<"$OUT"))"; else bad "synthetic browser tests (all must run, none skipped)" "$(tail -20 <<<"$OUT")"; fi
else
  bad "pytest is not installed" "run: pip install -e '.[dev]'"
fi

# 5. functional proof on a SCRATCH home (your real data is not touched; all values are fake)
SCR="$(mktemp -d)"
export JOBAGENT_HOME="$SCR"
agent init >/dev/null 2>&1
"$PY" - "$SCR" <<'PYEOF'
import json, sys
from pathlib import Path
from jobagent.paths import get_paths
from jobagent.profile.models import Profile
from jobagent.profile.store import save_profile
scr = Path(sys.argv[1])
(scr / "cv.pdf").write_bytes(b"%PDF-1.4 fake")
p = Profile.model_validate({
    "identity": {"first_name": "Test", "last_name": "Person", "email": "test.person@example.com", "phone": "+91 98765 43210"},
    "residence": {"city": "Bengaluru", "region": "Karnataka", "country": "India"},
    "years_total": 8, "skill_years": {"python": 7},
    "authorized_countries": ["India"],
    "work_auth": {"India": {"willing_to_relocate": True}},
    "pay": {"India": {"currency": "INR", "expected": 4000000}},
    "resumes": [{"name": "main", "path": str(scr / "cv.pdf"), "default": True}],
})
save_profile(get_paths(), p)
def c(o, t, l, **k):
    return {"ord": o, "type": t, "label": l, "visible": True, **k}
form = {"controls": [
    c(0, "text", "First Name", required=True), c(1, "text", "Last Name", required=True),
    c(2, "email", "Email", required=True), c(3, "tel", "Phone", required=True),
    c(4, "file", "Resume/CV", required=True),
    c(5, "text", "How many years of Python experience do you have?", required=True),
    c(6, "select", "Are you legally authorized to work in India?", required=True, options=["Select...", "Yes", "No"]),
    c(7, "textarea", "Why do you want to work here?", required=True),
    c(8, "select", "Will you now or in the future require visa sponsorship?", required=True, options=["Select...", "Yes", "No"]),
], "buttons": ["Submit application"], "body_hint": ""}
(scr / "form.json").write_text(json.dumps(form))
(scr / "empty.json").write_text("{}")
PYEOF
OUT="$(agent profile check 2>&1)"; RC=$?
if [ $RC -eq 0 ] && grep -q "PROFILE OK" <<<"$OUT"; then ok "scratch profile passes 'profile check'"; else bad "profile check" "rc=$RC :: $OUT"; fi
MODE="$("$PY" -c 'import os,sys,stat;print(oct(stat.S_IMODE(os.stat(sys.argv[1]).st_mode))[2:])' "$SCR/profile.yaml")"
if [ "$MODE" = "600" ]; then ok "profile.yaml is private (mode 600)"; else bad "profile.yaml permissions" "mode=$MODE"; fi
OUT="$(agent profile show 2>&1)"
if ! grep -q "test.person@example.com" <<<"$OUT" && ! grep -q "98765" <<<"$OUT"; then ok "profile show masks email and phone"; else bad "profile show leaks values" "$OUT"; fi
OUT="$(agent form coverage "$SCR/form.json" --country India 2>&1)"; RC=$?
if [ $RC -eq 0 ] && grep -q "COVERAGE DONE: 1 form(s) examined" <<<"$OUT" && grep -q "would fill 8" <<<"$OUT" && grep -q "ask you 1" <<<"$OUT"; then ok "coverage: 8 fields fillable, the free-text question is asked, 1 form examined"; else bad "coverage on the scratch form" "rc=$RC :: $OUT"; fi
OUT="$(agent form coverage "$SCR/empty.json" 2>&1)"; RC=$?
if [ $RC -ne 0 ]; then ok "coverage FAILS when nothing was examined"; else bad "coverage must fail on an unusable file" "$OUT"; fi
OUT="$(agent form coverage "$SCR/form.json" --country Japan 2>&1)"; RC=$?
if [ $RC -eq 0 ] && grep -q "would fill 7" <<<"$OUT"; then ok "coverage for a job in another country: the India-only question is asked, sponsorship answered (not listed = needs sponsorship)"; else bad "coverage for a non-listed country" "rc=$RC :: $OUT"; fi
OUT="$(agent profile authorized set India, Germany 2>&1)"; RC=$?
OUT2="$(agent profile authorized set Atlantis 2>&1)"; RC2=$?
OUT3="$(agent profile authorized 2>&1)"
if [ $RC -eq 0 ] && [ $RC2 -ne 0 ] && grep -q "India, Germany" <<<"$OUT3"; then ok "authorised countries: set works, an unknown country is rejected and nothing changes"; else bad "authorised countries" "$RC $RC2 :: $OUT3"; fi
"$PY" - <<'PYEOF'
from jobagent.engine.values import JobContext
j = JobContext.from_job({"location": "San Francisco, New York, London", "country": "United Kingdom"})
assert j.all_countries == ("United States", "United Kingdom"), j.all_countries
k = JobContext.from_job({"location": "Bengaluru, Karnataka, India", "country": "India"})
assert k.all_countries == ("India",), k.all_countries
print("multi-country ok")
PYEOF
if [ $? -eq 0 ]; then ok "a job located in several countries is detected (answers will be asked, not guessed)"; else bad "multi-country detection" ""; fi
"$PY" - <<'PYEOF'
from jobagent.engine.similar import anchors, similarity
a, b = "What excites you most about working for AssemblyAI?", "What excites you the most about working for AssemblyAI?"
c = "What excites you the most about working for Acme?"
assert similarity(a, b) >= 0.9 and anchors(a) == anchors(b) and anchors(a) != anchors(c)
print("similarity ok")
PYEOF
if [ $? -eq 0 ]; then ok "question matching: near-identical wording matches, a different company or number does not"; else bad "question matching" ""; fi
OUT="$(agent answers set not.an.intent x 2>&1)"; RC=$?
OUT2="$(agent profile resumes remove ghost 2>&1)"; RC2=$?
OUT3="$(agent answers remove ghost 2>&1)"; RC3=$?
if [ $RC -ne 0 ] && [ $RC2 -ne 0 ] && [ $RC3 -ne 0 ]; then ok "unknown names are rejected (answers set / remove, resumes remove)"; else bad "unknown names must be rejected" "$RC $RC2 $RC3"; fi
OUT="$(agent answers set referral.source LinkedIn 2>&1)"; RC=$?
OUT2="$(agent answers show 2>&1)"
if [ $RC -eq 0 ] && grep -q "referral.source" <<<"$OUT2"; then ok "answers set/show"; else bad "answers set/show" "$OUT :: $OUT2"; fi
"$PY" - <<'PYEOF'
from jobagent import db, repo
from jobagent.paths import get_paths
c = db.connect(get_paths().db_file)
n = db.add_job(c, "9001", title="Senior AI Engineer", company="Acme", location="Bengaluru, India")
for _ in range(2):  # the same question twice: must stay ONE open question
    repo.queue_question(c, n, "boards.greenhouse.io", "Why do you want to work here?", "textarea", [], True, None, "no verified answer")
PYEOF
OUT="$(agent review --questions 2>&1)"
if grep -q "QUESTIONS: 1 waiting" <<<"$OUT"; then ok "question queue holds one open question after a repeat (idempotent)"; else bad "question queue" "$OUT"; fi
OUT="$(agent review --answer 424242 2>&1)"; RC=$?
if [ $RC -ne 0 ]; then ok "unknown question id is rejected"; else bad "unknown question id" "$OUT"; fi
OUT="$(printf 'Because of the agentic work\n' | agent review --answer 1 2>&1)"; RC=$?
OUT2="$(agent review --questions 2>&1)"
if [ $RC -eq 0 ] && grep -q "none waiting" <<<"$OUT2"; then ok "answering a question saves it and closes it"; else bad "review --answer" "$OUT :: $OUT2"; fi
HELP="$(agent form fill --help 2>&1)"
if grep -q -- "--ask" <<<"$HELP" && grep -q -- "--learn" <<<"$HELP"; then ok "form fill offers --ask (answer in the terminal) and --learn (remember what you typed in Chrome)"; else bad "form fill --ask/--learn missing" "$HELP"; fi
if grep -q -- "--ai" <<<"$HELP" && grep -q -- "--show-prompt" <<<"$HELP"; then ok "form fill offers --ai (LLM-drafted answers you approve) and --show-prompt"; else bad "form fill --ai missing" "$HELP"; fi
PH="$(agent profile --help 2>&1)"
if grep -q "projects" <<<"$PH" && grep -q "resume-text" <<<"$PH" && grep -q "questions" <<<"$PH"; then ok "agent profile has projects, resume-text and questions"; else bad "profile projects/resume-text/questions missing" "$PH"; fi
OUT="$(agent profile projects list 2>&1)"; RC=$?
if [ $RC -eq 0 ]; then ok "agent profile projects list runs"; else bad "profile projects list" "$OUT"; fi
OUT="$(agent profile skip-questions list 2>&1)"; RC=$?
OUT2="$(agent profile skip-questions remove no.such.question 2>&1)"; RC2=$?
if [ $RC -eq 0 ] && grep -q "question text" <<<"$OUT" && grep -q "built-in" <<<"$OUT" && [ $RC2 -ne 0 ]; then ok "skip-questions: headed list; an unknown name is rejected"; else bad "skip-questions list/remove" "$RC $RC2 :: $OUT :: $OUT2"; fi
OUT="$(agent answers show 2>&1)"
if grep -q "question" <<<"$OUT" && grep -q "answer (start)" <<<"$OUT" && grep -q "referral.source" <<<"$OUT"; then ok "answers show is a headed table"; else bad "answers show has no table headers" "$OUT"; fi
OUT="$(agent answers show --full 2>&1)"
if grep -q "referral.source" <<<"$OUT" && grep -q "last confirmed" <<<"$OUT"; then ok "answers show --full prints one readable card per answer"; else bad "answers show --full" "$OUT"; fi
AH="$(agent --help 2>&1)"
if grep -q "apply" <<<"$AH" && grep -q "applications" <<<"$AH" && grep -q "linkedin-confirm" <<<"$AH"; then ok "agent apply / applications / linkedin-confirm exist"; else bad "apply commands missing" "$AH"; fi
OUT="$(agent applications 2>&1)"; RC=$?
if [ $RC -eq 0 ] && grep -q "none yet" <<<"$OUT"; then ok "agent applications on a fresh home: none yet"; else bad "agent applications" "rc=$RC :: $OUT"; fi
OUT="$(agent apply 2>&1)"; RC=$?
OUT2="$(agent apply --job-id 424242 2>&1)"; RC2=$?
if [ $RC -ne 0 ] && [ $RC2 -ne 0 ] && grep -q "Nothing was run" <<<"$OUT2"; then ok "agent apply refuses to start without a job, and for an unknown job id"; else bad "agent apply must refuse" "$RC $RC2 :: $OUT :: $OUT2"; fi
rm -rf "$SCR"
export JOBAGENT_HOME="$REAL_HOME"

if [ $LIVE -eq 1 ]; then
  echo "-- live checks (your real profile and saved jobs; the dry run types into forms but NEVER submits) --"
  OUT="$(agent profile check 2>&1)"; RC=$?
  echo "$OUT" | sed 's/^/        /'
  if [ $RC -eq 0 ]; then ok "your profile is complete"; else bad "your profile is incomplete" "run: agent profile"; fi
  if grep -q "may work without sponsorship" <<<"$OUT"; then note "authorised countries not set yet: run  agent profile authorized set COUNTRY, COUNTRY  (until then sponsorship questions are asked)"; fi
  OUT="$(agent form coverage 2>&1)"; RC=$?
  echo "$OUT" | tail -25 | sed 's/^/        /'
  if [ $RC -eq 0 ]; then ok "coverage on your saved real forms"; else bad "coverage on real forms" "no snapshots? run: agent snapshot form --limit 5"; fi
  B="$(agent jobs --stats --json | jq_ states)"
  OUT="$(agent form fill --ats greenhouse --limit 5 --slow 2>&1)"; RC=$?
  echo "$OUT" | tail -60 | sed 's/^/        /'
  A="$(agent jobs --stats --json | jq_ states)"
  if [ $RC -eq 0 ] && grep -q "FORM FILL DONE: [1-9]" <<<"$OUT"; then ok "dry-run fill processed real Greenhouse forms"; else bad "dry-run fill" "rc=$RC. Send the output, the run's forms/fill-*.txt and the full-page screenshots"; fi
  if ! grep -q "PLAN PROBLEM" <<<"$OUT" && grep -q "filled & verified [1-9]" <<<"$OUT"; then ok "the fill typed fields and read them back (verified), no plan problem"; else bad "the fill did not verify any field, or a PLAN PROBLEM blocked it" "look at the PLAN PROBLEM / summary lines above and the screenshots"; fi
  if [ "$B" = "$A" ]; then ok "the dry run changed no job state: $A"; else bad "job states changed" "before=$B after=$A"; fi
  Q1="$(agent review --questions 2>&1 | grep -m1 -E '^QUESTIONS')"
  OUT="$(agent form fill --ats greenhouse --limit 5 --slow 2>&1)"; RC=$?
  Q2="$(agent review --questions 2>&1 | grep -m1 -E '^QUESTIONS')"
  if [ $RC -eq 0 ] && [ "$Q1" = "$Q2" ]; then ok "re-run: question queue unchanged ($Q2)"; else bad "re-run changed the question queue or failed" "rc=$RC before='$Q1' after='$Q2' :: $(echo "$OUT" | tail -12)"; fi
  OUT="$(agent applications 2>&1)"; RC=$?
  if [ $RC -eq 0 ]; then ok "agent applications runs on your real database"; else bad "agent applications" "$OUT"; fi
fi

echo
echo "RESULT: $PASSED passed, $FAILED failed"
[ $FAILED -eq 0 ]
