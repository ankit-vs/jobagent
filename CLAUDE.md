# CLAUDE.md

Local agent that reads the user's LinkedIn **Saved jobs**, filters and scores them, finds the
employer's apply URL and ATS, and dry-runs filling application forms. Python 3.12, Playwright
(real Chrome profile), SQLite, pydantic, stdlib `argparse`. The CLI entry point is `agent`
(`jobagent.cli:main`). Current version: `VERSION` / `src/jobagent/__init__.py` (0.6.2, milestone M3).

**Nothing is ever submitted.** Form fill is a dry run: the executor never clicks Submit, Next or
"Autofill". Keep it that way unless the user explicitly starts the submit milestone.

## Commands

```bash
source .venv/bin/activate          # venv already exists; else: python3.12 -m venv .venv && pip install -e '.[dev]'
bash scripts/check.sh              # quality gate: ruff check, ruff format --check, mypy, pytest. Run before finishing.
pytest tests/test_m3_engine.py -k some_name     # single test file / test
JOBAGENT_BROWSER_TESTS=1 pytest tests/test_scanner_browser.py tests/test_m3_browser.py  # headless Chrome on synthetic pages (~3 min)
bash scripts/verify_m3.sh          # milestone verification in a scratch home (offline); --live touches the real home
```

Without `JOBAGENT_BROWSER_TESTS=1` the 42 browser tests are skipped. `scripts/verify_m*.sh --live`
and any `agent` command that opens Chrome act on the user's real LinkedIn account: don't run them
unless asked.

## Layout (dependencies point downward only)

```
cli.py                      argparse parser + main only
cli_admin / cli_linkedin / cli_m2 / cli_form / cli_profile / cli_setup   commands: parse args, print
cli_runtime (exit codes, _guarded, limits)  cli_common (connect_ready)  prompts  engine/render
engine/    pure logic on snapshot dicts: analyzer, scoring, skills, locations, seniority, jd_analysis,
           detect (ATS), form pipeline: fields -> rules -> values (Resolver) -> plan -> executor -> ufe
ats/       Adapter base + greenhouse (where the form is, how to open it, fill_allowed)
browser/   everything touching a live page: session, pacing, budget, saved_jobs, job_page,
           apply_nav, form_extract/form_snapshot, selectors (+ embedded page JavaScript)
llm/       optional Gemini/Mistral fit scoring; API key in macOS Keychain (or env JOBAGENT_LLM_API_KEY)
profile/   pydantic models (extra=forbid) + stores for profile.yaml / answers.yaml
repo.py db.py state_machine.py config.py paths.py runctx.py lock.py   persistence, config, run lifecycle
```

`docs/ARCHITECTURE.md` has step-by-step recipes for: new intent, profile field, ATS adapter, CLI
command, DB migration. Follow them.

## Rules that matter

- `engine/` never imports `cli*` or Playwright. Selectors and page JS live only in `browser/`.
  Command modules call `engine/` and `repo`; they don't hold business rules (`cli_m2.py` and
  `cli_profile.py` still do in places: known debt, don't add more).
- Form engine has **no LLM**. The resolver either returns a verified value with a source reference
  or raises `_Ask("reason")`. Never guess. Legal, consent, signature and background questions are
  refused at both the resolver and the executor. Per-country answers (work authorization,
  sponsorship, relocation, pay) follow the job's country; multi-country jobs ask.
- Plans and logs carry intents and source refs (`profile:pay[United Kingdom]`), never the values.
  The LLM only receives job text, title, company and skill *names*, never contact details.
- Job state changes go through `state_machine` (validated `ALLOWED` transitions, each logged to
  `events`). Writes use `db.tx(conn)` (`BEGIN IMMEDIATE`); the DB is WAL + autocommit.
- DB schema: append a migration to `db.MIGRATIONS` (never edit an applied one); `LATEST_VERSION`
  follows automatically. Add a migrate-from-previous test. Tests must not hard-code versions.
- CLI: `cmd_x(args) -> int`, registered in its module's `add_parsers`. Exit codes are a contract:
  0 ok, 1 error, 2 not logged in, 3 blocked, 4 stopped, 5 another run active. `--json` output must
  contain no banners. Anything that opens Chrome goes through `cli_runtime._guarded` (lock, STOP file).
- New ATS adapters start with `fill_allowed = False`; only Greenhouse may fill without `--any-host`.
- LinkedIn actions are paced (`config.json` `pacing`) with per-run/per-day page caps; stop on any
  throttle or challenge page. Don't weaken these.
- Lint: ruff line length 100, rules E/F/I/UP/B/C901, **max complexity 20** (ratchet: never raise it).
  mypy with the pydantic plugin over `src/jobagent`.

## Personal data

Runtime state lives in `~/.job-agent/` (override with `JOBAGENT_HOME`): `config.json`,
`skills.yaml`, `profile.yaml` and `answers.yaml` (mode 600), `jobagent.db`, `chrome-profile/`,
`runs/<run_id>/`, `run.lock`, `STOP`. Tests use the `home` / `conn` fixtures in `tests/conftest.py`,
which point `JOBAGENT_HOME` at a tmp dir. Never put real personal values in code, tests, fixtures,
docs or `*.example.*` files, and never read from or write to the real `~/.job-agent` in tests.
`test_answer.txt` in the repo root is a stray personal text file, not a fixture.

## Releases

Not a git repo; changes ship to the user as patch drops. Each release updates `VERSION`,
`src/jobagent/__init__.py`, `CHANGELOG.md` (newest first), `UPDATE_NOTES.md` (what changed, files
added/modified/deleted, what was and was NOT verified here) and `MANIFEST.json` (sha256 of each
changed file, `applies_to_version`). Be explicit about what only a live run can verify (browser
modules `apply_nav`, `form_snapshot`, `executor`).

## Stale references

README's status line (says v0.4.0) is out of date, and it mentions `scripts/verify_m0.sh`, which
doesn't exist (only `verify_m1.sh`, `verify_m2.sh`, `verify_m3.sh`, `check.sh` do). `plan/` docs referenced in
`docs/ARCHITECTURE.md` are not in this tree. Decision ids (D-11, D-21, Q-17) in comments refer to them.
