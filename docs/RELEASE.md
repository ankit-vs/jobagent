# Release checklist

Every version is a commit on the milestone branch, message `vX.Y.Z: summary`. `main` only receives
versions the user has verified on their Mac, then the merge is tagged `vX.Y.Z`.

## Every version
| File | Update |
|---|---|
| `VERSION`, `src/jobagent/__init__.py` | same new number (`tests/test_version.py` checks this) |
| `CHANGELOG.md` | new entry at the top |
| `UPDATE_NOTES.md` | replace it with the sections below |
| `tests/` | a test for each fix or feature |
| `scripts/verify_<milestone>.sh` | covers the change; accepts the new version number |

## When affected
| File | When |
|---|---|
| `README.md` | status, commands or setup change |
| `CLAUDE.md` | layout, rules, commands or workflow change |
| `docs/ARCHITECTURE.md` | new module or extension point |
| `docs/DECISIONS.md` | a new design decision (new D-xx) |
| `*.example.*` | config or profile schema change (add a migration that keeps data) |
| `pyproject.toml` | dependency change |
| `.gitignore` | new local or personal file type |

## `UPDATE_NOTES.md` sections
1. Title: milestone, version, one-line summary
2. Builds on: previous version and the update commands (`git pull`, `pip install -e .`, `agent init`)
3. What changed and why
4. Files: added, modified, deleted
5. Dependencies, config, database migration
6. Verification: commands, expected output, what to send back
7. Verified here / NOT verified (browser modules can only be verified live)
8. Known limitations

## Before pushing
Run `bash scripts/check.sh` (add `JOBAGENT_BROWSER_TESTS=1` when browser code changed). Review the
diff for personal data: this repo is public.
