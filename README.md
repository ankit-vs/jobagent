# jobagent: LinkedIn Saved Jobs application agent

Local agent (Apple Silicon Mac, Python 3.12, Playwright, SQLite). **M0 to M2 closed; M3 in verification** (current version: `VERSION`). The agent reads Saved jobs, filters and scores them, fills employer forms from your verified data and verifies submissions. **You press Submit; the agent never clicks Submit, Next or "Autofill".** Status and history: see `CHANGELOG.md` and `UPDATE_NOTES.md`.

## Install
```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
bash scripts/setup_dev.sh --no-venv   # developers: enable the git hook that blocks personal data, create the local blocklist template
agent init      # creates ~/.job-agent, config.json, database
agent doctor
```
Or in one step for a fresh clone: `bash scripts/setup_dev.sh` (needs Python 3.12 or newer; creates the venv, installs, enables the git hook, creates the blocklist template), then `source .venv/bin/activate && agent init && agent doctor`.

## Commands
| Command | Purpose |
|---|---|
| `agent init` | create `~/.job-agent/`, default `config.json`, migrate the DB (safe to re-run) |
| `agent doctor [--launch]` | check Python, Playwright, Chrome, dirs, config, DB, locks, profile; `--launch` also opens/closes Chrome |
| `agent login` | open the dedicated Chrome profile at linkedin.com; log in manually, then close the window |
| `agent check-session` | fresh launch; prints `SESSION OK`, `NOT LOGGED IN` or `BLOCKED: ...` |
| `agent stop` / `agent clear-stop` | create / remove the `~/.job-agent/STOP` kill switch |
| `agent status [--json]` | lock, STOP, DB version, job counts, last run |
| `agent saved-jobs [--dry-run] [--limit N]` | read the **Saved** tab of linkedin.com/jobs-tracker into the DB (idempotent); prints found-vs-shown count |
| `agent jobs [--stats] [--state S] [--json]` | list stored jobs / counts by state and ATS |
| `agent resolve-apply [--limit 5] [--job-id ID] [--click]` | open job pages and find the employer apply URL + ATS. **Dry run unless `--click`** |
| `agent snapshot saved` / `agent snapshot job --job-id ID` | save a diagnostic dump + screenshot for selector tuning |
| `agent snapshot form [--host H] [--limit N] [--slow]` | read-only: save the question/field structure of employer application pages (no values) |
| `agent analyze [--fetch-limit N] [--no-jd] [--no-llm] [--dry-run] [--slow]` | M2: card filters, then reads job descriptions (1 LinkedIn page load each, paced) and scores them. Moves jobs to READY / SKIPPED_LOW_SCORE / SKIPPED_FILTER / AWAITING_DECISION |
| `agent analyze --rescore` | re-score finished jobs with the current preferences/weights/threshold from stored descriptions (no page loads) |
| `agent review [--approve ID...] [--reject ID...] [--recheck]` | jobs waiting for **your** decision (out-of-list location, unclear or management seniority); `--recheck` re-applies the current filters to undecided jobs |
| `agent review --questions` / `--answer QID [--file PATH]` / `--dismiss QID` | M3: questions that forms asked and only you can answer; typed locally (a pasted multi-paragraph answer ends with a line containing only `.`, or use `--file`), checked against the form's options, saved to `answers.yaml` |
| `agent profile [--section S]` | M3: guided, local wizard for your personal data (identity, residence, links, work, authorised countries, pay, availability, EEO, resumes). Enter keeps, `-` clears, invalid input is re-asked, nothing is saved if you give up |
| `agent profile show [--reveal]` / `check` / `resumes list|add|remove` / `authorized set|add|remove|none` | masked view / completeness check / approved resume PDFs / countries where you may work without sponsorship |
| `agent answers show [--intents]` / `set KEY [VALUE]` / `set --question TEXT [--value V \| --file PATH]` / `remove KEY` | reusable answers; unknown keys are rejected |
| `agent form coverage [FILE...] [--country C]` | M3, offline: how well the rules understand saved `agent snapshot form` JSON files; FAILS if nothing was examined |
| `agent form fill --job-id ID... \| --url URL \| --ats greenhouse [--limit N] [--plan-only] [--any-host] [--pause] [--ask] [--learn] [--ai]` | M3 **dry run**: opens the employer form, fills it from your verified data, reads each field back, saves a full-page screenshot and a report. Never clicks Submit / Next / "Autofill". `--ask`: empty/unknown fields are asked in the terminal and typed in (you choose what to remember). `--learn`: fill fields yourself in Chrome, press Enter, and the agent offers to remember your answers. `--ai`: an LLM drafts answers to the remaining questions from your profile, projects and resume text; you approve each (see D-41). Chrome stays open so you can submit by hand |
| `agent rank [--top N] [--state S] [--json]` | scored jobs, best first, with sub-scores |
| `agent setup` | guided preferences: focus topics, ranking strength, accepted countries, work-mode order, minimum score (Enter keeps the current value) |
| `agent prefs show` / `agent prefs set --locations ... [--keep-unknown]` | show / edit preferences; unknown countries are refused unless `--keep-unknown` |
| `agent skills show|add|remove|core|alias` | edit the skills you claim for scoring and yes/no skill questions (unknown names are rejected, all-or-nothing) |
| `agent llm status|set|key set|models|test` | provider (Gemini/Mistral), model, API key in the macOS Keychain |
| `agent apply --job-id ID... \| --url LINK \| --ats greenhouse [--no-linkedin]` | fills the form, leaves Chrome open and watches the page while you submit; confirmation ends the attempt (VERIFIED, evidence saved); then answers LinkedIn's "Did you apply?" Yes (skip with `--no-linkedin`) |
| `agent add-job LINK...` | add a job from a LinkedIn or employer-form link |
| `agent applications [--job-id ID] [--json]` | every apply attempt with its outcome and reason |
| `agent linkedin-confirm` | retry the LinkedIn "Did you apply?" answer for VERIFIED jobs |
| `agent selftest` | browser-free run used by the verification script |

