---
description: Prepare a version commit following docs/RELEASE.md (no commit or push without being asked)
argument-hint: <new version, e.g. 0.9.6>
---
Prepare version $ARGUMENTS on the current milestone branch.

1. Read `docs/RELEASE.md`. If scope, architecture or business-logic choices are unclear, stop and
   ask the user before building; do not guess.
2. Update, in this order: `VERSION` and `src/jobagent/__init__.py` (same number), the top entry of
   `CHANGELOG.md`, `UPDATE_NOTES.md` (all sections), tests for each fix or feature, and
   `scripts/verify_<milestone>.sh`. Then each "when affected" file in RELEASE.md that applies.
3. Run `python scripts/docs_check.py --reminders-only --base origin/main` and handle each line (update
   the doc, or say why it needs no change). Then run `bash scripts/check.sh` (add `JOBAGENT_BROWSER_TESTS=1 pytest` if browser code changed) and
   `python scripts/scan_personal.py`.
4. Report which files were updated and which needed no change, and what was and was NOT verified.
5. Do not commit or push. Wait for the user to ask. Commit message: `v$ARGUMENTS: type: summary`.
