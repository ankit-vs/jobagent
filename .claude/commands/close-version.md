---
description: Close a verified version: PR into main, tag, release notes. Only when the user has confirmed it passed.
argument-hint: <version, e.g. 0.9.5>
---
Only run this after the user has confirmed version $ARGUMENTS passed on their Mac. If they have not,
stop and say so.

1. Confirm CI is green on the branch and the working tree is clean, and that
   `python scripts/docs_check.py` prints OK.
2. Open a pull request into `main` (`gh pr create`) with the checklist from the PR template. Ask the
   user to merge it (merge commit, not squash). Do not merge yourself and do not push to `main`.
3. After the merge: create the annotated tag `v$ARGUMENTS` on `main`, ask the user before pushing it,
   then create a GitHub Release from the tag using `UPDATE_NOTES.md` as the body.
4. If this closes a milestone: move that milestone's entries from `CHANGELOG.md` to
   `docs/changelog/mN.md`, fold the as-built notes into the spec, and ask about the next milestone.
5. Tell the user which project docs need updating (tracker, README, open questions).
