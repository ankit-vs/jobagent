# Changelog

Current milestone: **M3** (v0.4.0 onwards), newest first. Earlier milestones are archived in `docs/changelog/`
(M0 to M2: `m0-m2.md`). At milestone close, move this milestone's entries to `docs/changelog/mN.md`.

## 0.9.5 - saved tabs inside a shadow root; careers pages with an embedded Greenhouse form
- FIX `agent saved-jobs` (live 2026-12-13, v0.9.4 diagnostics): the tab labels ("Saved · 147", ...) are inside a shadow root and have no layout box of their own, so the reader dropped them as invisible. It now keeps them (visible pills are preferred only when at least two exist). If the active tab cannot be confirmed, the error lists the tabs and their selected flags.
- FIX `agent apply --url` / `form fill` on a company careers page that embeds a Greenhouse board (URL with `gh_jid=`, e.g. a resilinc.ai page): the board is an iframe that loads after the page, and the page's own search box made the agent stop at "page is login". The Greenhouse adapter now waits up to 15 s (scrolling once) for the iframe, then fills inside it.
- FIX the submission watcher reads iframes too, so a "Thank you for applying" shown inside an embedded board is recognised.
- Tests (headless Chrome, synthetic pages): pills without a box in a shadow root; delayed embedded board; confirmation inside the iframe.

## 0.9.4 - saved-jobs: wait for the tabs, look inside shadow DOM and iframes, explain a failure
- Live 2026-12-12 (v0.9.3): `agent saved-jobs` still found no tabs although the Saved tab was open. The page was not visible to me, so the reader is now tolerant instead of guessing one layout: it polls up to 12 s for the pills (they render after the page settles), searches open shadow roots and iframes, and accepts labels like "Saved (12)" and "Saved 12 jobs". Job cards and scrolling also look inside shadow roots.
- NEW when the Saved tab is still not found, the error prints what the page shows around the tab words (page path, text length, shadow roots, frames, and the short texts that mention saved/applied/progress...). No job data is printed. Paste that line back.
- Tests: tracker inside a shadow root, tabs that appear after 2.5 s, and the diagnostic message.

## 0.9.3 - closed jobs, saved-tab detection, jobs from links
- FIX a job LinkedIn shows as closed ("no longer accepting applications") now ends as SKIPPED_FILTER with the reason (it used to stay BLOCKED and be retried). New transitions IN_PROGRESS/BLOCKED -> SKIPPED_FILTER. `agent apply` reports it as outcome `closed`.
- FIX `agent saved-jobs` said "could not find the 'Saved' tab (tabs seen: [])". The tab matcher needed "Saved · 12"; it now also accepts "Saved 12", "Saved" alone and other separators. If it still fails, run `agent snapshot saved` and send the output.
- NEW `agent add-job LINK [LINK...]` adds jobs without applying. A LinkedIn job link (`/jobs/view/ID`) becomes a DISCOVERED job with the real LinkedIn id (the Saved scan will not duplicate it). An employer link (for example a Greenhouse board URL) becomes a READY job with id `ext-<hash>`; tracking parameters are removed and the same link is never added twice.
- NEW `agent apply --url LINK [LINK...]` adds and applies in one step. Employer links never touch LinkedIn (no click, no "Did you apply?").

## 0.9.2 - `agent apply` opens the form through LinkedIn's Apply button
- CHANGE `agent apply` now clicks Apply on the LinkedIn job page (the same code as `resolve-apply --click`), so LinkedIn registers the click and shows "Did you apply?" afterwards. The form is filled in a new tab; the LinkedIn tab stays open. After VERIFIED the agent brings that tab forward and answers Yes (reloading it once if the prompt is not showing yet). LinkedIn tabs are ignored when watching for the confirmation.
- NEW `--no-linkedin` skips all of it: the employer form opens directly (saves the extra click and about two page loads per job), and LinkedIn is not answered. Job closed / already applied / Easy Apply / no Apply button on LinkedIn stop the attempt before any form is opened (already applied -> ALREADY_APPLIED, the others BLOCKED with the reason).

