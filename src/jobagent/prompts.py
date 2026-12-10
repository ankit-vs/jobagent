"""Reading answers typed or pasted into the terminal (shared by `review --answer`, `answers set`).

A multi-paragraph paste must never leak into the shell: free-text answers are read until a line
containing only a dot (`.`) or until end of input (Ctrl-D), so every pasted line is consumed here.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TextIO

END_MARK = "."
MAX_ANSWER_CHARS = 8000


class AnswerInputError(ValueError):
    """The answer could not be read (missing file, too long)."""


def read_multiline(stream: TextIO | None = None, *, prompt: bool = True) -> str:
    """Lines until a line with only '.' (or EOF). Paragraph breaks are kept."""
    stream = stream or sys.stdin
    if prompt and stream.isatty():
        print(f"Type or paste your answer. Finish with a line containing only {END_MARK!r} "
              "(or press Ctrl-D). Blank cancels.")  # fmt: skip
    lines: list[str] = []
    for raw in stream:
        line = raw.rstrip("\n").rstrip("\r")
        if line.strip() == END_MARK:
            break
        lines.append(line)
    return "\n".join(lines).strip()


def read_single_line(prompt: str, stream: TextIO | None = None) -> str:
    stream = stream or sys.stdin
    if stream.isatty():
        try:
            return input(prompt).strip()
        except EOFError:  # Ctrl-D: same as pressing Enter on an empty line
            return ""
    return stream.readline().strip()


def read_file_answer(path: str) -> str:
    f = Path(path).expanduser()
    if not f.is_file():
        raise AnswerInputError(f"file not found: {f}")
    text = f.read_text(encoding="utf-8").strip()
    return check_length(text)


def check_length(text: str) -> str:
    if len(text) > MAX_ANSWER_CHARS:
        raise AnswerInputError(
            f"the answer is {len(text)} characters; the limit is {MAX_ANSWER_CHARS}"
        )
    return text


def describe(text: str) -> str:
    """'3 paragraph(s), 412 characters: Start of the text...' (what was captured)."""
    paras = [p for p in text.split("\n\n") if p.strip()]
    first = " ".join(text.split())[:70]
    more = "..." if len(text) > 70 else ""
    return f"{len(paras) or 1} paragraph(s), {len(text)} characters: {first}{more}"
