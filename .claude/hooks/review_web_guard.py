#!/usr/bin/env python3
"""PreToolUse hook for the review GitHub Action: WebFetch only to the reference hosts.

Claude Code can fetch some sites without a prompt whatever `--allowedTools` says, so the list in the
workflow is not a limit by itself. This hook is: exit 2 blocks the fetch. It fails closed (a bad or
missing input blocks). Used only through the `settings` input of the review action, never in
developer sessions. The host list must equal ALLOWED_LINK_HOSTS in scripts/review_post.py
(tests/test_review_workflow.py checks it).
"""

from __future__ import annotations

import json
import sys
from urllib.parse import urlsplit

ALLOWED_HOSTS = frozenset(
    {
        "pypi.org",
        "osv.dev",
        "api.osv.dev",
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
        "nvd.nist.gov",
        "endoflife.date",
        "docs.python.org",
        "playwright.dev",
        "docs.pydantic.dev",
        "ai.google.dev",
        "docs.mistral.ai",
    }
)


def allowed(url: object) -> bool:
    """True only for an https URL on a reference host (no userinfo, no port)."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and host in ALLOWED_HOSTS
        and parts.username is None
        and parts.password is None
        and port is None
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        url = payload["tool_input"]["url"]
    except (ValueError, KeyError, TypeError):
        print("review web guard: unreadable tool input, fetch blocked", file=sys.stderr)
        return 2
    if allowed(url):
        return 0
    print(
        "review web guard: this host is not on the reference list, fetch blocked", file=sys.stderr
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
