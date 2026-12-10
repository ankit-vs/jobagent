# jobagent M3 v0.9.0: `agent apply`, submission verification, shared matching

**Applies over v0.8.2** (`agent --version` must print `jobagent 0.8.2`). Unzip over your repo: `unzip -o jobagent-m3-v0.9.0-update.zip -d <repo>`, then `pip install -e .`, then `agent init` (migrates the database to schema v7; your data is kept).

## What changed and why
1. **`agent apply --job-id ID`** (new, `cli_apply.py`): fills the form like `form fill`, leaves Chrome open and watches the page while you press Submit. The page's confirmation text (and the form being gone) ends the attempt by itself; Enter = "I'm done, check now"; closed Chrome or the time limit also end it; if the page is unclear you are asked yes / no / not sure.
   - confirmed -> SUBMITTED -> VERIFIED, evidence saved (screenshot, matched wording, URL without query);
   - you said yes, page unclear -> SUBMITTED_UNVERIFIED (LinkedIn untouched);
   - not submitted -> PENDING_INFORMATION (lists the unanswered required questions) or stays IN_PROGRESS with the reason;
   - crash / form would not open -> FAILED; not a form, login, or (automatic mode) consent boxes / CAPTCHA -> BLOCKED.
   `form fill` is unchanged: a state-neutral dry run. The agent never clicks Submit.
2. **`attempts` table** (schema v7) and **`agent applications`** (headed table of every try, outcome, reason, plus jobs by state). Open attempts of a crashed run are closed as "abandoned" at the next start.
3. **LinkedIn "Did you apply?" = Yes** after VERIFIED (`browser/did_you_apply.py`; `agent linkedin-confirm` retries later). Paced, counted in the daily page-load budget; counts only when the dialog is seen to close; no dialog = nothing clicked, job stays VERIFIED. **Never seen live: please report what happens.**
4. **`engine/matching.py`**: the one module for matching text (named phrase sets, exact + fuzzy, question similarity auto/suggest/none). Used by submission detection, the AI skip list and similar-question reuse.
5. **AI skip list**: questions an LLM cannot know (Website, GitHub, LinkedIn, pronouns, address, ...) are not sent to the model. Optional + close match: skipped silently; weaker match or required: you choose skip / draft. `agent profile skip-questions list|add TEXT|remove TEXT` (stored in `skip_questions.yaml`; unknown names rejected).
6. **`--learn` reads ALL fields** (before: only unfilled ones). Dropdowns are read without clicking; a before/after fingerprint prints a WARNING naming any dropdown that changed while reading. Saved answers you changed (any answer-bank source) are offered for replacement.
7. **Preferred first name** typed with `--ask`/`--learn` is offered for saving to your profile (it was used for that form only, by design, and never stored).
8. **Tables with headers**: `answers show`, `answers show --intents`, `review --questions`, `jobs --stats`, `profile resumes|employment|education|projects list`. `answers show --full` prints one readable card per answer. `render.table(left=True)` and `render.card` added.
9. Auto-submit is **not** in this release (planned v0.10.0, opt-in per ATS behind gates).

## Files
**Added:** `src/jobagent/cli_apply.py`, `src/jobagent/browser/did_you_apply.py`, `src/jobagent/engine/matching.py`, `src/jobagent/engine/submission.py`, `src/jobagent/engine/skiplist.py`, `tests/test_m3_apply.py`, `tests/test_m3_apply_browser.py`.
**Modified:** `src/jobagent/{__init__,cli,cli_ai,cli_form,cli_interactive,cli_linkedin,cli_m2,cli_profile,db,paths,repo}.py`, `src/jobagent/browser/form_values.py`, `src/jobagent/engine/render.py`, `tests/test_db.py`, `tests/test_m3_ai.py`, `scripts/verify_m3.sh`, `docs/ARCHITECTURE.md`, `CHANGELOG.md`, `VERSION`.
**Deleted:** none.

## Dependencies, config, migration
No new dependencies. Database migrates v6 -> v7 (new `attempts` table; nothing changes in existing tables). New optional local file `~/.job-agent/skip_questions.yaml` (created by `skip-questions add/remove`). No config changes.

## Known limitations
- Confirmation wording is matched against a phrase list (Greenhouse "Thank you for applying" etc.). A board that words it differently falls to "unclear" and asks you; send me the page text and I add the phrase.
- LinkedIn's "Did you apply?" dialog and CAPTCHA detection are built without ever seeing the live DOM.
- `agent apply` fills only Greenhouse without `--any-host`; one job per run by default (`--limit`).
- Verified here: ruff, mypy, unit tests, headless-Chrome tests on synthetic pages (including a full `agent apply` attempt and the watch loop). Not verified: real employer confirmation pages, LinkedIn, real CAPTCHAs.
