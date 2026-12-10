"""Helpers shared by every CLI command module (one place for the common guard messages)."""

from __future__ import annotations

import sqlite3
import sys

from . import db
from .paths import Paths


def connect_ready(paths: Paths, min_schema: int = 1) -> sqlite3.Connection | None:
    """Open the database for a read/write command, or print why not and return None.

    The caller owns the connection (close it in a `finally`).
    """
    if not paths.db_file.exists():
        print("ERROR: no database yet. Run: agent init", file=sys.stderr)
        return None
    conn = db.connect(paths.db_file)
    if db.schema_version(conn) < min_schema:
        print("ERROR: database schema is old. Run: agent init", file=sys.stderr)
        conn.close()
        return None
    return conn
