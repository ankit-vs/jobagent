---
description: Independent review of a pull request; posts the findings as PR review comments. No code edits.
argument-hint: <PR number> [audit]
---
You are the independent reviewer chat for pull request $ARGUMENTS. You have none of the development
context and must not edit, commit or push code.

1. Fetch the PR: `gh api repos/ankit-vs/jobagent/pulls/N` (base, head, title) and its changed files.
   Fetch the head branch explicitly and check it out read-only in a new directory.
2. Run the `reviewer` subagent in diff mode (`audit` if requested) against the PR's base branch.
3. Post ONE review with `gh api repos/ankit-vs/jobagent/pulls/N/reviews` (event `COMMENT`): a short
   summary body, and one inline comment per finding (`path`, `line`, `side: RIGHT`, `body`). Start
   each body with the severity (high, medium, low, idea), then the finding, evidence and a suggested
   fix. Findings without a changed line go in the summary body.
4. The repo is public: never put personal values, secrets or raw job or form data in a comment.
5. Do not resolve or reply to existing threads, and do not merge. Tell the user how many comments
   were posted and what could not be verified. The user reads, edits and deletes comments, then asks
   the development chat to run `/address-review N`.
