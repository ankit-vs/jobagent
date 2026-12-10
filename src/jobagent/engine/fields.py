"""Form field model (UFE step 1, spec 6.3b): one structure for live pages AND saved snapshots.

`fields_from_data` accepts either the live extractor's output (browser/form_extract.py) or the
JSON that `agent snapshot form` wrote (older, without ids), so rules can be measured offline on
the user's real forms. No values are ever read or stored here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

TEXT_TYPES = {"text", "email", "tel", "number", "url", "textarea", "search", "textbox", ""}
SKIP_TYPES = {"submit", "button", "image", "reset", "hidden"}

APPLY_BUTTON = re.compile(
    r"^(apply( now| here| today)?|apply (for|to) (this )?(job|role|position)|"
    r"start (your )?application)$",
    re.I,
)
CONFIRM_TEXT = re.compile(
    r"(thank you for (applying|your application|submitting)|application (has been )?"
    r"(submitted|received|sent)|we('| ha)ve received your application)",
    re.I,
)


@dataclass
class Field:
    ord: int
    type: str
    label: str = ""
    required: bool = False
    visible: bool = True
    options: list[str] = field(default_factory=list)
    autocomplete: str = ""
    name: str = ""
    element_id: str = ""
    placeholder: str = ""
    accept: str = ""
    section: str = ""
    group_ords: list[int] = field(default_factory=list)
    multiple: bool = False
    popup: bool = False  # combobox / listbox style widget

    @property
    def fid(self) -> str:
        return f"f{self.ord}"

    @property
    def is_text(self) -> bool:
        return self.type in TEXT_TYPES

    @property
    def is_choice(self) -> bool:
        return self.type in {
            "select",
            "combobox",
            "listbox",
            "radio-group",
            "radio",
            "checkbox-group",
        }

    def describe(self) -> str:
        return f"[{self.type}] {self.label or '(no label)'}"


def _norm_type(t: str) -> str:
    t = (t or "").lower()
    return {"select-one": "select", "select-multiple": "select"}.get(t, t)


def fields_from_data(data: dict[str, Any]) -> list[Field]:
    """Build Fields from extractor / snapshot JSON. Hidden non-file controls are dropped."""
    out: list[Field] = []
    for i, c in enumerate(data.get("controls", [])):
        t = _norm_type(c.get("type", ""))
        if t in SKIP_TYPES:
            continue
        visible = bool(c.get("visible", True))
        if not visible and t != "file":
            continue
        opts = [str(o).strip() for o in (c.get("options") or []) if str(o).strip()]
        out.append(
            Field(
                ord=int(c.get("ord", i)),
                type=t,
                label=re.sub(r"\s+", " ", str(c.get("label") or "")).strip(),
                required=bool(c.get("required")),
                visible=visible,
                options=opts,
                autocomplete=str(c.get("autocomplete") or ""),
                name=str(c.get("name") or ""),
                element_id=str(c.get("id") or ""),
                placeholder=str(c.get("placeholder") or ""),
                accept=str(c.get("accept") or ""),
                section=str(c.get("section") or ""),
                group_ords=[int(x) for x in (c.get("group_ords") or [])],
                multiple=bool(c.get("multiple")),
                popup=bool(c.get("popup")) or t in {"combobox", "listbox"},
            )
        )
    return out


def page_kind(data: dict[str, Any]) -> str:
    """application_form | login | confirmation | job_details | captcha | unknown."""
    controls = [c for c in data.get("controls", []) if c.get("visible", True)]
    types = {_norm_type(c.get("type", "")) for c in controls}
    body = str(data.get("body_hint") or "")
    fillable = [c for c in controls if _norm_type(c.get("type", "")) not in SKIP_TYPES]
    if CONFIRM_TEXT.search(body) and len(fillable) < 3:
        return "confirmation"
    if "password" in types:
        return "login"
    if data.get("captcha") and len(fillable) < 2:
        return "captcha"
    has_file = any(_norm_type(c.get("type", "")) == "file" for c in data.get("controls", []))
    has_email = any(
        _norm_type(c.get("type", "")) == "email" or "email" in str(c.get("label", "")).lower()
        for c in fillable
    )
    if len(fillable) >= 3 and (has_email or has_file):
        return "application_form"
    buttons = [str(b) for b in data.get("buttons", [])]
    if any(APPLY_BUTTON.match(b.strip()) for b in buttons) and len(fillable) < 3:
        return "job_details"
    if data.get("login_hint") and len(fillable) <= 4:
        return "login"
    return "unknown"