## 0.9.1 - patch (from your v0.9.0 run)
- FIX `agent apply --job-id` said "not applicable" for jobs still in DISCOVERED (never analysed). A job you name explicitly is now taken through ANALYZED -> READY by your choice, then IN_PROGRESS. When a job cannot be applied to, the message now gives its state and the missing step (for example "no employer link yet").
- FIX `--learn` offered to "replace your saved answer" with "Yes" for a dropdown (web APIs question): a dropdown shows the chosen option, not the saved sentence. Dropdowns, radios and comboboxes are no longer compared with saved text; only free-text boxes are.
- CHANGE the AI skip list no longer contains GitHub, LinkedIn, Twitter or X profile (you keep those in your profile, so they are filled before the AI is involved). Built-ins that remain: website, portfolio, blog, pronouns, address, referral, "how did you hear", additional information. Edit with `agent profile skip-questions remove TEXT` (switches a built-in off) or `add TEXT`.
- NOTE the skip list only decides what is sent to the AI. A skipped optional question is still asked in the terminal under `--ask` (Enter skips it).

## 0.9.0 - `agent apply`: tracked applications, submission verification, shared matching
- NEW `agent apply --job-id ID` (or `--ats greenhouse`): fills the form like `form fill`, then leaves Chrome open and WATCHES the page while you review and press Submit yourself. When the page shows the confirmation ("Thank you for applying", "Application submitted", ... and the form is gone) it finishes by itself; Enter means "I'm done, check now"; if the page is unclear you are asked (yes / no / not sure). Confirmed -> SUBMITTED -> VERIFIED with evidence (screenshot, matched wording, URL without query). You said yes but the page did not confirm -> SUBMITTED_UNVERIFIED. Not submitted -> PENDING_INFORMATION (which required questions had no answer) or stays IN_PROGRESS with the reason (Enter without submit, Chrome closed, time limit). Crash or form did not open -> FAILED. Not a form / login / CAPTCHA in automatic mode -> BLOCKED. `form fill` stays a state-neutral dry run. The agent still never clicks Submit.
- NEW `attempts` table (schema v7) and `agent applications [--job-id ID] [--json]`: every try with outcome and reason; open attempts left by a crashed run are closed as "abandoned" at the next start.
- NEW after VERIFIED the agent opens the job on LinkedIn and answers "Did you apply?" with Yes (paced, counted in the daily page-load budget; only a dialog that is seen to close counts; no prompt = nothing clicked, job stays VERIFIED). `agent linkedin-confirm` retries it later. LinkedIn's live page has not been observed: tell me what you see.
- NEW `engine/matching.py`: ONE module for matching text (named phrase sets with exact + fuzzy search, question similarity with auto / suggest / none). Submission detection, the AI skip list and similar-question matching use it (D-44).
- NEW AI skip list (D-45): questions an LLM cannot know ("Website", "GitHub", "LinkedIn", "Pronouns", "Address", ...) are not sent to the model. Optional + close match: skipped silently; weaker match, or any required question: you are asked "skip the AI / let it draft". `agent profile skip-questions list|add TEXT|remove TEXT` (built-ins can be switched off; unknown names are rejected).
- CHANGE `--learn` now reads ALL fields, not only unfilled ones (D-40 amended): fields you typed, fields the agent filled (a changed saved answer is offered for replacement, intent answers included), and empty ones. Dropdowns are read without clicking and compared before/after; a dropdown that changed while reading is reported by name.
- FIX the preferred first name you typed was used for that form only: with `--ask`/`--learn` it is now offered for saving to your profile (identity.preferred_first_name) and used on every later form.
- FIX tables without headers: `agent answers show` (key, question, answer start, verified, source, confirmed), `answers show --intents`, `answers show --full` (one readable card per answer), `review --questions`, `jobs --stats`, `profile resumes|employment|education|projects list`. `render.table` can left-align text, `render.card` shows one record.
- Auto-submit is NOT in this release (planned v0.10.0: opt-in per ATS behind gates, using the existing `mode`/`auto_submit`/`auto_submit_enabled_ats` settings). In `mode: automatic`, `agent apply` stops at consent/legal boxes and CAPTCHA (BLOCKED); in manual mode they are left for you.

