# Design decisions

Ids (D-xx) appear in code comments. Technical decisions only; personal preferences are not recorded here.

| ID | Decision |
|---|---|
| D-01 | One integrated app: Python 3.12 + Playwright + SQLite. |
| D-04 | LinkedIn Easy Apply jobs are skipped and reported, never clicked. |
| D-05 | Manual review by default; automatic submit only per ATS/host after gates pass. |
| D-06 | Dedicated Chrome profile with one manual login (recent Chrome blocks debugging on the default profile). |
| D-09 | Contact details live only in the local `profile.yaml`. |
| D-11 | CLI uses stdlib `argparse`. |
| D-12 | State machine transitions are validated in code (`state_machine.ALLOWED`) and logged to `events`. |
| D-13 | Only the **Saved** tab of the jobs tracker is read, after confirming it is active; `in_saved` is cleared only after a complete scan with a known count. |
| D-14 | `resolve-apply` is a dry run unless `--click`; clicking Apply moves a job out of Saved. |
| D-15 | Pacing: random waits, `--slow`, daily page-load cap, stop on 429/999 or challenge. Rate limiting, not evasion. |
| D-16 | Real tracker DOM: radio-pill tabs "Saved · N", cards `a[href=/jobs/view/<id>/]`, `Next` button, 10 per page. |
| D-17 | Login guard fails closed: no tabs and no signed-in navigation means BLOCKED. |
| D-18 | Universal Form Engine: extract, rules to intents, plan `form-plan/1`, validator, deterministic executor. |
| D-19 | A planner LLM sees only form structure, never profile values; page text is untrusted. |
| D-20 | Auto-submit per host only after fixture pass and 10 clean manual submissions. |
| D-21 | Out-of-list location or unclear/management seniority waits in AWAITING_DECISION for the user. |
| D-22 | `selection: all` changes selection only; every safety gate stays. |
| D-23 | Provider-agnostic LLM client (Gemini, Mistral) over stdlib HTTPS; key in macOS Keychain; cached; rules fallback on quota. |
| D-24 | Explainable scoring: sub-scores for skills, seniority, domain, work mode, LLM fit and focus, normalised; no core skill caps the total. |
| D-25 | No Apply button: "no longer accepting" is closed (SKIPPED_FILTER); "Applied N days ago" is ALREADY_APPLIED. |
| D-26 | Focus preferences affect ranking and threshold only, never eligibility. |
| D-27 | Location matching is country-wide with aliases; list edits reject unknown entries unless `--keep-unknown`. |
| D-28 | Personal data only in `profile.yaml` and `answers.yaml` (mode 600); answers are a file, not a DB table. |
| D-29 | Pay and relocation follow the job's country; a question naming another country is not answered. |
| D-30 | Intent catalogue; legal, consent, signature and background fields are never auto-filled; fill needs confidence >= 0.8. |
| D-31 | `form fill` is a dry run; only Greenhouse fills without `--any-host`; fields are read back; drift aborts. |
| D-32 | No guessed skill years or EEO answers; resume chosen by keyword among approved PDFs. |
| D-33 | Wizards re-ask invalid input and save all-or-nothing. |
| D-34 | One `authorized_countries` list; other countries are "not authorised, sponsorship needed". |
| D-35 | Multi-country jobs: country-specific questions are asked unless they name exactly one job country. |
| D-36 | Shared banner/section output (`engine/render.py`); `--json` has no banners. |
| D-37 | Yes/no skill questions answered from claimed skills and typed years; never a guessed No. |
| D-38 | Similar-question reuse with stdlib matching; auto only with identical numbers, negations and names. |
| D-39 | `--ask`: unknown fields asked in the terminal and typed by a second pass. |
| D-40 | `--learn`: typed values read only on request and saved only after confirmation. |
| D-41 | `--ai`: one LLM call drafts answers; the user approves each; identity, contact, pay, authorisation, EEO and legal are never sent. |
| D-42 | Projects, redacted resume text and LLM-suggested profile questions. |
| D-44 | All text matching goes through `engine/matching.py`. |
| D-45 | AI skip list: questions an LLM cannot know are not sent to it (`skip_questions.yaml`). |
| D-46 | Planned: opt-in auto-submit per ATS behind gates (not built). |
