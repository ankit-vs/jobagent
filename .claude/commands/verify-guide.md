---
description: Write the numbered Mac verification runbook for the current version
---
Write the verification guide for the current version (read `VERSION`, `UPDATE_NOTES.md` and
`scripts/verify_*.sh`). Numbered steps for the user's Mac: `git pull` the branch, activate the
venv, `pip install -e '.[dev]'`, `agent --version`, `agent doctor`, then each command that covers
the change, with expected output and a clear PASS or FAIL signal. Include a re-run check proving
state persists and nothing is duplicated, and a dry run before any live submission. End with what to
send back on failure: command, full output, last 50 lines of the latest `run.log`, and a
screenshot for browser issues. Say what only a live run can verify. Keep it short.

Rules for runbooks and verify scripts:
- A `scripts/verify_*.sh` step must FAIL when it examined nothing: assert an outcome (fields
  verified > 0, no PLAN PROBLEM), not just "the command exited 0".
- A live check needs an open job (closed postings end SKIPPED_FILTER): tell the user to have a fresh
  link ready (`agent add-job`).
- The user's shell is zsh: quote URLs containing `?` or `#`, and always write `agent apply` (a bare
  `apply` is a macOS command).
