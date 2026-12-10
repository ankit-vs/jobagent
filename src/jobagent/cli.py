"""`agent` command line (stdlib argparse; see decision D-11). Commands live in cli_* modules."""

from __future__ import annotations

import argparse
import signal
import sys

from . import __version__
from .cli_admin import (
    cmd_check_session,
    cmd_clear_stop,
    cmd_doctor,
    cmd_init,
    cmd_login,
    cmd_selftest,
    cmd_status,
    cmd_stop,
)
from .cli_linkedin import cmd_jobs, cmd_resolve_apply, cmd_saved_jobs, cmd_sites, cmd_snapshot
from .cli_runtime import (  # noqa: F401  (exit codes are part of the CLI contract)
    EXIT_BLOCKED,
    EXIT_ERROR,
    EXIT_LOCKED,
    EXIT_NOT_LOGGED_IN,
    EXIT_OK,
    EXIT_STOPPED,
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent", description="LinkedIn Saved Jobs application agent")
    p.add_argument("--version", action="version", version=f"jobagent {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "init", help="create ~/.job-agent, config.json and migrate the database"
    ).set_defaults(fn=cmd_init)

    d = sub.add_parser("doctor", help="check the environment and local state")
    d.add_argument(
        "--launch", action="store_true", help="also launch and close Chrome on the agent profile"
    )
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_doctor)

    lg = sub.add_parser(
        "login", help="open the agent's Chrome profile at LinkedIn for a manual login"
    )
    lg.add_argument("--timeout", type=int, default=20, help="minutes to wait (default 20)")
    lg.set_defaults(fn=cmd_login)

    sub.add_parser(
        "check-session", help="fresh launch; confirm LinkedIn is logged in"
    ).set_defaults(fn=cmd_check_session)

    st = sub.add_parser("selftest", help="browser-free run for lock/STOP/log verification")
    st.add_argument("--steps", type=int, default=3)
    st.add_argument("--delay", type=float, default=1.0)
    st.set_defaults(fn=cmd_selftest)

    sj = sub.add_parser(
        "saved-jobs", help="read the Saved tab of LinkedIn's Jobs tracker into the DB"
    )
    sj.add_argument("--limit", type=int, default=None, help="stop after N jobs (testing)")
    sj.add_argument("--dry-run", action="store_true", help="read and print, write nothing")
    sj.add_argument(
        "--trust-saved-tab",
        action="store_true",
        help="skip the active-tab check (counts must then match exactly)",
    )
    sj.add_argument(
        "--slow", action="store_true", help="double every wait (use for first live runs)"
    )
    sj.set_defaults(fn=cmd_saved_jobs)

    jb = sub.add_parser("jobs", help="list jobs stored in the database")
    jb.add_argument("--state")
    jb.add_argument("--limit", type=int, default=20)
    jb.add_argument("--saved-only", action="store_true", help="only jobs currently in Saved")
    jb.add_argument("--stats", action="store_true", help="counts by state and ATS")
    jb.add_argument("--json", action="store_true")
    jb.set_defaults(fn=cmd_jobs)

    st = sub.add_parser("sites", help="employer/careers hosts seen so far and their ATS")
    st.add_argument("--json", action="store_true")
    st.set_defaults(fn=cmd_sites)

    ra = sub.add_parser("resolve-apply", help="find the employer apply URL + ATS for saved jobs")
    ra.add_argument("--limit", type=int, default=5)
    ra.add_argument("--job-id", action="append", help="LinkedIn job id (repeatable)")
    ra.add_argument(
        "--click",
        action="store_true",
        help="really click Apply (default is a dry run that only detects the button)",
    )
    ra.add_argument("--force", action="store_true", help="re-resolve jobs that already have a URL")
    ra.add_argument(
        "--slow", action="store_true", help="double every wait (use for first live runs)"
    )
    ra.set_defaults(fn=cmd_resolve_apply)

    sn = sub.add_parser("snapshot", help="save a diagnostic dump of a LinkedIn page for tuning")
    sn.add_argument("which", choices=["saved", "job", "form"])
    sn.add_argument("--job-id", action="append", help="LinkedIn job id (repeatable for 'form')")
    sn.add_argument("--host", help="'form': only this employer host (see 'agent sites')")
    sn.add_argument("--limit", type=int, default=3, help="'form': max pages (default 3)")
    sn.add_argument(
        "--slow", action="store_true", help="double every wait (use for first live runs)"
    )
    sn.set_defaults(fn=cmd_snapshot)

    from .cli_m2 import add_parsers as _add_m2

    _add_m2(sub)
    from .cli_setup import add_parsers as _add_setup

    _add_setup(sub)
    from .cli_form import add_parsers as _add_form
    from .cli_profile import add_parsers as _add_profile

    _add_profile(sub)
    _add_form(sub)
    from .cli_apply import add_parsers as _add_apply

    _add_apply(sub)

    sub.add_parser("stop", help="create the STOP kill-switch file").set_defaults(fn=cmd_stop)
    sub.add_parser("clear-stop", help="remove the STOP file").set_defaults(fn=cmd_clear_stop)

    s = sub.add_parser("status", help="show state: lock, STOP, DB, last run")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    return p


def main(argv: list[str] | None = None) -> int:
    # SIGTERM -> SystemExit so RunContext still releases the lock and closes Chrome
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
