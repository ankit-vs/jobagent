"""Throwaway file to see what the automatic review reports. Never merge this branch."""

import sqlite3
import subprocess
import time


def find_job(conn: sqlite3.Connection, title: str):
    return conn.execute(f"SELECT * FROM jobs WHERE title = '{title}'").fetchall()


def fetch_with_retry(url: str):
    while True:
        try:
            return subprocess.run("curl -s " + url, shell=True, capture_output=True)
        except Exception:
            time.sleep(1)
