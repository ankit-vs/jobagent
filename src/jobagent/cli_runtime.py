"""Shared command plumbing: exit codes, the guarded run wrapper, config, page limits."""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Any

from .browser.budget import BudgetExceeded, PageBudget
from .browser.common import BlockedError
from .browser.linkedin import SessionResult, SessionStatus
from .browser.pacing import Pacer
from .browser.profile_lock import ProfileInUse
from .browser.saved_jobs import ScanError
from .browser.session import BrowserLaunchError, NavigationError
from .config import (
    Config,
    ConfigError,
    load_config,
)
from .lock import AlreadyRunning
from .notify import notify
from .paths import Paths
from .runctx import RunContext, StopRequested

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NOT_LOGGED_IN = 2
EXIT_BLOCKED = 3
EXIT_STOPPED = 4
EXIT_LOCKED = 5

log = logging.getLogger("jobagent.cli")


def guarded(paths: Paths, command: str, body: Callable[[RunContext], int]) -> int:
    """Run `body` inside a RunContext and map the common failures to exit codes."""
    try:
        with RunContext(paths, command) as ctx:
            ctx.check_stop()
            try:
                return body(ctx)
            except BlockedError as e:
                return blocked(ctx, e.result)
            except (ScanError, BudgetExceeded) as e:
                ctx.set_result("failed", str(e))
                print(f"ERROR: {e}", file=sys.stderr)
                return EXIT_ERROR
    except AlreadyRunning as e:
        print(f"ALREADY RUNNING: {e}", file=sys.stderr)
        return EXIT_LOCKED
    except StopRequested:
        print(f"STOPPED: STOP file present at {paths.stop_file} (remove with: agent clear-stop)")
        return EXIT_STOPPED
    except ProfileInUse as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    except (BrowserLaunchError, NavigationError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_ERROR  # unreachable: `body` always returns inside the with-block


def config_for(paths: Paths) -> Config:
    return load_config(paths)


def blocked(ctx: RunContext, result: SessionResult) -> int:
    ctx.set_result("blocked", result.reason)
    if result.status is SessionStatus.NOT_LOGGED_IN:
        print("BLOCKED: not logged in to LinkedIn (login page shown). Run: agent login")
    else:
        print(f"BLOCKED: {result.reason}")
    print(f"  run: {ctx.run_id}  screenshots: {ctx.screenshots_dir}")
    notify("Job agent BLOCKED", result.reason)
    return EXIT_BLOCKED


def limits(cfg: Config, ctx: RunContext, slow: bool) -> tuple[PageBudget, Pacer]:
    budget = PageBudget(
        cfg.max_linkedin_page_loads_per_run,
        daily_limit=cfg.pacing.max_page_loads_per_day,
        conn=ctx.conn,
        run_id=ctx.run_id,
    )
    return budget, Pacer(cfg.pacing, multiplier=2.0 if slow else 1.0)


def first_page(context: Any) -> Any:
    return context.pages[0] if context.pages else context.new_page()


def short(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"
