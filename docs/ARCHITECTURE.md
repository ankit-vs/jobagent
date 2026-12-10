# Architecture and how to extend it

Local job-application agent: Python 3.12, Playwright, SQLite, stdlib `argparse`. Personal data lives
only in `~/.job-agent/profile.yaml` and `answers.yaml` (never in code, docs, packages or logs).

## Layers (dependencies point downwards only)

```
cli.py (parser + main only)                                        entry point
cli_admin.py  cli_linkedin.py  cli_m2.py  cli_form.py  cli_apply.py  cli_profile.py  cli_setup.py   commands: parse args, print
cli_runtime.py (exit codes, guarded run, limits)  cli_common.py  prompts.py  engine/render.py   shared CLI helpers
engine/   rules -> values (resolver) -> plan -> executor -> ufe  form engine (pure logic + one executor)
          analyzer, scoring, skills, locations, similar, options, fields, intents
          matching (THE text/phrase/question matcher), submission (did it go through?), skiplist
ats/      adapters (Greenhouse...): where a form is, how to open it, whether filling is allowed
browser/  everything that touches a live page (LinkedIn reader, form extractor, pacing, session)
profile/  pydantic models + stores for profile.yaml / answers.yaml
repo.py db.py state_machine.py config.py paths.py runctx.py     persistence, config, run lifecycle
```

Rules of thumb: `engine/` never imports `cli*` or Playwright (it works on snapshot dicts, so it is
unit-testable without a browser); `browser/` holds all selectors and page JavaScript; commands
contain no business rules, they call `engine/` and `repo`.

## The form pipeline

extract (browser) -> `rules.match_field` (field -> intent + confidence) -> `values.Resolver`
(intent -> value from profile / answer bank / skills / similar saved question, or ASK) ->
`plan` (`form-plan/1`, validated) -> `executor` (types, reads back) -> `ufe` report.
Never-auto classes (legal, consent, signature, background) are refused at the resolver AND the
executor. The agent never clicks Submit (auto-submit is planned for v0.10.0, per ATS, behind gates).

## Recipes

**Add a new intent** (a new kind of question the rules can recognise)
1. `engine/intents.py`: add `Intent("group.name", NORMAL, "what it is")`.
2. `engine/rules.py`: add a pattern to `NORMAL` (or a rule in `match_field`).
3. `engine/values.py`: write `_h_<name>(self, f, intent) -> Resolution` and register it in
   `Resolver._EXACT` (or `_PREFIX` / `_SIMPLE` for plain profile fields). Raise `_Ask("reason")`
   when the honest answer is "ask the user"; never return a guess.
4. Tests in `tests/test_m3_engine.py` (rule match, fill, and the ask-instead cases).
   `test_every_dispatch_entry_points_to_a_real_handler` catches typos in the table.

**Add a profile field**: `profile/models.py` (pydantic, `extra=forbid`, default that keeps old
files valid) -> wizard section in `cli_profile.py` -> `profile show` / `check` -> the resolver ->
`profile.example.yaml` -> tests. Never ship real values.

**Add an ATS adapter** (Lever, Ashby...): subclass `ats.base.Adapter` in `ats/<name>.py`
(`matches(url)`, `target(page)`, `open_apply_form`), register it in `cli_form.ADAPTERS`, add the
name to `--ats` choices, capture a real snapshot with `agent snapshot form` and build a fixture
from it. Keep `fill_allowed=False` until the user has verified dry runs on real forms.

**LLM drafting** (`--ai`): `engine/llm_answers.py` holds the pydantic models, the prompt builder with the data-sharing boundary (`redact`, no identity/pay/authorisation), validation (grounded, options match) and `suggest_questions`; `cli_ai.py` is the glue (eligible items, related saved answers, projects/resume-text/questions commands). `cli_interactive._review_draft` is where you accept/edit/skip. To change what is sent, edit `build_prompt` / `_fmt_background` only and update D-41.

