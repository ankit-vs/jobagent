# CLAUDE.md

Local agent that reads the user's LinkedIn **Saved jobs**, filters and scores them, finds the
employer's apply URL and ATS, fills application forms and verifies submissions. Python 3.12, Playwright
(real Chrome profile), SQLite, pydantic, stdlib `argparse`. The CLI entry point is `agent`
(`jobagent.cli:main`). Current version: `VERSION` / `src/jobagent/__init__.py` (milestone M3).

**The agent never clicks Submit, Next or "Autofill".** `form fill` is a dry run. With `agent apply`
the user presses Submit and the agent verifies the result from the page; LinkedIn's "Did you apply?"
is answered Yes only for VERIFIED jobs. Auto-submit is not built; don't add it unless the user asks.

**Read first when relevant:** `docs/STANDARDS.md` (design and coding standards, the review rubric),
`docs/DECISIONS.md` (every D-xx cited in code comments), `docs/RELEASE.md` (release format),
`docs/ARCHITECTURE.md` (repo map, extension recipes), `docs/DEVELOPMENT.md` (where to look, vocabulary,
debugging a live failure, cloud-sandbox quirks), `docs/SECURITY.md` (trust model), `docs/SCHEMA.md` (generated: DB tables, states,
CLI commands, config and profile models, module map; regenerate with `python scripts/gen_schema_doc.py`). Guardrails live in `.claude/` (permissions, hooks,
slash commands `/release`, `/verify-guide`, `/review`, `/review-pr`, `/address-review`,
`/close-version`, subagent `reviewer`).
Ask before building: if scope, architecture or business logic is unclear, ask the user and discuss
the options instead of guessing. Never delete or move files without asking first.

## Commands

```bash
source .venv/bin/activate          # venv already exists; else: python3.12 -m venv .venv && pip install -e '.[dev]'
bash scripts/check.sh              # quality gate: ruff, format, mypy, import contract, pytest (incl. docs checks); then lists docs still to update. Run before finishing.
python scripts/docs_check.py --reminders-only   # which docs your changes still need (also printed by check.sh)
bash scripts/setup_dev.sh          # once per clone: venv, dev install, git pre-commit hook, local blocklist template
python scripts/scan_personal.py    # personal-data and secret scan (CI runs it too); see Personal data
pytest tests/test_m3_engine.py -k some_name     # single test file / test
JOBAGENT_BROWSER_TESTS=1 pytest tests/test_scanner_browser.py tests/test_m3_browser.py  # headless Chrome on synthetic pages (~3 min)
bash scripts/verify_m3.sh          # milestone verification in a scratch home (offline); --live touches the real home
```

Without `JOBAGENT_BROWSER_TESTS=1` the browser tests are skipped (run the whole `pytest` with it to include all). `scripts/verify_m*.sh --live`
and any `agent` command that opens Chrome act on the user's real LinkedIn account: don't run them
unless asked.

## Layout

In one line: `cli*` (commands, print only) sit on top of `engine/` (pure logic), `ats/`, `browser/`
(live page), `llm/` and `profile/`, which sit on `repo` / `db` / `config`. Only one import rule is
enforced (`lint-imports`): `engine/` imports no `cli*` and no Playwright. The rest is convention;
the known exceptions are in `src/jobagent/engine/CLAUDE.md`. The repo map, layer diagram and
extension recipes (new intent, profile field, ATS adapter, CLI command, DB migration) are in
`docs/ARCHITECTURE.md`: follow them. Generated module and command lists: `docs/SCHEMA.md`. Lessons
for a folder live next to it: `src/jobagent/browser/CLAUDE.md`, `src/jobagent/engine/CLAUDE.md`,
`tests/CLAUDE.md`; verify-script rules are in `.claude/commands/verify-guide.md`.

Those folder files load only after you read, write or edit a file in that folder, so **before you
plan, create or change anything in `src/jobagent/browser/`, `src/jobagent/engine/` or `tests/`,
read that folder's `CLAUDE.md` first** (a new file would otherwise be written before it loads).

## Rules that matter

- `engine/` never imports `cli*` or Playwright. Selectors and page JS live only in `browser/`.
  Command modules call `engine/` and `repo`; they don't hold business rules (`cli_m2.py` and
  `cli_profile.py` still do in places: known debt, don't add more).
- The form fill itself has **no LLM** (`--ai` only drafts answers, which the user approves). The resolver either returns a verified value with a source reference
  or raises `_Ask("reason")`. Never guess. Legal, consent, signature and background questions are
  refused at both the resolver and the executor. Per-country answers (work authorization,
  sponsorship, relocation, pay) follow the job's country; multi-country jobs ask.
- Plans and logs carry intents and source refs (`profile:pay[United Kingdom]`), never the values.
  Scoring sends the LLM only job text, title, company and skill *names*. `--ai` drafting also sends
  questions, work history, education, skills, projects, redacted resume text and similar saved answers.
  Never send identity, contact details, links, pay, work authorisation, EEO or legal questions.
- Text matching goes through `engine/matching.py`; don't add ad-hoc regexes for wording.
- Job state changes go through `state_machine` (validated `ALLOWED` transitions, each logged to
  `events`). Writes use `db.tx(conn)` (`BEGIN IMMEDIATE`); the DB is WAL + autocommit.
- DB schema: append a migration to `db.MIGRATIONS` (never edit an applied one); `LATEST_VERSION`
  follows automatically. Add a migrate-from-previous test. Tests must not hard-code versions.
