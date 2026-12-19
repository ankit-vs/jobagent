# Release checklist

Every version is a commit on the milestone branch, message `vX.Y.Z: type: summary` (type: feat, fix,
refactor, test). Commits that do not change behaviour or version (docs, CI, tooling) are
`chore: summary`. `main` only receives versions the user has verified on their Mac, through a pull
request with the `check` status green (merge commit, never squash); then the merge is tagged
`vX.Y.Z` and a GitHub Release is created from the tag with `UPDATE_NOTES.md` as its body.

## Branches
| Branch | For | Starts from |
|---|---|---|
| `mN-name` | a milestone (many versions) | `main` |
| `feat/...`, `fix/...` | a feature or fix outside a milestone | `main` |
| `chore/...` | docs, CI, tooling (no version bump) | the branch it depends on |

Fetch the branch explicitly before pushing (`git fetch origin +refs/heads/BR:refs/remotes/origin/BR`):
two chats may push to one branch. Fast-forward or rebase; never force-push.

## Every version
| File | Update |
|---|---|
| `VERSION`, `src/jobagent/__init__.py` | same new number (`tests/test_version.py` checks this) |
| `CHANGELOG.md` | new entry at the top (current milestone only) |
| `UPDATE_NOTES.md` | replace it with the sections below |
| `tests/` | a test for each fix or feature |
| `scripts/verify_<milestone>.sh` | covers the change; accepts the new version number |

## When affected
| File | When |
|---|---|
| `README.md` | status, commands or setup change |
| `CLAUDE.md` | layout, rules, commands or workflow change |
| `docs/ARCHITECTURE.md` | new module or extension point |
| `docs/DECISIONS.md` | a new design decision (new D-xx); the only decision record |
| `docs/STANDARDS.md` | a coding or design standard changes |
| `docs/SCHEMA.md` | regenerate with `python scripts/gen_schema_doc.py` after a migration, state, command or model change (a test enforces it) |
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

## Closing a milestone
Move that milestone's entries from `CHANGELOG.md` to `docs/changelog/mN.md`, fold the as-built notes
into the spec (project `plan/01`), then run `/review audit` before starting the next milestone.

## Review
Before asking the user to verify: `/review` in the development chat. For an independent review:
`/review-pr N` in a separate chat, the user edits the comments, then `/address-review N` in the
development chat. Branch protection on `main` requires every conversation to be resolved and the `check` and
`security` statuses to pass before merging (a ruleset protects `v*` tags). Both commands go through
`scripts/pr_guard.py`, which shows only trusted accounts' review text, refuses forks and other authors
(static review only) and posts COMMENT reviews that carry the marker and pass the personal-data scan.

### The two reviews
| | `/review-pr N` (separate chat) | `review.yml` (GitHub Action) |
|---|---|---|
| Runs | When you ask | Once, when a PR is opened or reopened |
| Who posts | Your account (`Independent review by Claude (/review-pr)`) | The Claude Code app, one comment |
| Tools | Shell, `check.sh`, bandit, pip-audit, web lookups | Read, grep and `git diff`/`git log` only: no web, no tests |
| Library and version currency | Looked up on the web | Not checked (it lists the dependencies for a local review) |
| Trusted by `/address-review` | Yes (your account) | No (advice only) |
| Cost | Your Claude usage | Your token, per run |

Both apply `.claude/agents/reviewer.md`. The action skips itself, and still ends green, when
`review.yml` is missing from or differs from the copy on the default branch (`main`): a green review
job does not prove a review ran, so look for the comment.

## CI
`.github/workflows/check.yml` (jobs `check` and `security`) runs on every pull request, and on pushes to
`main` and milestone branches. Pushes to `chore/`, `feat/` and `fix/` branches are not run twice: their
pull request run is the check.

## Automatic review (optional)
`.github/workflows/review.yml` has the Claude Code GitHub app post a static review when a PR is opened.
Setup once: repo Settings, Secrets and variables, Actions, add `CLAUDE_CODE_OAUTH_TOKEN` (made with
`claude setup-token` on your Mac; or switch the workflow to `anthropic_api_key`). Not a required check. It skips draft PRs and runs on `opened` and `ready_for_review` only, so it does
not re-review pushes (to re-review: close and reopen the PR, or run `/review-pr N`). It runs the workflow
file of the PR's own head, so add collaborators only deliberately.
The bot's comments are advice, not input for `/address-review` (which acts only on the owner's account,
and a bot account is deliberately not trusted: its text could be influenced by the PR). To adopt a
finding, tell the development chat which ones to fix, or re-post them with `/review-pr N`.
Whether it uses our `reviewer` agent is unverified: look at its first review.

## Before pushing
Run `bash scripts/check.sh` (add `JOBAGENT_BROWSER_TESTS=1` when browser code changed) and
`python scripts/scan_personal.py`. Review the diff for personal data: this repo is public. Run
`/review` for a diff review. Tell the user which files were updated and which needed no change.
