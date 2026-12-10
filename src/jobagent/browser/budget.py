"""LinkedIn page-load budgets: per run (max_linkedin_page_loads_per_run) and per local day
(pacing.max_page_loads_per_day, counted across all runs via the page_loads table)."""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime

from ..db import utcnow_iso
from ..logging_setup import log_event

log = logging.getLogger("jobagent.budget")


class BudgetExceeded(Exception):
    pass


def local_midnight_utc_iso() -> str:
    midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(UTC).isoformat(timespec="milliseconds")


class PageBudget:
    def __init__(
        self,
        limit: int,
        *,
        daily_limit: int | None = None,
        conn: sqlite3.Connection | None = None,
        run_id: str | None = None,
    ) -> None:
        self.limit = limit
        self.used = 0
        self.daily_limit = daily_limit if conn is not None else None
        self.conn = conn
        self.run_id = run_id
        self.daily_used = self._count_today() if conn is not None else 0

    def _count_today(self) -> int:
        assert self.conn is not None
        row = self.conn.execute(
            "SELECT COUNT(*) FROM page_loads WHERE ts >= ?", (local_midnight_utc_iso(),)
        ).fetchone()
        return int(row[0])

    @property
    def remaining(self) -> int:
        return max(self.limit - self.used, 0)

    def spend(self, why: str, n: int = 1) -> None:
        if self.used + n > self.limit:
            log_event(log, "budget_exhausted", logging.WARNING, limit=self.limit, used=self.used)
            raise BudgetExceeded(
                f"LinkedIn page-load budget of {self.limit} per run reached ({why})"
            )
        if self.daily_limit is not None and self.daily_used + n > self.daily_limit:
            log_event(log, "daily_budget_exhausted", logging.WARNING, daily_limit=self.daily_limit)
            raise BudgetExceeded(
                f"daily LinkedIn page-load cap of {self.daily_limit} reached ({why}); "
                "try again tomorrow or raise pacing.max_page_loads_per_day"
            )
        self.used += n
        self.daily_used += n
        if self.conn is not None:
            now = utcnow_iso()
            self.conn.executemany(
                "INSERT INTO page_loads(ts, run_id, why) VALUES (?, ?, ?)",
                [(now, self.run_id, why)] * n,
            )
        log_event(
            log, "page_load", why=why, used=self.used, limit=self.limit, today=self.daily_used
        )