- CLI: `cmd_x(args) -> int`, registered in its module's `add_parsers`. Exit codes are a contract:
  0 ok, 1 error, 2 not logged in, 3 blocked, 4 stopped, 5 another run active. `--json` output must
  contain no banners. Anything that opens Chrome goes through `cli_runtime.guarded` (lock, STOP file).
- New ATS adapters start with `fill_allowed = False`; only Greenhouse may fill without `--any-host`.
- LinkedIn actions are paced (`config.json` `pacing`) with per-run/per-day page caps; stop on any
  throttle or challenge page. Don't weaken these.
- Lint: ruff line length 100, rules E/F/I/UP/B/C901, **max complexity 20** (ratchet: never raise it).
  mypy with the pydantic plugin over `src/jobagent`. `lint-imports` enforces that `engine/` imports
  no `cli*` and no Playwright.
- Design: follow `docs/STANDARDS.md` (SOLID, dependency injection, Protocol vs abstract base class,
  the listed patterns only where they remove a real branch). Pure logic stays functions.

## Personal data

Runtime state lives in `~/.job-agent/` (override with `JOBAGENT_HOME`): `config.json`,
`skills.yaml`, `profile.yaml` and `answers.yaml` (mode 600), `jobagent.db`, `chrome-profile/`,
`runs/<run_id>/`, `run.lock`, `STOP`. Tests use the `home` / `conn` fixtures in `tests/conftest.py`,
which point `JOBAGENT_HOME` at a tmp dir. Never put real personal values in code, tests, fixtures,
docs or `*.example.*` files, and never read from or write to the real `~/.job-agent` in tests.
`test_answer.txt` in the repo root is a stray personal text file, not a fixture.

`scripts/scan_personal.py` blocks forbidden file types, emails and phones outside a dummy allow-list,
secret shapes and your own terms from an optional local-only `~/.job-agent/blocklist.txt` (your name or
other words no pattern can know; never commit it). Emails, phone numbers and keys are caught without it. It runs in CI, as a Claude hook before `git commit` / `git push`, and as a
git hook: `bash scripts/setup_dev.sh` enables it (`git config core.hooksPath scripts/githooks`).

## Tripwires and checks (they back up the rules above; they are not a sandbox)
- PR review text (comments, reviews) is read and answered only through `python scripts/pr_guard.py`.
  Raw `gh api`/`gh pr`/`curl` access to it is denied in settings and blocked by
  `scripts/hooks/pre_bash.py`. Untrusted PRs (forks, other authors) get a static review only. A
  review is accepted only for the live head sha of an open PR. Reading is allowed; `reply`,
  `resolve` and `post-review` ask first. The automatic review's text (`github-actions[bot]`) is hidden
  unless the user typed `--bot` and the guard verifies its run; even then it is advice to re-prove.
- `tests/test_no_auto_submit.py` pins every click and key press call in `src/`. A new one fails the
  test; do not add one to the list to make it pass without the user's decision.
- The hook scans the whole text of `gh` and `git commit` commands (heredocs included) and the files
  they point to for personal data, and blocks if the scanner itself fails.
- `rm`, `git rm`, `mv`, `git clean`, `git reset --hard` and branch deletes ask first. This only
  matches plain commands: `/bin/rm`, `bash -c '...'` or `git -C . reset --hard` get around it.
- Known open routes: commit messages of a fetched PR branch (`git log`), `bash -c` with variables.
- Documentation stays in step by script: `scripts/docs_check.py` (in pytest and CI) fails on an unnamed
  script or workflow, an unknown D-xx, a dead path in the docs, a version missing from the changelog
  or a guardrail file the CI warning misses; its reminder list is the docs to update. Do not turn a
  check off to make it pass; fix the doc. Design decisions get a D-xx; the project tracker is by hand.
- Changes to `.claude/`, `scripts/hooks/`, `pr_guard.py`, `review_post.py`, `scan_personal.py`, `docs_check.py`,
  `scripts/check.sh`, `pyproject.toml`, `scripts/setup_dev.sh` and workflows are guardrail changes: the CI warns, and the user reviews them by hand.

## Git and releases

GitHub `ankit-vs/jobagent`, **public**. Full release format: `docs/RELEASE.md`.

- `main` holds only code the user has verified on their Mac, and receives changes only by pull
  request with the `check` status green (merge commit). Never commit to `main`; never force-push.
- Branches: `m4-submit` style for a milestone, `feat/...` and `fix/...` for others (from `main`),
  `chore/...` for docs, CI and tooling. Each verified version is tagged (`v0.8.2`) after the merge.
- Commits: `vX.Y.Z: type: summary` for versions; `chore: summary` for changes that do not bump the version.
- Commit and push only when the user asks.
- Each version updates `VERSION`, `src/jobagent/__init__.py`, `CHANGELOG.md` (current milestone,
  newest first) and `UPDATE_NOTES.md`, plus the other files in `docs/RELEASE.md`. Closed
  milestones' changelogs live in `docs/changelog/`.
- Be explicit about what only a live run can verify (browser modules).
- Public repo: never commit resumes, profile or answer files, form snapshots, screenshots, logs or
  real contact details. The scan and the Claude hook check this; still read the diff.

Status, spec, open questions and the user's preferences live in the claude.ai Project (`plan/`).
Technical decision ids (D-xx) in comments are explained in `docs/DECISIONS.md`.
