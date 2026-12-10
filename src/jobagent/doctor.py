"""agent doctor: environment and state checks with PASS/WARN/FAIL and a fix hint."""

from __future__ import annotations

import importlib.metadata
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import db
from .browser.profile_lock import find_profile_processes, stale_singleton_lock
from .config import Config, ConfigError, load_config, resolve_user_data_dir
from .engine.render import banner, rule
from .lock import lock_state
from .paths import Paths

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

MAC_CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
)


@dataclass
class CheckResult:
    name: str
    status: str
    detail: str
    hint: str = ""


def find_chrome() -> str | None:
    for p in MAC_CHROME_PATHS:
        if Path(p).exists():
            return p
    for name in ("google-chrome", "google-chrome-stable", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def chrome_version(path: str) -> str:
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or "unknown version"
    except Exception:  # noqa: BLE001
        return "version unknown"


def _check_python() -> CheckResult:
    v = sys.version_info
    ok = v >= (3, 12)
    return CheckResult(
        "python",
        PASS if ok else FAIL,
        f"Python {v.major}.{v.minor}.{v.micro}",
        "" if ok else "Use Python 3.12+ (brew install python@3.12)",
    )


def _check_platform() -> CheckResult:
    if sys.platform != "darwin":
        return CheckResult(
            "platform", WARN, f"{sys.platform} {platform.machine()} (target is macOS arm64)"
        )
    arm = platform.machine() == "arm64"
    return CheckResult(
        "platform",
        PASS if arm else WARN,
        f"macOS {platform.mac_ver()[0]} {platform.machine()}",
        "" if arm else "Python runs under Rosetta (x86_64); use a native arm64 Python",
    )


def _check_playwright() -> CheckResult:
    try:
        pw = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        return CheckResult("playwright", FAIL, "not installed", "pip install -e .")
    return CheckResult(
        "playwright", PASS, f"playwright {pw} (uses system Chrome; no browser download needed)"
    )


def _check_chrome() -> CheckResult:
    chrome = find_chrome()
    if chrome:
        return CheckResult("chrome", PASS, f"{chrome_version(chrome)} at {chrome}")
    return CheckResult(
        "chrome", FAIL, "Google Chrome not found", "Install Google Chrome from google.com/chrome"
    )


def _check_directories(paths: Paths) -> CheckResult:
    if not (paths.root.is_dir() and paths.runs_dir.is_dir()):
        return CheckResult("directories", FAIL, f"{paths.root} or runs/ missing", "Run: agent init")
    writable = _writable(paths.root)
    return CheckResult(
        "directories",
        PASS if writable else FAIL,
        f"{paths.root} (runs/ present)" if writable else f"{paths.root} not writable",
        "" if writable else "Fix permissions",
    )


def _check_config(paths: Paths) -> tuple[list[CheckResult], Config | None]:
    try:
        cfg = load_config(paths)
    except ConfigError as e:
        return [
            CheckResult("config", FAIL, str(e), "Fix or delete config.json, then run: agent init")
        ], None
    exists = paths.config_file.exists()
    where = "config.json" if exists else "defaults (no config.json)"
    out = [
        CheckResult(
            "config",
            PASS if exists else WARN,
            f"valid, mode={cfg.mode}, auto_submit={cfg.auto_submit} [{where}]",
            "" if exists else "Run: agent init",
        )
    ]
    if not cfg.filters.locations_allowed:
        out.append(
            CheckResult(
                "locations",
                WARN,
                "filters.locations_allowed is empty: no location filtering",
                "Run: agent init (fills your country list), or edit config.json",
            )
        )
    return out, cfg


def _check_run_lock(paths: Paths) -> CheckResult:
    state, info = lock_state(paths.lock_file)
    if state == "none":
        return CheckResult("run-lock", PASS, "no run in progress")
    if state == "held" and info:
        return CheckResult(
            "run-lock",
            WARN,
            f"run {info.run_id} active (pid {info.pid}, {info.command})",
            "Wait for it to finish, or 'agent stop' to halt it",
        )
    return CheckResult(
        "run-lock",
        WARN,
        "stale lock file (owner process is gone)",
        "Harmless: cleared automatically by the next run",
    )


def _check_stop_file(paths: Paths) -> CheckResult:
    if paths.stop_file.exists():
        return CheckResult(
            "stop-file",
            WARN,
            f"STOP file present: {paths.stop_file}",
            "Runs will refuse to proceed. Remove with: agent clear-stop",
        )
    return CheckResult("stop-file", PASS, "no STOP file")


def _check_chrome_profile(cfg: Config, paths: Paths) -> CheckResult:
    udd = resolve_user_data_dir(cfg, paths)
    pids = find_profile_processes(udd)
    if pids:
        return CheckResult(
            "chrome-profile",
            FAIL,
            f"Chrome already running on {udd} (pids {pids[:5]})",
            "Quit that Chrome (Cmd+Q) before login/check-session",
        )
    if stale_singleton_lock(udd):
        return CheckResult(
            "chrome-profile",
            WARN,
            f"stale Chrome SingletonLock in {udd}",
            "Harmless: Chrome clears it on next start",
        )
    note = "exists" if udd.exists() else "will be created on first login"
    return CheckResult("chrome-profile", PASS, f"{udd} free ({note})")


def run_checks(paths: Paths) -> list[CheckResult]:
    """Every check is its own small function; add a new one here."""
    config_results, cfg = _check_config(paths)
    results = [
        _check_python(),
        _check_platform(),
        _check_playwright(),
        _check_chrome(),
        _check_directories(paths),
        *config_results,
        _check_db(paths),
        _check_profile(paths),
        _check_run_lock(paths),
        _check_stop_file(paths),
    ]
    if cfg is not None:
        results.append(_check_chrome_profile(cfg, paths))
    return results


def _check_profile(paths: Paths) -> CheckResult:
    """M3: profile.yaml / answers.yaml exist, parse, and are private to the user."""
    from .profile.store import AnswerBank, ProfileError, load_profile

    if not paths.profile_file.exists():
        return CheckResult(
            "profile",
            WARN,
            "profile.yaml not created yet (needed to fill forms)",
            "Run: agent profile",
        )
    try:
        prof = load_profile(paths)
        AnswerBank.load(paths)
    except ProfileError as e:
        return CheckResult("profile", FAIL, str(e), "Fix the file or re-run: agent profile")
    mode = paths.profile_file.stat().st_mode & 0o077
    if mode:
        return CheckResult(
            "profile",
            WARN,
            "profile.yaml is readable by other users",
            f"chmod 600 {paths.profile_file}",
        )
    n = len(prof.resumes) if prof else 0
    return CheckResult("profile", PASS, f"profile.yaml valid, private ({n} resume variant(s))")


def _writable(path: Path) -> bool:
    probe = path / ".write-test"
    try:
        probe.write_text("x")
        probe.unlink()
        return True
    except OSError:
        return False


def _check_db(paths: Paths) -> CheckResult:
    if not paths.db_file.exists():
        return CheckResult("database", FAIL, f"{paths.db_file} not found", "Run: agent init")
    try:
        conn = db.connect(paths.db_file)
        try:
            ver = db.schema_version(conn)
            integrity = db.integrity_ok(conn)
            mode = db.journal_mode(conn)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        return CheckResult(
            "database", FAIL, f"cannot open: {e}", "Move the file aside and run: agent init"
        )
    if not integrity:
        return CheckResult(
            "database", FAIL, "integrity_check failed", "Restore from backup or recreate"
        )
    if ver != db.LATEST_VERSION:
        return CheckResult(
            "database", FAIL, f"schema v{ver}, expected v{db.LATEST_VERSION}", "Run: agent init"
        )
    if mode != "wal":
        return CheckResult(
            "database", WARN, f"schema v{ver} ok, journal_mode={mode} (expected wal)"
        )
    return CheckResult("database", PASS, f"schema v{ver} (latest), WAL, integrity ok")


def format_results(results: list[CheckResult]) -> str:
    lines = [banner("DOCTOR", "environment checks"), ""]
    for r in results:
        lines.append(f"[{r.status}] {r.name:<15} {r.detail}")
        if r.hint and r.status != PASS:
            lines.append(f"       -> {r.hint}")
    fails = sum(r.status == FAIL for r in results)
    warns = sum(r.status == WARN for r in results)
    lines.append(rule())
    lines.append(f"DOCTOR {'PASS' if fails == 0 else 'FAIL'} ({fails} failed, {warns} warnings)")
    return "\n".join(lines)
