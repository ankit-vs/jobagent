# Development notes (for developers and coding agents)

Rules are in `CLAUDE.md`, layers and recipes in `docs/ARCHITECTURE.md`, standards in
`docs/STANDARDS.md`, release format in `docs/RELEASE.md`, trust model in `docs/SECURITY.md`. This file
holds what those do not: where to look, the vocabulary, how to debug a live failure, and the quirks
of working in a cloud sandbox.

## Where to look
| You want to change or find | Start in |
|---|---|
| What a form question means (label to intent) | `engine/rules.py`, `engine/intents.py` |
| What value an intent gets, or when to ask | `engine/values.py` (`Resolver`) |
| Wording lists (confirmations, skip list, phrases) | `engine/matching.py` and the module that registers the set |
| Whether a page confirms a submission | `engine/submission.py`, `cli_apply.decide_outcome` |
| A LinkedIn page selector or page script | `browser/selectors.py` and the page's own module in `browser/` |
| A job's allowed state changes | `state_machine.ALLOWED` (generated table in `docs/SCHEMA.md`) |
| Filters and scoring | `engine/analyzer.py`, `scoring.py`, `locations.py`, `seniority.py` |
| What leaves the machine (LLM) | `engine/llm_answers.py` (`redact`), `llm/` |
| A new command | `cli_*.py` and `docs/ARCHITECTURE.md` "Add a CLI command" |
| Why something is the way it is | `docs/DECISIONS.md`; D-xx in a code comment points there |

## Vocabulary
- **Intent**: the kind of question a form field asks (`group.name`), found by `rules.match_field`.
- **Resolver**: turns an intent into a verified value with a source reference, or raises `_Ask`.
- **Source reference**: where a value came from (`profile:pay[United Kingdom]`, `q:...`, `typed:terminal`).
  Plans and logs carry these, never the values.
- **Plan** (`form-plan/1`): the validated list of what to type where; the executor only follows it.
- **Adapter**: per-ATS code (`ats/`) that finds and opens the form; `fill_allowed` gates filling.
- **Attempt**: one `agent apply` try for a job (`attempts` table) with an outcome and a reason.
- **Run**: one CLI invocation that opens Chrome (`runs/<run_id>/run.log`, lock, STOP file).
- **Pacing**: waits and page caps for LinkedIn actions (`config.json` `pacing`); never weakened.
- **VERIFIED** means the page showed its own confirmation; **SUBMITTED_UNVERIFIED** means only the
  user said yes. Only VERIFIED jobs are answered "Yes" to LinkedIn's "Did you apply?".
- **Job ids**: LinkedIn jobs use LinkedIn's id; employer links use `ext-<hash of URL without query>`.

## When a live run fails
What only a live run on the Mac can verify: anything in `browser/`, LinkedIn markup, real employer
forms, Chrome behaviour. The sandbox cannot reach them, so say so and do not claim a fix works.
1. `agent --version`, the branch and `agent doctor` first.
2. The newest `~/.job-agent/runs/<run_id>/run.log` (last 50 lines), plus a screenshot for page issues.
3. `agent snapshot saved|job|form` saves a diagnostic dump without values for selector work.
4. Fix the smallest thing, add a regression test (a synthetic page under `tests/fixtures/` for
   browser code), and add an `agent doctor` check if the failure could recur.

## Working in a cloud sandbox (coding agents)
- The clone is shallow and a plain fetch can leave a stale remote ref: fetch the branch explicitly,
  `git fetch origin +refs/heads/B:refs/remotes/origin/B`, and push with `git -c push.negotiate=true push`.
- `gh pr create` can fail (GraphQL is blocked): use `gh api repos/ankit-vs/jobagent/pulls -f title=...
  -f head=... -f base=... -f body=...`. Deleting branches is refused; the owner does it.
- Review text is read and answered only through `scripts/pr_guard.py` (raw `gh` access is blocked).
- Python in the sandbox may be newer than the user's 3.12: test argparse-sensitive code on 3.12.
- No employer or Google hosts; WebFetch refuses some sites (for example `robots.txt` blocks), so say
  "unverified" instead of guessing.
- Never use the real `~/.job-agent`; tests use the `home` / `conn` fixtures.

## Documentation stays in step
`scripts/docs_check.py` runs inside `pytest` (so in `check.sh` and CI): every script, hook, command,
agent and workflow must be named in `CLAUDE.md` or `docs/ARCHITECTURE.md`, every D-xx must exist,
every repo path in backticks must exist, `CHANGELOG.md` and `UPDATE_NOTES.md` must name `VERSION`,
and every guardrail file must be in the CI warning pattern. `check.sh` ends with the docs your
changes still seem to need, and the CI prints the same list on a pull request. The project tracker
(`plan/03-progress-tracker.md`, in the claude.ai Project) is the one thing no script can check.