Exit codes: 0 ok, 1 error/partial, 2 not logged in (`check-session`), 3 blocked (logged out/challenge), 4 stopped, 5 another run active.

**Pacing:** LinkedIn actions are spaced out with random waits (see the `pacing` block in `config.json`; defaults are conservative). Use `--slow` to double them. Runs stop immediately on a throttle response or challenge page, and there is a per-run and a per-day page-load cap.

**Heads-up:** `resolve-apply --click` clicks LinkedIn's real Apply button. LinkedIn may then ask "Did you apply?" and move the job out of Saved. `resolve-apply` only dismisses that prompt; `agent apply` / `agent linkedin-confirm` answer Yes after a verified submission.

## Analyzer (M2)
Filters (in `config.json`, defaults match your answers): `filters.locations_allowed` (countries), `filters.work_mode_preference` (remote > hybrid > onsite, a scoring weight), `filters.min_seniority`, `filters.experience_years` (8.2), `company_blacklist`, `filters.title_exclude_keywords`, `min_score_to_apply` (60), `selection` (`filtered` or `all`: with `all` every saved job becomes READY regardless of filters/score; safety gates still apply later).
Locations are matched by COUNTRY (a city, region or acronym such as UK/UAE/Bengaluru means its whole country). Focus preferences (agentic AI first, GenAI/LLM/RAG/ML second) lift the ranking only, never eligibility; change them with `agent setup`. `~/.job-agent/skills.yaml` is your skill list (created by `agent init`; edit it with `agent skills`). Scores are explainable: skills coverage, seniority fit, domain overlap, work mode, plus an optional LLM fit. Only the job text, title, company and the *names* of your skills go to the LLM; never contact details.

## Forms (M3)
Pipeline: extract fields -> rules map each to an *intent* -> resolver supplies a verified value (profile, answer bank, skills you claim, a very similar question you answered, resume) -> plan (intents and source references only) -> validator -> deterministic executor with read-back. No LLM unless you pass `--ai` (drafts only, approved by you; contact details, pay and authorisation are never sent). Unknown, legal, consent, signature and background questions are never answered by the agent; required ones land in `agent review --questions`, or are asked right away with `--ask`. Per-country answers (work authorization, sponsorship, relocation, pay and currency) follow the JOB's country (a job in several countries is asked), and a question that names a different country is not answered. Only Greenhouse may fill without `--any-host`. Every field's mapping, value source (never the value) and outcome is logged in the `form_fields` table and in `runs/<id>/forms/fill-*.txt|json`. Typed values are read from the browser only when you use `--learn`, and saved only after you confirm.

## Runtime layout
`~/.job-agent/` holds `config.json`, `skills.yaml`, `profile.yaml` and `answers.yaml` (both mode 600, local only), `jobagent.db`, `chrome-profile/`, `runs/<run_id>/{run.log,screenshots/}`, `run.lock`, `STOP`.
Set `JOBAGENT_HOME` to relocate it. Personal data (`profile.yaml`), the DB and logs are never committed or shipped.

## Dev
See `CLAUDE.md` (rules), `docs/ARCHITECTURE.md` (layers, recipes), `docs/STANDARDS.md` (coding and design standards), `docs/DECISIONS.md` (design decisions, D-xx ids in code comments), `docs/RELEASE.md` (what every version must update) and `docs/changelog/` (closed milestones). Also `docs/DEVELOPMENT.md` (where to look, vocabulary, debugging) and `docs/SECURITY.md` (trust model, reporting).
```bash
bash scripts/check.sh      # ruff, format, mypy, import contract, complexity gate (20), pytest -> CHECK OK
python scripts/scan_personal.py   # personal-data scan (also runs in CI and as a git hook after setup_dev.sh)
python scripts/docs_check.py      # documentation drift checks; add --reminders-only for the docs a change still needs
bash scripts/verify_m1.sh [--live]
bash scripts/verify_m2.sh [--live]
bash scripts/verify_m3.sh [--live]
JOBAGENT_BROWSER_TESTS=1 pytest tests/test_scanner_browser.py tests/test_m3_browser.py   # synthetic-page browser tests
```
