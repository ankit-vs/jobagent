# tests/ and verification scripts

- Use the `home` / `conn` fixtures (they point `JOBAGENT_HOME` at a tmp dir). Never read or write
  the real `~/.job-agent`. No real personal values anywhere (the scan blocks them).
- Use `db.LATEST_VERSION`, never a hard-coded schema number. Add a migrate-from-previous test with
  every migration.
- Tests that write job events must pass `run_id=None`: `events.run_id` is a foreign key to `runs`.
- `addopts = -q` is set, so do not parse pytest's last output line; check the exit code.
- Do not rely on argparse mixing optional positionals with options; test with Python 3.12 (the
  user's version), not only the sandbox's.
- Browser tests run only with `JOBAGENT_BROWSER_TESTS=1` on synthetic pages in `fixtures/`. The
  fixtures are synthetic until the user supplies real snapshots (never commit those).
- A `scripts/verify_*.sh` step must FAIL when it examined nothing: assert an outcome (fields
  verified > 0, no PLAN PROBLEM), not just "the command exited 0".
- A live check needs an open job (closed postings end SKIPPED_FILTER): keep a fresh link ready.
- In runbooks for the user's zsh: quote URLs containing `?` or `#`, and always write `agent apply`
  (a bare `apply` is a macOS command).
