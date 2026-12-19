# engine/ (pure logic on snapshot dicts)

The rules in the root `CLAUDE.md` apply here (resolver, intents and refs, state machine, matching).
This file adds folder specifics only.

- No imports of `cli*` or Playwright (`lint-imports` enforces it). Three imports from `browser/`
  exist already (`analyzer` -> `browser.selectors`, `executor` and `ufe` -> `browser.form_extract`):
  do not add more.
- Tables and records are printed by the `cli_*` modules through `render.table` and `render.card`
  (see `docs/ARCHITECTURE.md`).
- Keep functions at ruff complexity 20 or below (C901 `max-complexity = 20`); pure logic stays
  functions (`docs/STANDARDS.md`).
