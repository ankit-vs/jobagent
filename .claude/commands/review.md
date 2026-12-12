---
description: Run the reviewer subagent (diff mode by default, or "audit")
argument-hint: [audit]
---
Use the `reviewer` subagent in $ARGUMENTS mode (diff mode if empty). Give it the current branch and
`origin/main` as the base. Show the user its report as a table. Do not fix anything yet: the user
decides which findings to act on, and each accepted finding becomes its own change with tests.
