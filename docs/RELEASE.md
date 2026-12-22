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
| `CLAUDE.md` | rules, commands or workflow change (layout and modules: `docs/ARCHITECTURE.md`; folder lessons: the nested `CLAUDE.md` files) |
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
| Runs | When you ask | Once, when a PR is opened, reopened or marked ready |
| Who posts | Your account, `Independent review by Claude (/review-pr)` | `github-actions[bot]`, `Independent review by Claude (action)`, via `scripts/review_post.py` |
| Output | One review: summary and inline comments | One review: summary and inline comments |
| Reads | Whole checkout, shell | Whole checkout (read, grep, glob) and the PR diff in `.review/` |
| Runs tools | `check.sh`, bandit, pip-audit, `pip list --outdated` | None (CI `check` already runs them) |
| Web | Any page | Search, and fetch from a fixed list of reference sites |
| Library and version currency | Looked up on the web | Looked up on the web (PyPI, OSV, release notes) |
| Used by `/address-review` | Always (your account, and you edit it first) | Only with `--bot`, and only after `pr_guard.py` verifies the run (advice, re-proved in the code) |
| Cost | Your Claude usage | Your token, per run (max 40 turns, 30 minutes) |

Both apply `.claude/review-rubric.md`; the action reads the copy on the PR's base branch, so a PR
cannot weaken the rules it is reviewed by. Pushing a new commit does not re-review: add the label `review`
to the PR (the workflow takes it off again when it is done; create the label once), close and reopen
the PR, or run `/review-pr N`.

## CI
`.github/workflows/check.yml` (jobs `check` and `security`) runs on every pull request, and on pushes to
`main` and milestone branches. Pushes to `chore/`, `feat/` and `fix/` branches are not run twice: their
pull request run is the check.

## Automatic review (optional)
`.github/workflows/review.yml` (set up once: repo Settings, Secrets and variables, Actions, add
`CLAUDE_CODE_OAUTH_TOKEN`, made with `claude setup-token` on your Mac; better a dedicated API key with
a spend limit as `anthropic_api_key`). Not a required check: a skipped run is green. Two jobs:
- **review** holds the Claude token and can only read: no shell, no file writes, no GitHub write token.
  It may search the web and fetch pages from the reference sites listed in the workflow. Its only
  output is one JSON object that matches a schema.
- **post** holds no Claude token. `scripts/review_post.py` (from the base commit) validates the JSON,
  removes images, HTML, links to other hosts, suggestion blocks and mentions, refuses text that holds
  a secret or personal data, and posts ONE review with event COMMENT.

Why web access is acceptable here: the PR text and the fetched pages are untrusted, so a hijacked
review can at worst produce a wrong or empty review. It has no tool to write, run or send anything
except fetches to the listed sites, and every word it outputs is checked before it is public.
Residual risks: a wrong review (read it as advice), spent tokens, and the Claude token itself if the
model could read it (denied paths, the action's environment scrub, and a revocable key limit this).
Keep it that way: tests/test_review_workflow.py fails if a tool, permission, domain or unpinned
action is added. Add a network egress allowlist (a hardened runner) if you want a second layer.

Gaps: the action skips itself, and still ends green, when `review.yml` is missing from or differs
from the copy on the default branch (`main`) and the OIDC path is used; this workflow passes its own
read-only `github_token`, which avoids that check (it ran on PRs whose base was not `main`). The action
posts nothing by itself: if no review comment appears, open the run's log. The bot's review is advice. By default `/address-review` ignores it,
because the text is model output that the PR or a fetched page could have shaped. `/address-review N
--bot` admits it only when `pr_guard.py` verifies it: author `github-actions[bot]`, the marker, a last
line `Review run: ID on head SHA` (written by `review_post.py`, never by the model), that SHA is the
PR's live head, the run is a finished successful `review.yml` pull_request run of this repo on that
commit, and `review.yml` is identical on the PR and its base branch. That proves where the text came
from, not that it is harmless, so each finding is re-proved in the code and requests inside it are
ignored. Limits: anyone who can push a workflow to this repo can post as the bot (write access is
already trusted), and a PR that changes `review.yml` gets no verified bot review.

## Before pushing
Run `bash scripts/check.sh` (add `JOBAGENT_BROWSER_TESTS=1` when browser code changed) and
`python scripts/scan_personal.py`. Review the diff for personal data: this repo is public. Run
`/review` for a diff review. Run `python scripts/docs_check.py --reminders-only --base origin/main`
and handle each line. Tell the user which files were updated and which needed no change.
