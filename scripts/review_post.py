#!/usr/bin/env python3
"""Post the review the Claude action produced as ONE pull-request review, after checking it.

The review job holds the Claude token but can write nothing to GitHub. Its only output is a JSON
object. This script runs in a separate job that has no Claude token and a token that can only write
pull-request comments. It treats the JSON as untrusted text: it validates the shape, caps sizes,
removes anything that can phone home or act when rendered (images, HTML, links to other hosts,
suggestion blocks, @mentions), refuses to post if the text contains a secret or personal data, and
only then posts one review with event COMMENT (never approve, never request changes).

    python scripts/review_post.py REVIEW.json [--dry-run]

Environment: GH_TOKEN, REPO (owner/name), PR (number), HEAD_SHA (the head commit that was reviewed),
RUN_ID (this workflow run; written as the body's last line so `pr_guard.py --bot` can verify it).
Standard library only. Exit codes: 0 posted or nothing to do, 1 invalid review, 2 withheld because
the text held a secret or personal data.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MARK = "Independent review by Claude (action)"
SEVERITIES = ("high", "medium", "low", "idea")
CONFIDENCE = ("confirmed", "plausible")
VERDICTS = ("no_blocking_issues", "blocking_issues")
MAX_FILE_BYTES = 256 * 1024
MAX_FINDINGS = 25
PROVENANCE = "Review run: {run_id} on head {sha}"
MAX_BODY = 60_000
# Links in the posted text are kept only for these hosts (the same list the review job may fetch;
# tests/test_review_workflow.py checks that the two lists agree).
ALLOWED_LINK_HOSTS = frozenset(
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
EXTRA_SECRETS = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{8,}|gh[opsur]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AIza[0-9A-Za-z_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}"
)
# Anything GitHub turns into a link: a scheme URL (any letter case) or a `www.` address.
URL = re.compile(
    r"(?i)(?:\b(?:[a-z][a-z0-9+.-]*://|www\.)|(?<![\w:/.])//(?=[\w-]+\.[a-z]))[^\s<>()\[\]\"'`\u200b]+"
)
SAFE_PATH = re.compile(r"[\w.@+ /-]{1,300}")
TAG = re.compile(r"<[^>]*>?")
MENTION = re.compile(r"(?<![\w`])@(?=[A-Za-z0-9])")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


FINDING_FIELDS = {
    "severity",
    "confidence",
    "pre_existing",
    "path",
    "line",
    "title",
    "detail",
    "evidence",
    "suggestion",
    "sources",
}


class Invalid(Exception):
    """The review JSON does not have the agreed shape."""


# --- validation -----------------------------------------------------------------------------


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise Invalid(f"duplicate key {key!r}")
        out[key] = value
    return out


def load(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES:
        raise Invalid("review file missing, not a regular file or too large")
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)
    except (ValueError, UnicodeDecodeError) as exc:
        raise Invalid(f"not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise Invalid("top level must be an object")
    return data


def _text(obj: dict[str, Any], key: str, limit: int, required: bool = True) -> str:
    value = obj.get(key, "" if not required else None)
    if not isinstance(value, str):
        raise Invalid(f"{key} must be a string")
    if required and not value.strip():
        raise Invalid(f"{key} must not be empty")
    return value[:limit]


def _strings(obj: dict[str, Any], key: str, count: int, limit: int) -> list[str]:
    value = obj.get(key, [])
    if not isinstance(value, list) or len(value) > count:
        raise Invalid(f"{key} must be a list of at most {count} strings")
    if not all(isinstance(item, str) for item in value):
        raise Invalid(f"{key} must hold strings only")
    return [item[:limit] for item in value]


def _only(obj: dict[str, Any], allowed: set[str], where: str) -> None:
    extra = set(obj) - allowed
    if extra:
        raise Invalid(f"unknown field(s) in {where}: {sorted(extra)}")


def validate(data: dict[str, Any]) -> dict[str, Any]:
    """Return a cleaned copy of the review, or raise Invalid. Unknown fields are refused."""
    _only(data, {"verdict", "summary", "findings", "checked", "not_checked", "currency"}, "review")
    verdict = data.get("verdict")
    if verdict not in VERDICTS:
        raise Invalid(f"verdict must be one of {VERDICTS}")
    findings_in = data.get("findings", [])
    if not isinstance(findings_in, list) or len(findings_in) > MAX_FINDINGS:
        raise Invalid(f"findings must be a list of at most {MAX_FINDINGS}")
    findings = []
    for item in findings_in:
        if not isinstance(item, dict):
            raise Invalid("each finding must be an object")
        _only(item, FINDING_FIELDS, "finding")
        if item.get("severity") not in SEVERITIES or item.get("confidence") not in CONFIDENCE:
            raise Invalid("severity or confidence has an unknown value")
        line = item.get("line", 0)
        if not isinstance(line, int) or isinstance(line, bool) or not 0 <= line <= 1_000_000:
            raise Invalid("line must be an integer from 0 to 1000000")
        findings.append(
            {
                "severity": item["severity"],
                "confidence": item["confidence"],
                "pre_existing": item.get("pre_existing") is True,
                "path": _text(item, "path", 300, required=False),
                "line": line,
                "title": _text(item, "title", 200),
                "detail": _text(item, "detail", 1500),
                "evidence": _text(item, "evidence", 800, required=False),
                "suggestion": _text(item, "suggestion", 1000, required=False),
                "sources": _strings(item, "sources", 5, 300),
            }
        )
    currency = []
    for row in data.get("currency", []) if isinstance(data.get("currency", []), list) else []:
        if not isinstance(row, dict):
            raise Invalid("each currency row must be an object")
        _only(row, {"package", "floor", "current", "date", "note", "source"}, "currency row")
        currency.append({k: _text(row, k, 200, required=False) for k in row})
    if len(currency) > 30:
        raise Invalid("currency must have at most 30 rows")
    return {
        "verdict": verdict,
        "summary": _text(data, "summary", 3000),
        "findings": findings,
        "checked": _strings(data, "checked", 20, 200),
        "not_checked": _strings(data, "not_checked", 20, 300),
        "currency": currency,
    }


# --- sanitising -----------------------------------------------------------------------------


def _allowed(url: str) -> bool:
    """True for an https URL on a reference host: no userinfo, no port, no look-alike host."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and host in ALLOWED_LINK_HOSTS
        and parts.username is None
        and parts.password is None
        and port is None
        and "@" not in parts.netloc
    )


