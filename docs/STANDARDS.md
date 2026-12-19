# Coding standards and design principles

The rubric for writing code here and for the `reviewer` subagent. Layering and project rules are in
`CLAUDE.md`; recipes for extending the agent are in `docs/ARCHITECTURE.md`. If a standard here
conflicts with a safety rule in `CLAUDE.md`, the safety rule wins.

## Gate
`bash scripts/check.sh` must pass: ruff check, ruff format, mypy, import contract (`lint-imports`),
pytest. Complexity limit 20 is a ratchet: never raise it. Every fix or feature has a test. New code
is typed; pydantic for data that crosses a boundary (files, LLM replies, page data).

## Design approach
Object-oriented where it earns its place, functional where it is simpler.
- **Pure logic stays functions** (`engine/` works on snapshot dicts). That is why it is easy to test.
  Do not wrap it in classes.
- **Use a class** when there is state, identity or lifecycle (a browser session, a repository, a
  run), or several interchangeable implementations behind one contract.
- **SOLID:** one reason to change per module or class; extend by adding an implementation, not by
  editing a branch ladder; callers depend on a contract, not a concrete class; small interfaces.
- **No singletons and no module-level mutable state.** Anything with state is created once at the
  entry point (`cli*`) and passed in.
- **Patterns only where they remove a real branch or duplication.** A pattern added for show is a
  defect. Name the pattern in the docstring only when it helps the reader.

## Protocol or abstract base class
- Define a contract with `typing.Protocol` when implementations are unrelated, come from other
  packages, or are test fakes. Nothing needs to inherit; mypy checks the shape. Default choice for
  Strategy, Repository and Adapter contracts.
- Use an abstract base class (`abc.ABC`) or a plain base class when related classes **share
  concrete code** (a template method such as the ATS adapter's common steps), or when a missing
  method must fail at instantiation, not at first use.
- Prefer composition over inheritance. Keep hierarchies at most two levels deep.
- Value objects: frozen dataclasses or pydantic models, not dicts passed around.

## Patterns and where they fit here
| Pattern | Use in this codebase |
|---|---|
| Adapter | ATS adapters (`ats/`); LinkedIn page access behind an interface |
| Factory / registry | Adapter lookup by detected ATS; LLM client by provider |
| Strategy | Matching, submission verification per ATS, pacing policy, LLM provider |
| Chain of responsibility | The resolver's ordered sources: profile, answer bank, skills, similar question |
| Decorator | Cross-cutting: pacing, budgets, `_guarded`, retries, logging (decorators or context managers) |
| Repository | `repo.py` as repository classes behind Protocols; in-memory fakes for tests |
| Dependency injection | Pass the DB connection, clock, LLM client, browser session and config in; compose once at the CLI entry point |

## Migrating existing code
New and changed code follows this document. Existing modules move over one at a time, as their own
small versions with tests, `engine/` and `repo` first. Browser modules are refactored only with a
live check by the user, because the sandbox cannot verify them. Do not mix a refactor with a
feature in one version.

## Security
No personal values or secrets in code, tests, docs, logs or error messages (plans and logs carry
intents and source refs). Parameterised SQL only; the string-built queries bandit flags must use a
placeholder list built from `?`. No unsafe parsing of untrusted XML or URLs. Hashes used for ids
pass `usedforsecurity=False`. Dependencies are audited (`pip-audit`) and updated through reviewed
pull requests, never silently, because a Playwright update can break selectors.

## Review cadence
`/review` (diff mode) before a push; `/review audit` at each milestone close or when asked. For an
independent review, open a separate chat and run `/review-pr N`: it posts findings as PR review
comments. You read and edit them; then `/address-review N` in the development chat fixes each one,
replies with the commit and resolves the thread. Findings
are proposals: the user decides, and each accepted one is its own change with tests.
