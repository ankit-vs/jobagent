---
description: Read the open review comments on a PR, fix each one, reply, and resolve the thread
argument-hint: <PR number>
---
Address the open review comments on pull request $ARGUMENTS. Running this command is the user's
request to commit and push to the PR's branch (never to `main`).

1. Check out the PR branch and fetch it explicitly. List unresolved review threads:
   `gh api repos/ankit-vs/jobagent/pulls/N/comments` for the comments and, in cloud sessions,
   `gh api repos/ankit-vs/jobagent/pulls/N/ccr/review_threads` for thread state (GraphQL
   `reviewThreads` elsewhere).
2. For each unresolved thread decide: fix, disagree, or unclear. If a comment is unclear or the fix
   involves an architecture or business-logic choice, ask the user first and leave the thread open.
   If you disagree, reply with the reason and leave the thread open for the user.
3. Fix each accepted comment as its own small commit following `docs/STANDARDS.md` and
   `docs/RELEASE.md` (message `chore: address review: <summary>`, or the version prefix when the
   branch is a versioned milestone). Add or update tests. Run `bash scripts/check.sh` and
   `python scripts/scan_personal.py` before pushing.
4. Push the branch. Then, for each fixed comment, reply with the commit sha
   (`gh api repos/ankit-vs/jobagent/pulls/N/comments/ID/replies -f body=...`) and resolve the thread
   (`POST .../pulls/N/ccr/comments/ID/resolve` in cloud sessions, `resolveReviewThread` elsewhere).
5. Report: fixed, disagreed, waiting on the user, and what was NOT verified.
