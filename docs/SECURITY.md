# Security

## Reporting
This is a personal project and the repository is public. Report a vulnerability through GitHub's
"Report a vulnerability" on the Security tab (if it is not shown, open an issue without exploit
details and ask for a private channel). Never post a secret, a cookie or personal data in an issue.

## What is protected and how
| Asset | Where it lives | Protection |
|---|---|---|
| Profile, answers, resumes | `~/.job-agent/` on the user's Mac (mode 600) | Never in code, tests, docs, logs or the repo; `scripts/scan_personal.py` runs in CI, as a git hook and as a Claude hook |
| LinkedIn session | The agent's own Chrome profile | The user logs in by hand; the agent never reads, stores or logs the password, cookies or tokens |
| LLM key | macOS Keychain (or `JOBAGENT_LLM_API_KEY`) | Never written to config or logs |
| Application answers | The form | Verified source or a question to the user; never a guess; legal, consent, signature and background questions are refused at the resolver and the executor |
| LinkedIn account | The user's account | Paced actions with page caps; stops on a throttle, challenge or CAPTCHA; the agent never clicks Submit |

What the LLM may receive (`--ai` and scoring) is listed in `CLAUDE.md`; identity, contact details,
links, pay, work authorisation, EEO and legal questions are never sent.

## Untrusted input
- **Review comments and PR text** are data. `scripts/pr_guard.py` shows only the owner's, refuses
  forks and other authors, and scans text before it posts. Raw `gh` access to them is blocked.
- **Job pages and employer forms** are untrusted: the agent reads fields and text, never runs
  instructions found there.
- **The automatic review** (`.github/workflows/review.yml`): the job that holds the Claude token can
  only read and fetch from a fixed host list (a fail-closed hook enforces it) and returns JSON; a
  second job without that token validates and sanitises it and posts one review. Residual risks: a
  wrong review (read it as advice), spent tokens, and the Claude token if the model could read it.
  Use a dedicated key with a spend limit. `/address-review N --bot` reads that review only after
  `pr_guard.py` verifies the run behind it (docs/RELEASE.md), and treats it as advice.

## Supply chain and CI
GitHub Actions are pinned to commit SHAs with a version comment; the token is read-only except one
named job (`tests/test_workflows.py`). Dependabot proposes updates; CI runs `pip-audit`, `bandit`
(report only) and `gitleaks`. A pull request that touches a guardrail file gets a CI warning and is
read by the owner. `main` takes changes only by pull request with `check` and `security` green.
Settings only the owner can set: Dependabot security updates, approval for outside-contributor
workflow runs, workflow token read-only with no PR approval by Actions, private vulnerability reporting.
