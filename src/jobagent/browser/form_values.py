"""Read what is CURRENTLY typed/selected in a live form (only on the user's request).

`agent form fill --learn` uses this after the user filled fields by hand in the browser. Unlike
the extractor and the executor, this reads values: they stay in memory, are shown to the user in
the terminal, and are saved only after the user confirms (never logged, never written to reports).
"""

from __future__ import annotations

import re
from typing import Any

from ..engine.fields import Field
from ..engine.options import norm, real_options
from .form_extract import locate

_NEAR_JS = """e => { let n = e, out = []; for (let i = 0; i < 3 && n; i++, n = n.parentElement)
{ out.push(n.innerText || ''); } return out.join(' | ').slice(0, 600); }"""


def _clean_shown(shown: str, label: str, options: list[str]) -> str:
    """Text of a custom dropdown minus its label, placeholder and the option list."""
    text = shown
    for junk in [label, *options]:
        if junk:
            text = text.replace(junk, " ")
    text = re.sub(r"\b(select|choose)\b\.{0,3}", " ", text, flags=re.I)
    text = re.sub(r"[|*]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def read_value(target: Any, f: Field) -> str:
    """The value shown for one field, or '' (unreadable, empty, file or checkbox group)."""
    if f.type in {"file", "checkbox", "checkbox-group"}:
        return ""
    try:
        if f.type in {"radio-group", "radio"} and f.group_ords:
            for idx, o in enumerate(f.group_ords):
                if locate(target, o).is_checked():
                    return f.options[idx] if idx < len(f.options) else ""
            return ""
        loc = locate(target, f.ord)
        if f.type == "select":
            return str(loc.evaluate("e => (e.options[e.selectedIndex] || {}).text || ''")).strip()
        if f.type in {"combobox", "listbox"} or f.popup:
            direct = str(loc.input_value(timeout=1500)).strip()
            if direct:
                return direct
            return _clean_shown(str(loc.evaluate(_NEAR_JS)), f.label, real_options(f.options))
        return str(loc.input_value(timeout=2000)).strip()
    except Exception:  # noqa: BLE001 - an unreadable widget is simply not learned
        return ""


def read_values(target: Any, fields: list[Field]) -> dict[int, str]:
    out: dict[int, str] = {}
    for f in fields:
        v = read_value(target, f)
        if v and norm(v) != norm(f.label):
            out[f.ord] = v
    return out
