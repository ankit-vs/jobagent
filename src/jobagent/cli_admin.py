"""Housekeeping commands: init, doctor, login, check-session, selftest, stop, status."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from . import db
from .browser.linkedin import SessionStatus, check_linkedin_session
from .browser.selectors import LINKEDIN_LOGIN_URL
from .browser.session import launch_agent_chrome, safe_goto
from .cli_runtime import (
    EXIT_BLOCKED,
    EXIT_ERROR,
    EXIT_NOT_LOGGED_IN,
    EXIT_OK,
    config_for,
    guarded,
    log,
)
from .config import (
    ConfigError,
    upgrade_config_file,
    write_default_config,
)
from .doctor import FAIL, WARN, format_results, run_checks
from .engine.render import banner, rule, section
from .lock import AlreadyRunning, lock_state
from .logging_setup import log_event
from .notify import notify
from .paths import Paths, ensure_dirs, get_paths
from .runctx import RunContext


def cmd_init(args: argparse.Namespace) -> int:
    paths = get_paths()
    ensure_dirs(paths)
    created = write_default_config(paths)
    upgrades = upgrade_config_file(paths)
    try:
        config_for(paths)
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    conn = db.connect(paths.db_file)
    try:
        applied = db.migrate(conn)
        ver = db.schema_version(conn)
    finally:
        conn.close()
    print(banner("INIT", "home folder, config and database"))
    print(f"home:      {paths.root}")
    print(f"config:    {paths.config_file} ({'created' if created else 'already exists, kept'})")
    for change in upgrades:
        print(f"           UPGRADED: {change} (previous file: config.json.bak)")
    print(
        f"database:  {paths.db_file} schema v{ver} "
        f"({'applied ' + str(applied) if applied else 'already up to date'})"
    )
    skills = paths.root / "skills.yaml"
    if not skills.exists():
        from .engine.skills import default_yaml

        skills.write_text(default_yaml(), encoding="utf-8")
        print(f"skills:    {skills} (created: edit it to match your real skills)")
    print(rule())
    print("INIT OK")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    paths = get_paths()
    results = run_checks(paths)
    if args.launch:
        results.append(_launch_check(paths))
    if args.json:
        print(json.dumps([r.__dict__ for r in results], indent=2))
    else:
        print(format_results(results))
    return EXIT_ERROR if any(r.status == FAIL for r in results) else EXIT_OK


def _launch_check(paths: Paths):
    from .doctor import PASS, CheckResult

    name = "chrome-launch"
    try:
        cfg = config_for(paths)
        with RunContext(paths, "doctor-launch") as ctx, launch_agent_chrome(cfg, paths) as context:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("about:blank")
            ctx.screenshot(page, "doctor-launch")
        return CheckResult(name, PASS, "launched the dedicated profile and closed it cleanly")
    except AlreadyRunning as e:
        return CheckResult(name, WARN, f"skipped: {e}")
    except Exception as e:  # noqa: BLE001
        return CheckResult(
            name,
            FAIL,
            str(e).splitlines()[0] if str(e) else type(e).__name__,
            "Check Chrome is installed and the profile is not open elsewhere",
        )


def cmd_login(args: argparse.Namespace) -> int:
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        cfg = config_for(paths)
        with launch_agent_chrome(cfg, paths) as context:
            page = context.pages[0] if context.pages else context.new_page()
            safe_goto(page, LINKEDIN_LOGIN_URL)
            print("A Chrome window opened on the agent's dedicated profile.")
            print("1) Log in to LinkedIn manually (including any verification/MFA).")
            print("2) When you see your feed, close the window (or press Cmd+Q).")
            print("(The agent never sees or stores your password.)")
            closed = {"v": False}
            context.on("close", lambda *_: closed.update(v=True))
            deadline = time.monotonic() + args.timeout * 60
            hinted = False
            while not closed["v"] and time.monotonic() < deadline:
                ctx.check_stop()
                pages = list(context.pages)
                if not pages:
                    break
                try:
                    if not hinted and any("linkedin.com/feed" in p.url for p in pages):
                        print("Login detected (feed page). You can close the window now.")
                        hinted = True
                    pages[-1].wait_for_timeout(1000)
                except Exception:  # noqa: BLE001 - window closed mid-poll
                    time.sleep(0.5)
            if time.monotonic() >= deadline:
                print(f"Timed out after {args.timeout} minutes; closing the window.")
        log_event(log, "login_finished")
        print("Login window closed. Next: agent check-session")
        return EXIT_OK

    return guarded(paths, "login", body)


def cmd_check_session(args: argparse.Namespace) -> int:
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        cfg = config_for(paths)
        print(banner("SESSION CHECK", "is the agent's Chrome logged in to LinkedIn?"))
        with launch_agent_chrome(cfg, paths) as context:
            result = check_linkedin_session(context, ctx)
        ctx.set_result(result.status.value.lower(), result.reason)
        print(rule())
        if result.status is SessionStatus.OK:
            print("SESSION OK")
            print(f"  run: {ctx.run_id}  screenshot: {ctx.screenshots_dir}")
            return EXIT_OK
        if result.status is SessionStatus.NOT_LOGGED_IN:
            print("NOT LOGGED IN: run 'agent login' and log in manually")
            print(f"  run: {ctx.run_id}  ({result.reason})")
            return EXIT_NOT_LOGGED_IN
        print(f"BLOCKED: {result.reason}")
        print(f"  run: {ctx.run_id}  see screenshot in {ctx.screenshots_dir}")
        notify("Job agent BLOCKED", result.reason)
        return EXIT_BLOCKED

    return guarded(paths, "check-session", body)


def cmd_selftest(args: argparse.Namespace) -> int:
    """Browser-free run used by verify_m0.sh to prove lock, STOP and logging behaviour."""
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        for i in range(1, args.steps + 1):
            ctx.check_stop()
            log_event(log, "selftest_step", step=i, of=args.steps)
            time.sleep(args.delay)
        print(f"SELFTEST OK run={ctx.run_id}")
        return EXIT_OK

    return guarded(paths, "selftest", body)


def cmd_stop(args: argparse.Namespace) -> int:
    paths = get_paths()
    ensure_dirs(paths)
    paths.stop_file.touch()
    print(f"STOP file created: {paths.stop_file} (running agents halt at the next step)")
    return EXIT_OK


def cmd_clear_stop(args: argparse.Namespace) -> int:
    paths = get_paths()
    existed = paths.stop_file.exists()
    paths.stop_file.unlink(missing_ok=True)
    print("STOP file removed" if existed else "no STOP file present")
    return EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    paths = get_paths()
    info: dict[str, Any] = {
        "root": str(paths.root),
        "runs_dir": str(paths.runs_dir),
        "stop_file": paths.stop_file.exists(),
        "schema_version": None,
        "runs": None,
        "jobs": None,
        "job_states": {},
        "last_run": None,
    }
    state, holder = lock_state(paths.lock_file)
    info["lock"] = (
        state if holder is None else {"state": state, "pid": holder.pid, "run_id": holder.run_id}
    )
    if paths.db_file.exists():
        conn = db.connect(paths.db_file)
        try:
            info["schema_version"] = db.schema_version(conn)
            if info["schema_version"]:
                info["runs"] = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
                info["jobs"] = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
                info["job_states"] = {
                    r["state"]: r["n"]
                    for r in conn.execute("SELECT state, COUNT(*) AS n FROM jobs GROUP BY state")
                }
                last = conn.execute("SELECT * FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
                if last:
                    info["last_run"] = {
                        "run_id": last["run_id"],
                        "command": last["command"],
                        "status": last["status"],
                        "reason": last["reason"],
                        "dir": str(paths.runs_dir / last["run_id"]),
                    }
        finally:
            conn.close()
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print(banner("STATUS", "agent home, lock and job counts"))
        print(section("AGENT"))
        for k in ("root", "runs_dir", "stop_file", "lock", "schema_version", "runs", "jobs"):
            print(f"  {k:<16} {info[k]}")
        print()
        print(section("JOB STATES", len(info["job_states"])))
        for k, v in sorted(info["job_states"].items(), key=lambda kv: -kv[1]):
            print(f"  {k:<22} {v:>5}")
        print()
        print(section("LAST RUN"))
        lr = info["last_run"]
        if lr:
            for k, v in lr.items():
                print(f"  {k:<16} {v}")
        else:
            print("  (no run yet)")
        print(rule())
    return EXIT_OK


# -- entry ---------------------------------------------------------------------------------