**Terminal conversations during a fill** (`--ask`, `--learn`): selection rules are pure functions in
`engine/learn.py` (`askable`, `learnable`, `merge_results`); prompting is `cli_interactive.py`;
reading live values is `browser/form_values.py` (the only place that reads typed values, on request
only). Answers typed for one form travel as `session` into `Resolver` (source `typed:terminal`), the
executor's `only_ords` limits the second pass to the answered controls.

**Matching and searching text (D-44): always `engine/matching.py`.** Do not write a new regex or
`in` test for "does this wording match?". Register a named phrase set (`matching.register(name,
phrases, threshold=...)`) and call `.search(text)` / `.best(text)`: exact wording first, then a fuzzy
window scan above the set's threshold, always returning WHICH phrase matched, how and where. For
question-to-question similarity use `matching.best_question_match(label, known, auto=, suggest=)`
and `matching.classify` (auto / suggest / none), backed by `engine/similar.py`. Users extend a set
without code (`skip_questions.yaml`); a code change adds one phrase to one list. Current sets:
`submission.confirm`, `submission.error` (engine/submission.py), the LLM skip list (engine/skiplist.py).

**Submission verification (D-43)**: `engine/submission.py` turns a page snapshot (url, title, text,
count of visible form controls) into a verdict `confirmed | failed | pending | unclear` with evidence;
`watch()` polls the open pages, returns on confirmation, Enter, closed Chrome or timeout, and keeps the
last readable verdict. `cli_apply.decide_outcome` is the pure table from (watch result, open
questions, your answer) to (outcome, job state, reason); `finish_job` writes the job state, an event
and the `attempts` row. To teach it a new confirmation wording add the phrase to `CONFIRM_PHRASES`.
Never mark a job SUBMITTED/VERIFIED without the page's own evidence or your explicit "yes"
(then SUBMITTED_UNVERIFIED, which never triggers a LinkedIn update).

**`--learn` reads EVERY field (D-40 amended)**: text boxes directly; dropdowns read without clicking.
A before/after fingerprint of all dropdowns (`browser/form_values.dropdown_fingerprint`) reports any
dropdown whose value changed while reading. Saved answers whose text you changed are offered for
replacement (any answer-bank source, not only `q:` keys).

**Listings and tables**: any command that prints rows uses `engine/render.table(headers, rows,
left=True)` (never hand-padded f-strings without a header row); one record is shown with
`render.card(...)` (aligned facts, wrapped body).

**Add a CLI command**: write `cmd_x(args) -> int` in the matching `cli_*.py`, register it in that
module's `add_parsers`, use `cli_common.connect_ready` for database access, `engine.render`
(`banner`, `section`, `rule`, `table`) for output, `prompts` for anything typed by the user, and
`cli._guarded` for anything that opens Chrome. Exit codes: 0 ok, 1 error, 2 not logged in,
3 blocked, 4 stopped, 5 already running. `--json` output must stay free of banners.

**Add a DB column or table**: append a new migration in `db.py` (never edit an applied one),
bump `LATEST_VERSION`, add a test that migrates from the previous version.

## Quality gate

`bash scripts/check.sh` = ruff + ruff format --check + mypy (config in `pyproject.toml`) + pytest.
`JOBAGENT_BROWSER_TESTS=1` adds the headless-Chrome tests on synthetic pages. Complexity ratchet:
ruff `C901` max 20. Lessons that shaped the rules are in `plan/03-progress-tracker.md`.

## Known structural debt (see plan/04-engineering-quality.md)

Phase B (v0.6.2) split the long functions and the old `cli.py`. What remains: command modules
`cli_m2.py` and `cli_profile.py` still hold some business logic next to printing (candidates for an
`engine/` service layer), coverage is not measured yet, and the browser modules (`apply_nav`,
`form_snapshot`, `executor`) are not refactored because only a live run can verify them.
New code must stay under complexity 20 (`bash scripts/check.sh`).
