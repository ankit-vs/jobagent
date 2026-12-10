"""Readable terminal / report layout shared by `agent form coverage` and `agent form fill`.

Plain text only (no ANSI) so the same text is safe in report files; `heading` adds bold on a TTY.
"""

from __future__ import annotations

import os
import sys

WIDTH = 78
OK, CHECK, FAIL, ASK, BLANK = "✔", "~", "✖", "?", "–"


def _color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def bold(s: str) -> str:
    return f"\033[1m{s}\033[0m" if _color() else s


def banner(title: str, sub: str = "", *, plain: bool = False) -> str:
    bar = "═" * WIDTH
    head = f" {title}" + (f"   {sub}" if sub else "")
    return "\n".join([bar, head if plain else bold(head), bar])


def section(title: str, count: int | None = None, hint: str = "", *, plain: bool = False) -> str:
    text = f"── {title}" + (f" ({count})" if count is not None else "")
    text = text if plain else bold(text)
    tail = f"  {hint}" if hint else ""
    pad = max(
        2, WIDTH - len(f"── {title}" + (f" ({count})" if count is not None else "")) - len(tail) - 1
    )
    return f"{text}{tail} {'─' * pad}"


def rule() -> str:
    return "─" * WIDTH


def clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def table(headers: list[str], rows: list[list[str]], *, left: bool = False) -> str:
    """Headed, aligned table. Numbers read best right-aligned (default, first column left);
    `left=True` left-aligns every column (use for text)."""
    cols = list(zip(*([headers] + rows), strict=False))
    w = [max(len(str(c)) for c in col) for col in cols]

    def line(r: list[str]) -> str:
        cells = (
            str(c).ljust(w[i]) if (left or i == 0) else str(c).rjust(w[i]) for i, c in enumerate(r)
        )
        return "  ".join(cells).rstrip()

    return "\n".join([line(headers), "  ".join("─" * x for x in w), *[line(r) for r in rows]])


def card(title: str, fields: list[tuple[str, str]], body: str = "", *, width: int = WIDTH) -> str:
    """One record as a block: title rule, aligned `label  value` lines, then the wrapped body."""
    import textwrap

    pad = max((len(k) for k, _ in fields), default=0)
    out = [section(title)]
    for k, v in fields:
        out.append(f"  {k.ljust(pad)}  {v}")
    if body:
        out.append("")
        for para in str(body).split("\n"):
            out.extend(
                textwrap.wrap(para, width - 4, initial_indent="  ", subsequent_indent="  ") or [""]
            )
    return "\n".join(out)
