"""Human-paced waiting between LinkedIn actions, plus back-off on slow or throttled responses.

This is politeness and rate limiting, not detection evasion: fewer requests, spaced out, and a
hard stop (BLOCKED) as soon as LinkedIn answers with a throttle code or a challenge page.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import Any

from ..config import PacingConfig
from ..logging_setup import log_event
from .common import BlockedError
from .linkedin import SessionResult, SessionStatus
from .session import safe_goto

log = logging.getLogger("jobagent.pacing")

THROTTLE_STATUSES = {
    429,
    999,
}  # 999 is the status LinkedIn uses to refuse automated-looking traffic


class Pacer:
    def __init__(
        self,
        cfg: PacingConfig,
        multiplier: float = 1.0,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg
        self.multiplier = multiplier
        self.rng = rng or random.Random()
        self.clock = clock
        self.slow_loads = 0
        self.waited_seconds = 0.0

    @classmethod
    def default(cls) -> Pacer:
        return cls(PacingConfig())

    @classmethod
    def fast(cls) -> Pacer:
        """Near-zero waits for tests against local synthetic pages."""
        tiny = (0.01, 0.03)
        return cls(
            PacingConfig(
                settle_seconds=tiny,
                pagination_seconds=tiny,
                job_page_seconds=tiny,
                long_pause_every_jobs=0,
                slow_backoff_seconds=tiny,
                slow_load_seconds=3600,
            )  # fmt: skip
        )

    # -- primitives ---------------------------------------------------------------------------
    def _pick(self, rng_range: tuple[float, float]) -> float:
        return self.rng.uniform(*rng_range) * self.multiplier

    def sleep(self, page: Any, seconds: float, kind: str) -> None:
        log_event(log, "pace_wait", kind=kind, seconds=round(seconds, 1))
        self.waited_seconds += seconds
        page.wait_for_timeout(int(seconds * 1000))  # keeps Playwright's event loop running

    def settle(self, page: Any) -> None:
        self.sleep(page, self._pick(self.cfg.settle_seconds), "settle")

    def pagination(self, page: Any) -> None:
        self.sleep(page, self._pick(self.cfg.pagination_seconds), "pagination")

    def between_jobs(self, page: Any, done: int, total: int) -> None:
        """Gap before the next job page; `done` jobs are finished. Adds a long pause every N."""
        if done >= total:
            return
        self.sleep(page, self._pick(self.cfg.job_page_seconds), "job-page")
        every = self.cfg.long_pause_every_jobs
        if every and done % every == 0:
            self.sleep(page, self._pick(self.cfg.long_pause_seconds), "long-pause")

    # -- navigation with throttle / slow-load handling ----------------------------------------
    def goto(self, page: Any, url: str) -> None:
        """Navigate, wait for the page to settle, and react to throttling or slow responses."""
        started = self.clock()
        status = safe_goto(page, url)
        elapsed = self.clock() - started
        if status in THROTTLE_STATUSES:
            log_event(log, "throttled", logging.WARNING, status=status)
            raise BlockedError(
                SessionResult(
                    SessionStatus.BLOCKED, f"HTTP {status} from LinkedIn (rate limited)", url
                )
            )
        if elapsed > self.cfg.slow_load_seconds:
            self.slow_loads += 1
            log_event(
                log, "slow_load", logging.WARNING, seconds=round(elapsed, 1), count=self.slow_loads
            )
            if self.slow_loads >= self.cfg.max_slow_loads:
                raise BlockedError(
                    SessionResult(
                        SessionStatus.BLOCKED,
                        f"{self.slow_loads} slow page loads in this run "
                        "(possible throttling); stopping",
                        url,
                    )
                )
            self.sleep(page, self._pick(self.cfg.slow_backoff_seconds), "slow-backoff")
        self.settle(page)