## 0.8.2 - patch (from your v0.8.1 run)
- FIX `--learn` ignored answers you EDITED in Chrome: it read only fields the agent had not filled, so changing a reused answer (for example the "if you are an AI tool" box) was never seen. It now also re-reads the free-text boxes the agent filled from a saved answer and offers to replace the saved answer when the text differs (dropdowns are still not touched).
- NEW `agent answers show KEY` prints the whole saved answer (question, text, source); `agent answers show --full` prints every answer's text. (`agent answers q:...` was never valid: the key goes after `show`.)
- NEW with `--ask`/`--ai`: when your profile already has expected pay for one of the job's countries, the salary question offers it ("use your saved expected pay for United States (120000 USD)? [Y/n]"). A job in several countries is still asked, never guessed, but you no longer retype a figure you saved.
- FIX `resume-text import`: `.docx` is supported (no install), a non-UTF-8 text file no longer crashes, and when nothing can be read the error lists what each reader said (pdftotext, pypdf, macOS PDFKit). PDFKit is now called the standard `run(argv)` way. **`pypdf` is now a normal dependency** (`pip install -e .` installs it), with `pdfplumber` used if present, so PDF reading no longer depends on macOS PDFKit (which found no text in your resume). Verified here with a real generated PDF.

## 0.8.1 - patch (from your v0.8.0 live run)
- FIX `agent profile projects add` rejected a long role ("at most 120 characters") and lost everything you typed: limits raised (name 200, employer 200, role 500) and the error now names the field.
- FIX `agent profile resume-text import` found no text in your PDF (no `pdftotext`/`pypdf` on the Mac): it now also uses macOS's built-in PDFKit (no install). Pasted paths with `\ ` are accepted. The error lists the readers tried.
- FIX `--ai` showed "0 draft(s) ready" with no explanation: every question without a draft now prints the reason (model says your profile does not cover it, no basis given, not one of the options...), `--show-prompt` also prints the model's raw reply, and a note appears when no projects/employment summaries/resume text are stored. Low-confidence drafts are now shown (labelled) for you to accept or edit instead of being dropped.
- FIX a typed salary like `90000 Pounds` or `$150,000` is understood (GBP/USD/EUR/INR words and symbols) and `--learn` offers to save it into your profile pay.
- `--learn` now reads only the fields the agent did not fill (fewer touches on the live form).

## 0.8.0 - fixes for `--ask`/`--learn`, LLM answer drafting, projects
- FIX `--ask` crashed with `KeyError: 'f20'` and typed nothing: the second pass re-analysed the re-rendered form and used stale positions. It now keeps the first analysis and finds each control by its question text.
- FIX `--learn` read nothing: the live form is re-extracted and fields are matched by label. Chrome now stays open after `--ask`, `--learn` and `--ai` until you press Enter in the terminal, so you can review and submit yourself (the agent never clicks Submit). `--no-hold` closes it right away.
- FIX a lone `.` at a one-line prompt means skip (it was saved as a name). A salary typed with `--ask` is saved into your profile pay for the country you name (asks country and currency), so it is reused for jobs there.
- NEW `agent form fill --ai`: one LLM call per form drafts answers to the questions still unanswered, from your work history, skills, projects, resume text and similar saved answers. Pydantic-validated output with one retry; ungrounded, low-confidence or non-option answers are dropped; you accept / edit / skip each draft before it is typed; accepted drafts are saved only if you confirm (source `llm-approved`). Never sent: name, contact details, links, pay, work authorisation, EEO, legal/consent questions. `--show-prompt` prints exactly what is sent, `--no-resume` omits the resume text.
- NEW `agent profile projects add|list|remove` (projects worked on during your jobs), `agent profile resume-text import PATH|show|remove` (redacted text kept in `resume.txt`, mode 600), `agent profile questions [--count N]` (the LLM suggests questions forms commonly ask for your background; you answer them locally and they are reused). `Employment.summary` is a new optional profile field.

