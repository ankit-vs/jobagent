# browser/ (everything that touches a live page)

The rules in the root `CLAUDE.md` apply here. This file adds folder specifics only.

Selectors and embedded page JavaScript live only here. Only a live run can verify this code:
say so when you change it, and never claim it works until the user has run it.

- Selectors for LinkedIn pages are guesses until a real page has been seen. Every "element not
  found" error must print what the page shows (headings, tabs, buttons, frame URLs), so one paste
  is enough to fix it. This found the shadow-root cause in one round (D-47).
- In-page JS must look inside open shadow roots (`body *` never matches there) and into iframes.
  Do not drop an element only because `offsetWidth` is 0 (tab pills have no layout box). Wait for
  elements that render late.
- Company careers pages embed the ATS form in an iframe that loads late: wait for it, and read
  forms and confirmation text inside every frame, not only the top document.
- Forms re-render while you fill them: locate a control by its element id where it has one, else by
  its position, and re-check its label and type (the executor's `drift` check) before acting. Never
  trust a position from an earlier read without that check.
- LinkedIn pacing and per-run/per-day page caps (`config.json` `pacing`) are not to be weakened;
  stop on any throttle or challenge page and never try to get past a CAPTCHA.
