"""Structured JSON logging: one JSON object per line in run.log, readable lines on stderr."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT_LOGGER = "jobagent"


def log_event(
    logger: logging.Logger, event: str, level: int = logging.INFO, **fields: object
) -> None:
    logger.log(level, event, extra={"fields": fields})


class _RunFilter(logging.Filter):
    def __init__(self, run_id: str) -> None:
        super().__init__()
        self.run_id = run_id

    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = self.run_id
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, object] = dict(getattr(record, "fields", {}) or {})
        data.update(
            ts=datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            level=record.levelname,
            run_id=getattr(record, "run_id", None),
            logger=record.name,
            event=record.getMessage(),
        )
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "fields", {}) or {}
        extra = " ".join(f"{k}={v}" for k, v in fields.items())
        ts = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        # tracebacks go to run.log only; the console stays one line per event
        return f"{ts} {record.levelname:<7} {record.getMessage()} {extra}".rstrip()


def setup_run_logging(run_dir: Path, run_id: str) -> list[logging.Handler]:
    """Attach file (JSON) and console handlers. Returns handlers so the caller can detach."""
    logger = logging.getLogger(ROOT_LOGGER)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    flt = _RunFilter(run_id)

    fh = logging.FileHandler(run_dir / "run.log", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(JsonFormatter())
    fh.addFilter(flt)

    ch = logging.StreamHandler(sys.stderr)
    ch.setLevel(logging.INFO)
    ch.setFormatter(ConsoleFormatter())
    ch.addFilter(flt)

    logger.addHandler(fh)
    logger.addHandler(ch)
    return [fh, ch]


def teardown_logging(handlers: list[logging.Handler]) -> None:
    logger = logging.getLogger(ROOT_LOGGER)
    for h in handlers:
        h.flush()
        h.close()
        logger.removeHandler(h)
