# engine/ (pure logic on snapshot dicts)

No imports of `cli*` or Playwright (`lint-imports` enforces it). Three imports from `browser/`
exist already (`analyzer`, `executor`, `ufe`): do not add more.

- All wording and question matching goes through `matching.py` (D-44). Do not write ad-hoc
  regexes or `in` checks on label text elsewhere.
- Tables are printed with `render.table` (always with a header row); one record with `render.card`.
- The resolver returns a value with a source reference or raises `_Ask("reason")`. Never guess.
  Legal, consent, signature and background questions are refused at the resolver AND the executor.
- Plans and logs carry intents and source refs (`profile:pay[United Kingdom]`), never values.
- Job state changes only through `state_machine` (validated transitions, each logged as an event).
- Keep functions under ruff complexity 20; pure logic stays functions (`docs/STANDARDS.md`).
