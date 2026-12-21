## What and why
<!-- One or two sentences. Link the decision (D-xx) or question (Q-xx) if there is one. -->

## Checklist
- [ ] `bash scripts/check.sh` passes (browser tests run if browser code changed)
- [ ] `python scripts/scan_personal.py` is clean; I read the diff for personal data
- [ ] Release files updated per `docs/RELEASE.md` (or this is a `chore:` with no version bump)
- [ ] Docs affected are updated: I handled the list from `python scripts/docs_check.py --reminders-only --base origin/BASE` (README, CLAUDE.md and nested files, ARCHITECTURE, DECISIONS, SECURITY, DEVELOPMENT) and the project tracker
- [ ] Verified by the user on their Mac (required before merging into `main`)

## Verified / NOT verified
<!-- Browser modules can only be verified by a live run. -->
