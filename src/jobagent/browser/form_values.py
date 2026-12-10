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


_DROPDOWNS_JS = """() => {
  const out = {};
  const lab = (e) => ((e.getAttribute('aria-label') ||
    (e.labels && e.labels[0] && e.labels[0].innerText) || e.id || e.name || '') + '')
    .trim().slice(0, 80);
  document.querySelectorAll('select').forEach((e, i) => {
    const o = e.options[e.selectedIndex];
    out[(lab(e) || 'select') + '#' + i] = o ? (o.text || '').trim() : '';
  });
  document.querySelectorAll('[role=combobox], input[aria-haspopup]').forEach((e, i) => {
    let v = (e.value || '').trim();
    if (!v) {
      const n = e.closest('[class*=select], [class*=Select], .field, div');
      const sv = n && n.querySelector('[class*=single-value], [class*=singleValue]');
      v = sv ? (sv.innerText || '').trim() : '';
    }
    out[(lab(e) || 'combobox') + '#' + i] = v;
  });
  return out;
}"""


def dropdown_fingerprint(target: Any) -> dict[str, str]:
    """What every dropdown currently shows (pure read: nothing is clicked or focused)."""
    try:
        got = target.evaluate(_DROPDOWNS_JS) or {}
        return {str(k): str(v) for k, v in got.items()}
    except Exception:  # noqa: BLE001 - unreadable page: no comparison possible
        return {}


def changed_dropdowns(before: dict[str, str], after: dict[str, str]) -> list[tuple[str, str, str]]:
    """(dropdown, value before, value after) for every dropdown that changed while we read."""
    return [(k.rsplit("#", 1)[0], before[k], after.get(k, ""))
            for k in before if k in after and before[k] != after[k]]  # fmt: skip
