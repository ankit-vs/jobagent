"""API key storage in the macOS Keychain (never in files, config or logs).

Lookup order: env JOBAGENT_LLM_API_KEY (handy for tests/CI), then the Keychain item
service=jobagent-<provider>, account=api-key. The key is never printed or logged.
"""

from __future__ import annotations

import os
import subprocess

ACCOUNT = "api-key"
ENV_VAR = "JOBAGENT_LLM_API_KEY"


def service_name(provider: str) -> str:
    return f"jobagent-{provider}"


def get_key(provider: str) -> str | None:
    env = os.environ.get(ENV_VAR)
    if env:
        return env.strip()
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service_name(provider),
             "-a", ACCOUNT, "-w"],
            capture_output=True, text=True, timeout=15, check=False,
        )  # fmt: skip
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None  # not macOS
    key = out.stdout.strip()
    return key if out.returncode == 0 and key else None


def set_key_interactive(provider: str) -> int:
    """Let macOS `security` prompt for the key itself (nothing passes through our argv or logs)."""
    cmd = [
        "security",
        "add-generic-password",
        "-U",
        "-s",
        service_name(provider),
        "-a",
        ACCOUNT,
        "-w",
    ]
    return subprocess.run(cmd, check=False).returncode


def delete_key(provider: str) -> int:
    cmd = ["security", "delete-generic-password", "-s", service_name(provider), "-a", ACCOUNT]
    return subprocess.run(cmd, capture_output=True, check=False).returncode
