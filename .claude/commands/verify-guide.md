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