## 0.7.0 - ask in the terminal, learn from the browser
- NEW `agent form fill --ask`: after the fill, every empty/unknown field is asked in the terminal (options listed for choices, several paragraphs allowed for text areas); your answer is typed into the form (second pass touches only those fields) and you choose whether to remember it for similar questions. Country-scoped questions (salary...) default to "this form only"; profile-only items (contact, EEO, pay, work authorisation) are never written to the answer bank; legal/consent/signature/background questions and file uploads are never asked.
- NEW `agent form fill --learn`: fill fields yourself in Chrome, press Enter in the terminal; the agent reads what you typed (only then, only in memory), shows each answer and saves it to `answers.yaml` only if you confirm (source `terminal`).
- FIX: a saved sentence that begins with yes/no ("Yes, I built APIs...") now selects the Yes/No option of a dropdown (found live: the web APIs/WebSockets question FAILED with "saved answer matches none of the options").
- Ctrl-D at a prompt counts as Enter.

## 0.6.2 - patch + Phase B refactor
- FIX: a skill yes/no question the rules cannot decide (for example "experience with web APIs, WebSockets...") now uses your own saved answer to that exact question, instead of being asked again on every job. Country-scoped questions (salary, relocation, authorisation) are NOT answered from a saved text.
- FIX: Chrome from the previous command can still be closing: the next command waits up to 10 s for the profile to be free instead of failing with exit 1. The verify script now prints the output of a failing re-run.
- Refactor, no behaviour change: `cli.py` (854 lines) split into `cli_runtime`, `cli_admin`, `cli_linkedin` and a 146-line parser; `doctor.run_checks`, `analyzer.run_analysis`, `rules.match_field` and `cli_setup.cmd_skills` split into small functions; complexity gate lowered from 30 to 20.

## 0.6.1 - patch (pasted answers, code quality pass)
- FIX `agent review --answer` read ONE line, so a pasted multi-paragraph answer saved only the first line and the rest went to the terminal as commands. Free-text answers are now read until a line containing only `.` (or Ctrl-D); `--file PATH` reads a long answer from a file; the same for `agent answers set --question TEXT` (`--file`, or typed/pasted). Limit 8000 characters; a "captured: N paragraph(s), M characters" line shows what was saved.
- Quality: mypy configured and clean (59 files); the resolver's intent chain split into small handlers behind dispatch tables; one shared database guard (`cli_common.connect_ready`); `scripts/check.sh` (ruff, format, mypy, pytest); complexity gate (ruff C901 max 30); `docs/ARCHITECTURE.md` with recipes for extending the agent. Behaviour is unchanged (same 312 tests plus new ones).

## 0.6.0 - M3 (answer more unknown questions: skills and similar questions)
- NEW yes/no skill questions ("Do you have strong programming skills in Python and/or TypeScript/Java?", "Are you an expert in X?", "Do you have experience with X?") are answered from the skills you claim in `skills.yaml` and the years in your profile. `A or B` / `and/or`: Yes if you claim at least one. `A and B`: Yes only if you claim all. "5+ years of X": compared with your profile years (Yes or No). Anything not covered (a skill you do not claim, an unknown topic like "web APIs, WebSockets") is ASKED, never answered No by guess.
- NEW similar-question matching against questions you already answered (`agent review --answer`): standard-library text similarity (no install). A saved answer is reused automatically only at >= 90% similarity (95% for essay boxes) AND identical "anchors" (numbers, negations, capitalised names such as a company or technology). A weaker match is only suggested in the reason shown by `agent review --questions`. The field source reads `answer_bank:similar q:...`.
- Intent `experience.skill_yesno`; module `engine/similar.py`.

## 0.5.1 - patch (multi-city job not detected, relocation default)
- FIX the salary was still filled with one country's figure on a three-city job: the saved card showed only one city. The fill now also reads location-like lines at the top of the opened page (e.g. "San Francisco, New York, London"); two or more countries => country-specific answers are asked. The report shows a `Job countries:` line so you can see what was assumed.
- Relocation: by default the answer is YES for every country without its own answer (your decision, Q-17). `agent profile --section availability` asks the default; a per-country answer still wins; countries that disagree are asked.
- `verify_m3.sh --live`: the re-run check printed a banner line instead of the question count; fixed.

