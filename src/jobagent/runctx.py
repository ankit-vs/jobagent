"""RunContext: one agent run = lock + run folder + JSON log + DB row + STOP kill switch."""

from __future__ import annotations

import logging
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any

from . import __version__, db
from .lock import acquire_lock, release_lock
from .logging_setup import log_event, setup_run_logging, teardown_logging
from .paths import Paths, ensure_dirs

log = logging.getLogger("jobagent.run")


class StopRequested(Exception):
    """The STOP kill-switch file exists."""


def new_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


class RunContext:
    def __init__(self, paths: Paths, command: str, *, use_lock: bool = True) -> None:
        self.paths = paths
        self.command = command
        self.use_lock = use_lock
        self.run_id = new_run_id()
        self.run_dir: Path = paths.runs_dir / self.run_id
        self.screenshots_dir: Path = self.run_dir / "screenshots"
        self.conn: sqlite3.Connection | None = None
        self.status = "ok"
        self.reason: str | None = None
        self._handlers: list[logging.Handler] = []
        self._shots = 0
        self._locked = False

    # -- lifecycle -------------------------------------------------------------------
    def __enter__(self) -> RunContext:
        ensure_dirs(self.paths)
        cleared_stale = False
        if self.use_lock:
            cleared_stale = acquire_lock(self.paths.lock_file, self.run_id, self.command)
            self._locked = True
        try:
            self.screenshots_dir.mkdir(parents=True, exist_ok=True)
            self._handlers = setup_run_logging(self.run_dir, self.run_id)
            self.conn = db.connect(self.paths.db_file)
            db.migrate(self.conn)
            if self._locked:
                # we hold the lock, so any run still marked 'running' died without finalizing
                crashed = self.conn.execute(
                    "UPDATE runs SET status='crashed', finished_at=?, "
                    "reason='process ended without finalizing' WHERE status='running'",
                    (db.utcnow_iso(),),
                ).rowcount
                if crashed:
                    log_event(log, "recovered_crashed_runs", logging.WARNING, count=crashed)
            if cleared_stale:
                log_event(log, "cleared_stale_lock", logging.WARNING)
            self.conn.execute(
                "INSERT INTO runs(run_id, command, started_at, status, pid, version) "
                "VALUES (?,?,?,?,?,?)",
                (self.run_id, self.command, db.utcnow_iso(), "running", _pid(), __version__),
            )
            log_event(
                log,
                "run_started",
                command=self.command,
                version=__version__,
                run_dir=str(self.run_dir),
            )
        except BaseException:
            self._cleanup()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if exc_type is None:
            pass
        elif issubclass(exc_type, StopRequested):
            self.status, self.reason = "stopped", "STOP file present"
        elif issubclass(exc_type, KeyboardInterrupt | SystemExit):
            self.status, self.reason = "interrupted", exc_type.__name__
        else:
            self.status, self.reason = "failed", f"{exc_type.__name__}: {exc}"
            log.error("run_failed", exc_info=exc or True, extra={"fields": {}})
        try:
            if self.conn is not None:
                self.conn.execute(
                    "UPDATE runs SET status=?, reason=?, finished_at=? WHERE run_id=?",
                    (self.status, self.reason, db.utcnow_iso(), self.run_id),
                )
            log_event(log, "run_finished", status=self.status, reason=self.reason)
        finally:
            self._cleanup()

    def _cleanup(self) -> None:
        try:
            if self.conn is not None:
                self.conn.close()
                self.conn = None
        finally:
            teardown_logging(self._handlers)
            self._handlers = []
            if self._locked:
                release_lock(self.paths.lock_file, self.run_id)
                self._locked = False

    # -- helpers ----------------------------------------------------------------------
    def set_result(self, status: str, reason: str | None = None) -> None:
        self.status, self.reason = status, reason

    def check_stop(self) -> None:
        """Call between every step: raises StopRequested if ~/.job-agent/STOP exists."""
        if self.paths.stop_file.exists():
            log_event(log, "stop_requested", logging.WARNING, stop_file=str(self.paths.stop_file))
            raise StopRequested(str(self.paths.stop_file))

    def screenshot(self, page: Any, name: str, full_page: bool = False) -> Path | None:
        """Best-effort screenshot into the run folder. Never raises."""
        self._shots += 1
        path = self.screenshots_dir / f"{self._shots:03d}-{name}.png"
        try:
            page.screenshot(path=str(path), **({"full_page": True} if full_page else {}))
        except Exception as e:  # noqa: BLE001 - evidence capture must not break the run
            log_event(log, "screenshot_failed", logging.WARNING, name=name, error=str(e))
            return None
        log_event(log, "screenshot", name=name, path=str(path))
        return path


def _pid() -> int:
    import os

    return os.getpid()
