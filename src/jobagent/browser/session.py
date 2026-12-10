"""Launch the dedicated Chrome profile with Playwright (persistent context)."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..config import Config, resolve_user_data_dir
from ..logging_setup import log_event
from ..paths import Paths
from .profile_lock import ProfileInUse, find_profile_processes

log = logging.getLogger("jobagent.browser")


class BrowserLaunchError(Exception):
    pass


class NavigationError(Exception):
    pass


def safe_goto(page: Any, url: str, timeout_ms: int = 45_000) -> int | None:
    """page.goto with network errors/timeouts as NavigationError; returns the HTTP status."""
    from playwright.sync_api import Error as PlaywrightError

    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    except PlaywrightError as e:
        first = str(e).splitlines()[0] if str(e) else type(e).__name__
        raise NavigationError(f"could not load {url}: {first}") from e
    return response.status if response is not None else None


def _wait_for_profile_free(user_data_dir: Path, wait_s: float = 10.0) -> list[int]:
    """Chrome from the previous command can still be shutting down: give it a moment."""
    pids = find_profile_processes(user_data_dir)
    deadline = time.monotonic() + wait_s
    while pids and time.monotonic() < deadline:
        time.sleep(0.5)
        pids = find_profile_processes(user_data_dir)
    return pids


@contextmanager
def launch_agent_chrome(cfg: Config, paths: Paths) -> Iterator[Any]:
    """Yield a Playwright persistent BrowserContext on the dedicated profile.

    The context is always closed cleanly so cookies are flushed to disk (login persistence).
    """
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    user_data_dir = resolve_user_data_dir(cfg, paths)
    user_data_dir.mkdir(parents=True, exist_ok=True)
    pids = _wait_for_profile_free(user_data_dir)
    if pids:
        raise ProfileInUse(user_data_dir, pids)

    with sync_playwright() as pw:
        try:
            context = pw.chromium.launch_persistent_context(
                str(user_data_dir),
                channel=cfg.browser.channel,
                headless=cfg.browser.headless,
                no_viewport=True,
                args=["--no-first-run", "--no-default-browser-check"],
            )
        except PlaywrightError as e:
            raise BrowserLaunchError(
                f"could not start Chrome (channel={cfg.browser.channel}): {str(e).splitlines()[0]}"
            ) from e
        log_event(
            log, "chrome_launched", user_data_dir=str(user_data_dir), channel=cfg.browser.channel
        )
        try:
            yield context
        finally:
            try:
                context.close()
                log_event(log, "chrome_closed")
            except Exception as e:  # noqa: BLE001 - already closed by the user is fine
                log_event(log, "chrome_close_note", logging.DEBUG, detail=str(e).splitlines()[0])
