# tests/

The rules in the root `CLAUDE.md` apply here. This file adds folder specifics only.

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
- Rules for `scripts/verify_*.sh` and runbooks are in `.claude/commands/verify-guide.md`.