## 0.5.0 - M3 (work authorisation list, multi-country jobs, readable output everywhere)
- NEW `agent profile authorized [list | set A, B | add A | remove A | none]` and a wizard section (`agent profile --section authorization`): the countries where you may work WITHOUT sponsorship. For any other country the forms get "not authorised" and "sponsorship needed". No more per-country questions for each new country. Unknown country names are rejected. If the list was never set, such questions are asked (profiles from v0.4.x keep working until you set it; `agent profile` suggests the list from your earlier answers).
- A job whose location names more than one country (for example "San Francisco, New York, London") no longer picks one: pay, work-authorisation and relocation questions are asked. A question that names exactly one of the job's countries ("authorized to work in the United States?") is answered for that country.
- `agent profile` per-country section now asks only relocation and pay.
- Same banner / section / rule layout as `form fill` for: doctor, init, check-session, status, jobs (+ --stats), sites, saved-jobs, resolve-apply, analyze, review (+ --recheck, --questions), rank, prefs, llm, profile show/check, answers. Lines the verify scripts read are unchanged. `--json` output is unchanged.
- US cities (New York, San Francisco, ...) are recognised in job locations.
- `profile.example.yaml` shows `authorized_countries`.

## 0.4.4 - patch (readable output, two false statuses)
- Output layout: `agent form coverage` and `agent form fill` now print a banner, one ruled block per form with clearly headed groups (FILLED AND READ BACK, CHECK ON THE SCREENSHOT, FAILED, NEEDS YOU, LEFT BLANK), a SUMMARY table, and a closing `COVERAGE DONE` / `FORM FILL DONE` line. Report files stay plain text.
- FIX resume upload reported `failed (TimeoutError)` although the file was attached (the page replaces the input after upload). The read-back now tolerates that and falls back to looking for the file name on the page.
- FIX a phone-country dropdown showing the dialing code (e.g. +91) was reported `unverified`; the code is now accepted as a match.
- `verify_m3.sh --live` requires at least one field filled and verified.

## 0.4.3 - patch (first real Greenhouse dry run)
- FIX the plan validator rejected source references containing a space (`profile:pay[United Kingdom]`), reported `PLAN PROBLEM: value_ref must be a source reference` and blocked the whole fill, so nothing was typed. Spaces inside the brackets are now allowed.
- An unlabeled text input directly after a combobox/search/list widget is treated as that widget's helper input: not asked, not filled (these were the `(no label)` required rows on Greenhouse).

## 0.4.2 - patch (first live run of `agent form fill`)
- FIX `agent form fill --ats greenhouse` found no jobs: `resolve-apply --click` moves jobs out of LinkedIn Saved (`in_saved=0`), and the picker required `in_saved=1`. Jobs are now chosen by employer URL and ATS (also detected from the URL host).
- `form fill` with no match now prints how many jobs have an employer URL and their ATS names.
- Rule: "When are you available to commence" -> start date.

## 0.4.1 - patch
- FIX `agent answers set --question TEXT` failed on Python 3.12.2 (argparse consumed the optional positionals first). Use `--value V`; positional KEY/VALUE still work for intent keys. Regression test uses the same call.

## 0.4.0 - M3: profile, answers, Universal Form Engine v1, Greenhouse dry run
- NEW `agent profile` (guided, local; `show`, `check`, `resumes list|add|remove`), `agent answers`, `profile.yaml` / `answers.yaml` (mode 600).
- NEW per-country work authorization / sponsorship / relocation and per-country-currency pay, picked by the job's country; role-specific resume variants by keyword.
- NEW Universal Form Engine v1 (rules, resolver, plan validator, deterministic executor with read-back; no LLM) and `agent form coverage|fill`. Fill is a dry run: Submit, Next and "Autofill" are never clicked.
- NEW Greenhouse adapter (inline form or greenhouse.io iframe). Other hosts need `--any-host`.
- NEW question queue: `agent review --questions|--answer|--dismiss`. Migration v6 adds `form_fields` and `pending_questions`.
- NEW `agent doctor` checks the profile file (missing / invalid / group- or world-readable).
- FIX test hard-coded schema versions now follow `db.LATEST_VERSION`.

