import random

import pytest

from jobagent.browser.budget import BudgetExceeded, PageBudget
from jobagent.browser.common import BlockedError
from jobagent.browser.pacing import Pacer
from jobagent.config import PacingConfig


class Resp:
    def __init__(self, status):
        self.status = status


class FakePage:
    def __init__(self, status=200, clock=None, load_seconds=0.0):
        self.waits = []
        self.status = status
        self.clock = clock
        self.load_seconds = load_seconds

    def goto(self, url, **kw):
        if self.clock is not None:
            self.clock.t += self.load_seconds
        return Resp(self.status)

    def wait_for_timeout(self, ms):
        self.waits.append(ms / 1000)


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def pacer(cfg=None, mult=1.0, clock=None):
    return Pacer(cfg or PacingConfig(), mult, random.Random(1), clock or Clock())


def test_defaults_are_conservative():
    c = PacingConfig()
    assert c.pagination_seconds[0] >= 4 and c.job_page_seconds[0] >= 10
    assert c.long_pause_every_jobs == 5 and c.max_page_loads_per_day == 150


def test_waits_fall_inside_ranges_and_jitter():
    p, page = pacer(), FakePage()
    for _ in range(30):
        p.pagination(page)
    assert all(4 <= w <= 9 for w in page.waits)
    assert len({round(w, 2) for w in page.waits}) > 10  # random, not constant


def test_slow_flag_doubles_waits():
    page = FakePage()
    pacer(mult=2.0).pagination(page)
    assert 8 <= page.waits[0] <= 18


def test_between_jobs_has_long_pause_every_n_and_none_after_last():
    p, page = pacer(), FakePage()
    for done in range(1, 6):  # 5 job pages done, 6 total
        p.between_jobs(page, done, 6)
    long_pauses = [w for w in page.waits if w >= 30]
    assert len(long_pauses) == 1 and len(page.waits) == 6
    page.waits.clear()
    p.between_jobs(page, 6, 6)  # nothing after the last job
    assert page.waits == []


def test_goto_settles_after_load():
    page = FakePage()
    pacer().goto(page, "https://x.test")
    assert len(page.waits) == 1 and 3 <= page.waits[0] <= 5


@pytest.mark.parametrize("status", [429, 999])
def test_throttle_status_raises_blocked(status):
    with pytest.raises(BlockedError, match=f"HTTP {status}"):
        pacer().goto(FakePage(status=status), "https://x.test")


def test_slow_loads_back_off_then_stop():
    clock = Clock()
    cfg = PacingConfig(slow_load_seconds=10, max_slow_loads=3)
    p = pacer(cfg, clock=clock)
    page = FakePage(clock=clock, load_seconds=15)
    p.goto(page, "u")
    assert any(w >= 30 for w in page.waits)  # backoff + settle
    p.goto(page, "u")
    with pytest.raises(BlockedError, match="slow page loads"):
        p.goto(page, "u")
    assert p.slow_loads == 3


def test_fast_loads_never_count_as_slow():
    clock = Clock()
    p = pacer(clock=clock)
    page = FakePage(clock=clock, load_seconds=1)
    for _ in range(10):
        p.goto(page, "u")
    assert p.slow_loads == 0


@pytest.mark.parametrize("bad", [[5, 2], [-1, 3]])
def test_invalid_ranges_rejected(bad):
    with pytest.raises(ValueError):
        PacingConfig(pagination_seconds=bad)


def test_daily_cap_counts_across_runs(conn):
    b1 = PageBudget(50, daily_limit=5, conn=conn, run_id=None)
    for i in range(4):
        b1.spend(f"p{i}")
    b2 = PageBudget(50, daily_limit=5, conn=conn, run_id=None)  # a later run, same day
    assert b2.daily_used == 4
    b2.spend("p5")
    with pytest.raises(BudgetExceeded, match="daily"):
        b2.spend("p6")
    assert conn.execute("SELECT COUNT(*) FROM page_loads").fetchone()[0] == 5


def test_yesterdays_loads_do_not_count(conn):
    conn.execute("INSERT INTO page_loads(ts, why) VALUES ('2000-01-01T00:00:00.000+00:00', 'old')")
    assert PageBudget(10, daily_limit=5, conn=conn).daily_used == 0


def test_per_run_limit_still_applies_with_daily(conn):
    b = PageBudget(2, daily_limit=100, conn=conn)
    b.spend("a")
    b.spend("b")
    with pytest.raises(BudgetExceeded, match="per run"):
        b.spend("c")
