# Design decisions

The single record of decisions. Ids (D-xx) appear in code comments. Open questions (Q-xx) and
decisions waiting on the user live in the project's `plan/02-open-questions.md`; when one is
answered it becomes a row here. Technical and design decisions only: personal preferences and
personal values are not recorded in this public repo.

Status: **Adopted** (decided), **Verified** (seen working live), **Awaiting** (needs the user),
**Planned**, **Superseded**.

| ID | Decision | Status |
|---|---|---|
| D-01 | One integrated app: Python 3.12 + Playwright + SQLite. | Adopted |
| D-02 | Accept LinkedIn automation risk, mitigated by low volume, a dedicated profile, no password handling and stopping on any challenge. | Awaiting |
| D-03 | ATS order: Greenhouse, Lever, Ashby, Workday, SmartRecruiters (prove the loop before account-based sites). | Awaiting |
| D-04 | LinkedIn Easy Apply jobs are skipped and reported, never clicked. | Adopted |
| D-05 | Manual review by default; automatic submit only per ATS/host after gates pass (see D-20, D-46). | Adopted |
| D-06 | Dedicated Chrome profile with one manual login (recent Chrome blocks debugging on the default profile). | Verified |
| D-07 | Free-text answers are LLM-drafted from profile facts and need approval (see D-41). | Adopted |
| D-08 | No per-job resume rewriting; choose among a few approved PDFs (see D-32). | Adopted |
| D-09 | Contact details live only in the local `profile.yaml`. | Adopted |
| D-10 | One milestone at a time; the user verifies each version on their Mac. Delivery is a commit on the milestone branch following `docs/RELEASE.md` (update zips and `MANIFEST.json` were dropped 2026-12-11). | Adopted |
| D-11 | CLI uses stdlib `argparse`. | Adopted |
| D-12 | State machine transitions are validated in code (`state_machine.ALLOWED`) and logged to `events`. | Adopted |
| D-13 | Only the **Saved** tab of the jobs tracker is read, after confirming it is active; `in_saved` is cleared only after a complete scan with a known count. | Verified |
| D-14 | `resolve-apply` is a dry run unless `--click`; clicking Apply moves a job out of Saved. "Did you apply?" is answered Yes only after a verified submission (D-43). | Verified (Yes dialog not yet seen) |
| D-15 | Pacing: random waits, `--slow`, daily page-load cap, per-run cap; stop on 429/999 or a challenge. Rate limiting, not evasion. | Adopted |
| D-16 | Tracker DOM: tab pills "Saved · N" (since Dec 2026 inside an open shadow root, see D-47), cards `a[href=/jobs/view/<id>/]`, `Next` button, 10 per page. | Adopted |
| D-17 | Login guard fails closed: no tabs and no signed-in navigation means BLOCKED. | Verified |
| D-18 | Universal Form Engine: extract, rules to intents, plan `form-plan/1`, validator, deterministic executor. | Adopted |
| D-19 | A planner LLM sees only form structure, never profile values; page text is untrusted (D-41 is the approved exception for drafting). | Adopted |
| D-20 | Auto-submit on generic sites is promoted per host only after a fixture pass and 10 clean manual submissions; CAPTCHA, MFA and login walls always pause. | Adopted |
| D-21 | Out-of-list location or unclear/management seniority waits in AWAITING_DECISION for the user. | Verified |
| D-22 | `selection: all` changes selection only; every safety gate stays. | Awaiting |
| D-23 | Provider-agnostic LLM client (Gemini, Mistral) over stdlib HTTPS; key in macOS Keychain; cached; rules fallback on quota. | Verified |
| D-24 | Explainable scoring: sub-scores for skills, seniority, domain, work mode, LLM fit and focus, normalised; no core skill caps the total. | Adopted |
| D-25 | No Apply button: "no longer accepting" is closed (SKIPPED_FILTER); "Applied N days ago" is ALREADY_APPLIED. A job found closed during `agent apply` also ends SKIPPED_FILTER (v0.9.3). | Closed wording verified; apply path pending |
| D-26 | Focus preferences affect ranking and threshold only, never eligibility. | Adopted |
| D-27 | Location matching is country-wide with aliases; list edits reject unknown entries unless `--keep-unknown`. | Verified |
| D-28 | Personal data only in `profile.yaml` and `answers.yaml` (mode 600). Answers are a file, not a DB table. | Adopted |
| D-29 | Pay and relocation follow the job's country; a question naming another country is not answered (amended by D-34). | Adopted |
| D-30 | Intent catalogue. Legal, consent, signature and background fields are never auto-filled; work authorisation, pay, EEO, contact and resume only from the profile; fill needs confidence >= 0.8. | Adopted |
| D-31 | `form fill` is a state-neutral dry run: never Submit/Next/Autofill; only Greenhouse without `--any-host`; fields are read back; drift aborts. | Verified |
| D-32 | No guessed skill years or EEO answers; resume chosen by keyword among approved PDFs. | Adopted |
| D-33 | Wizards re-ask invalid input and save all-or-nothing. | Adopted |
| D-34 | One `authorized_countries` list; any other country is "not authorised, sponsorship needed"; list unset means ask. | Verified |
| D-35 | Multi-country jobs: country-specific questions are asked unless they name exactly one job country. | Verified |
| D-36 | Shared banner/section output (`engine/render.py`); every table has a header row; `--json` has no banners. | Adopted |
| D-37 | Yes/no skill questions answered from claimed skills and typed years ("or" needs one, "and" all, "expert" 5+ years); never a guessed No. | Verified |
| D-38 | Similar-question reuse with stdlib matching: auto at >= 0.90 (0.95 essays) with identical numbers, negations and names; 0.65+ only suggested. | Verified |
| D-39 | `--ask`: unknown fields asked in the terminal and typed by a second pass; optionally remembered; never legal/consent/signature/background/files. | Verified |
| D-40 | `--learn`: reads every field (dropdowns without clicking, with a before/after fingerprint); typed values read only on Enter and saved only after confirmation; changed free-text answers offered for replacement. | Verified |
| D-41 | `--ai`: one LLM call drafts remaining answers; the user approves each. Sends questions, work history, education, skills, projects, redacted resume text, similar answers and job title/company; never identity, contact, links, pay, authorisation, EEO or legal. Ungrounded or non-option drafts are dropped. | Verified |
| D-42 | Projects, redacted resume text and LLM-suggested profile questions. | Verified |
| D-43 | `agent apply`: tracked attempts and submission verification. The user presses Submit; the agent never clicks it. It watches the page and its iframes for a confirmation (phrase set + form gone), then SUBMITTED to VERIFIED with evidence (screenshot, matched wording, URL without query). Outcomes: VERIFIED, SUBMITTED_UNVERIFIED (user says yes, page unclear; LinkedIn untouched), PENDING_INFORMATION, IN_PROGRESS with reason, FAILED, BLOCKED, SKIPPED_FILTER (closed). Every try is a row in `attempts`. Since v0.9.2 it clicks Apply on the LinkedIn job page first, then after VERIFIED answers "Did you apply?" = Yes; `--no-linkedin` skips LinkedIn. | Verified (Yes dialog not yet seen) |
| D-44 | One matching module (`engine/matching.py`): normalised phrase sets with exact + fuzzy search that report what matched, and one question-similarity verdict (auto / suggest / none). New wording is added to a list, not a new regex. | Verified |
| D-45 | AI skip list: questions an LLM cannot know (website, portfolio, pronouns, address, referral...) are not sent to the model; optional close matches skipped silently, weaker or required ones ask the user. Built-ins plus the user's `skip_questions.yaml`. | Verified |
| D-46 | Auto-submit is staged for v0.10.0: opt-in per ATS behind gates, using `mode: automatic`, `auto_submit` and `auto_submit_enabled_ats`. Until then automatic mode stops at consent boxes and CAPTCHA. | Planned |
| D-47 | Saved-tab detection survives LinkedIn markup changes: search open shadow roots and iframes, poll up to 12 s, accept several label forms, keep pills without a layout box. Still fails closed. Every "not found" error prints what the page shows (no job data) so one paste is enough to fix a change. | Verified |
| D-48 | Jobs from links: `agent add-job` and `agent apply --url`. A LinkedIn job link becomes a DISCOVERED job with the real id; an employer link becomes a READY job with id `ext-<hash of URL without query>` that never touches LinkedIn. Company careers pages embedding a Greenhouse board (`gh_jid=`) are supported by waiting for the iframe. | Verified |
| D-49 | Repo guardrails and review (Dec 2026): `.claude/settings.json` permissions and hooks, one personal-data scan (`scripts/scan_personal.py`) used by CI, git hook and Claude hook with a local-only blocklist, import contract for `engine/`, a read-only `reviewer` subagent, PRs into `main` with `check` required. | Adopted |
| D-50 | Design standards (`docs/STANDARDS.md`): SOLID, dependency injection and the listed patterns where they remove a real branch or duplication; pure logic stays functions; Protocol by default, abstract base class for shared code or fail-at-instantiation. | Adopted |
| D-51 | One changelog per milestone: `CHANGELOG.md` holds the current milestone; closed milestones move to `docs/changelog/mN.md`. This file is the only decision record. | Adopted |
| D-52 | Automatic PR review (Dec 2026): two jobs. The Claude job only reads (Read, Grep, Glob, WebSearch, WebFetch on a fixed host list enforced by a fail-closed hook), has no shell or write tool and returns schema-checked JSON; the post job has no Claude token and posts one COMMENT review after `scripts/review_post.py` validates and sanitises it. The workflow passes its own `github_token`, so it need not be on `main`. One shared rubric (`.claude/review-rubric.md`) serves `/review-pr`, the `reviewer` agent and the action. Bot reviews are advice: `/address-review` acts only on the owner's account. Lookups of dependencies are mandatory. | Adopted |
| D-53 | Documentation drift is checked by script, not memory: `scripts/docs_check.py` (in pytest and CI) fails on unnamed tooling, unknown D-xx, dead doc paths, a version missing from the changelog and guardrail files the CI warning misses, and prints the docs a change usually needs. The project tracker stays manual. All workflow Actions are pinned to SHAs with a read-only token (`tests/test_workflows.py`). | Adopted |
| D-54 | Bot review trust: `/address-review N --bot` reads the automatic review only when `pr_guard.py` verifies its provenance (marker, run line written by `review_post.py`, live head sha, finished successful `review.yml` run, `review.yml` unchanged against base). The text stays advice that is re-proved in the code; requests inside it are ignored. The `review` label re-runs the review and removes itself; other labels cannot cancel a run. | Adopted |