def sanitize(text: str) -> str:
    """Make model text safe to render in a public comment (nothing fetches, notifies or acts).

    Markdown link and image syntax is made impossible, not filtered: a zero-width space after every
    closing bracket breaks `](`, `][` and `]:` (inline links, reference links, definitions), so no
    pattern of brackets can build an image or a link. What is left are bare URLs, kept only for
    reference hosts.
    """
    text = CONTROL.sub("", text.replace("\r", ""))
    text = text.replace("]", "]\u200b").replace("```suggestion", "```text")
    text = URL.sub(lambda m: m.group(0) if _allowed(m.group(0)) else "(link removed)", text)
    text = TAG.sub(lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"), text)
    return MENTION.sub("@\u200b", text)


def safe_path(path: str) -> str:
    """A file path for the summary, or an empty string if it holds anything but path characters."""
    return path if SAFE_PATH.fullmatch(path) and ".." not in path.split("/") else ""


def _scanner() -> Any:
    path = Path(__file__).resolve().parent / "scan_personal.py"
    spec = importlib.util.spec_from_file_location("scan_personal", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load scan_personal.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("scan_personal", module)
    spec.loader.exec_module(module)
    return module


def leaks(texts: list[str]) -> list[str]:
    """Where secrets or personal data appear (positions only, never the matched text)."""
    scan = _scanner()
    found = []
    for index, text in enumerate(texts):
        for line in text.splitlines() or [""]:
            if scan.scan_line(line, [], honor_ignore=False) or EXTRA_SECRETS.search(line):
                found.append(f"text #{index}")
                break
    return found


# --- diff lines and rendering -----------------------------------------------------------------


def commentable_lines(patch: str) -> set[int]:
    """New-file line numbers that a review comment can attach to (added and context lines)."""
    lines: set[int] = set()
    current = 0
    for row in patch.splitlines():
        hunk = HUNK.match(row)
        if hunk:
            current = int(hunk.group(1))
        elif row.startswith(("+", " ")) and current:
            lines.add(current)
            current += 1
        elif row.startswith("\\") or row.startswith("-"):
            continue
    return lines


def finding_text(f: dict[str, Any]) -> str:
    """The comment text. Only the marker is ours; every model-written part is sanitised."""
    flags = f["confidence"] + (", pre-existing" if f["pre_existing"] else "")
    parts = [
        f"[claude-review - {f['severity']}] ({flags}) **{sanitize(f['title'])}**",
        "",
        sanitize(f["detail"]),
    ]
    if f["evidence"]:
        parts += ["", "Evidence: " + sanitize(f["evidence"])]
    if f["suggestion"]:
        parts += ["", "Suggested fix: " + sanitize(f["suggestion"])]
    if f["sources"]:
        parts += ["", "Sources: " + sanitize(", ".join(f["sources"]))]
    return "\n".join(parts)


def build(
    review: dict[str, Any], patches: dict[str, set[int]], sha: str, run_id: str = ""
) -> dict[str, Any]:
    """Return the review payload: clean text, inline comments on changed lines, rest in the body."""
    inline, outside = [], []
    for f in review["findings"]:
        text = finding_text(f)
        if f["path"] and f["line"] in patches.get(f["path"], set()):
            inline.append({"path": f["path"], "line": f["line"], "side": "RIGHT", "body": text})
        else:
            path = safe_path(f["path"])
            where = f"`{path}:{f['line']}` " if path else ""
            outside.append(f"- {where}{text}".replace("\n\n", "\n  "))
    counts = {s: sum(1 for f in review["findings"] if f["severity"] == s) for s in SEVERITIES}
    verdict = "blocking issues" if review["verdict"] == "blocking_issues" else "no blocking issues"
    lines = [
        MARK,
        "",
        f"**Verdict: {verdict}.** high {counts['high']}, medium {counts['medium']}, "
        f"low {counts['low']}, idea {counts['idea']}. Reviewed commit `{sha[:12]}`.",
        "",
        sanitize(review["summary"]),
    ]
    if review["checked"]:
        lines += ["", "**Checked:** " + sanitize("; ".join(review["checked"]))]
    if review["not_checked"]:
        lines += ["", "**Not checked:** " + sanitize("; ".join(review["not_checked"]))]
    if review["currency"]:
        lines += [
            "",
            "**Libraries and versions**",
            "",
            "| Package | Floor | Current | Note |",
            "|---|---|---|---|",
        ]
        for row in review["currency"]:
            cells = [
                sanitize(row.get(k, "")).replace("|", "/") for k in ("package", "floor", "current")
            ]
            note = sanitize(" ".join(filter(None, [row.get("note", ""), row.get("source", "")])))
            lines.append("| " + " | ".join([*cells, note.replace("|", "/")]) + " |")
    if outside:
        lines += ["", "**Findings not on a changed line**", "", *outside]
    lines += [
        "",
        "_Automatic review, advice only: `/address-review N --bot` re-proves each finding before"
        " acting on it. Text was checked and cleaned by `scripts/review_post.py` before posting._",
    ]
    body = "\n".join(lines)[: MAX_BODY - 100]
    if run_id:  # written by this script, never by the model; the last line is what is verified
        body += f"\n\n{PROVENANCE.format(run_id=run_id, sha=sha)}"
    return {"commit_id": sha, "event": "COMMENT", "body": body, "comments": inline}


# --- GitHub ---------------------------------------------------------------------------------


def gh_text(*args: str) -> str:
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["gh", "api", *args], capture_output=True, text=True, timeout=120, check=False
    )
    if done.returncode != 0:
        raise RuntimeError(f"gh api failed: {done.stderr.strip()[:300]}")
    return done.stdout


def gh_json(*args: str) -> Any:
    out = gh_text(*args)
    return json.loads(out) if out.strip() else None


def changed_lines(repo: str, pr: str) -> dict[str, set[int]]:
    jq = '.[] | [.filename, (.patch // "")] | @json'
    out: dict[str, set[int]] = {}
    for row in gh_text(
        "--paginate", "--jq", jq, f"repos/{repo}/pulls/{pr}/files?per_page=100"
    ).splitlines():
        if row.strip():
            name, patch = json.loads(row)
            out[name] = commentable_lines(patch)
    return out


def post(repo: str, pr: str, payload: dict[str, Any]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "review.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        gh_json("-X", "POST", f"repos/{repo}/pulls/{pr}/reviews", "--input", str(path))


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if len(paths) != 1:
        print(__doc__)
        return 1
    repo, pr, sha = (os.environ.get(k, "") for k in ("REPO", "PR", "HEAD_SHA"))
    run_id = os.environ.get("RUN_ID", "")
    if not (
        re.fullmatch(r"[\w.-]+/[\w.-]+", repo)
        and pr.isdigit()
        and re.fullmatch(r"[0-9a-f]{40}", sha)
        and re.fullmatch(r"\d*", run_id)
    ):
        print("REPO, PR and HEAD_SHA must be set and well formed")
        return 1
    try:
        review = validate(load(Path(paths[0])))
    except Invalid as exc:
        print(f"review rejected: {exc}")
        return 1
    if dry:
        patches: dict[str, set[int]] = {}
    else:
        state = gh_json(f"repos/{repo}/pulls/{pr}")
        if state["state"] != "open" or state["head"]["sha"] != sha:
            print("PR closed or head changed since the review started: nothing posted")
            return 0
        patches = changed_lines(repo, pr)
    payload = build(review, patches, sha, run_id)
    texts = [payload["body"], *(c["body"] for c in payload["comments"])]
    bad = leaks(texts)
    if bad:
        print(f"withheld: secret or personal data in {', '.join(bad)} (text not shown)")
        return 2
    if dry:
        print(json.dumps(payload, indent=2))
        return 0
    post(repo, pr, payload)
    print(f"posted one review with {len(payload['comments'])} inline comment(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
