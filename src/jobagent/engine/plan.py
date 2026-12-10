"""Form plan (spec 6.3b `form-plan/1`) and its deterministic validator (UFE step 4).

A plan holds INTENTS and SOURCE REFERENCES, never literal personal values: the executor looks the
values up itself. In M3 plans come from rules only; M9 adds an LLM that proposes plans which must
pass this same validator. M3 plans can only fill, choose, upload, ask or skip: there is no
click-next or click-submit operation at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .fields import Field
from .intents import NEVER_AUTO, sensitivity_of
from .rules import RuleMatch
from .values import ASK, FILL, NEVER, Resolution

SCHEMA = "form-plan/1"
ALLOWED_OPS = {"fill", "choose", "upload", "ask_user", "skip"}
_REF = re.compile(r"^(profile|answer_bank|resume|typed):[A-Za-z0-9_.\[\]: -]+$")
_TEXT_OK = {
    "text",
    "email",
    "tel",
    "number",
    "url",
    "textarea",
    "search",
    "textbox",
    "combobox",
    "",
}
_CHOICE_OK = {"select", "combobox", "listbox", "radio-group", "radio", "checkbox-group"}


@dataclass
class PlanField:
    fid: str
    ord: int
    label: str
    type: str
    required: bool
    intent: str | None
    via: str
    confidence: float
    sensitivity: str
    options: list[str] = field(default_factory=list)
    section: str = ""


@dataclass
class Action:
    op: str
    field: str
    value_ref: str | None = None
    reason: str = ""


@dataclass
class FormPlan:
    page: dict[str, Any]
    fields: list[PlanField]
    actions: list[Action]

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "page": self.page,
            "fields": [
                {
                    "id": f.fid, "label": f.label, "type": f.type, "required": f.required,
                    "locator": {"ord": f.ord}, "intent": f.intent, "via": f.via,
                    "sensitivity": f.sensitivity, "confidence": f.confidence,
                    "options": f.options[:12], "section": f.section,
                }
                for f in self.fields
            ],
            "actions": [
                {k: v for k, v in (("op", a.op), ("field", a.field), ("value_ref", a.value_ref),
                                   ("reason", a.reason or None)) if v is not None}
                for a in self.actions
            ],
            "navigation": {"next": None, "submit": None},
        }  # fmt: skip


def build_plan(
    page: dict[str, Any],
    fields: list[Field],
    matches: dict[str, RuleMatch | None],
    resolutions: dict[str, Resolution],
) -> FormPlan:
    pf: list[PlanField] = []
    actions: list[Action] = []
    for f in fields:
        m = matches.get(f.fid)
        r = resolutions[f.fid]
        intent = m.intent if m else None
        pf.append(
            PlanField(
                f.fid,
                f.ord,
                f.label,
                f.type,
                f.required,
                intent,
                m.via if m else "none",
                m.confidence if m else 0.0,
                sensitivity_of(intent),
                f.options,
                f.section,
            )  # fmt: skip
        )
        if r.status == FILL:
            if f.type == "file":
                op = "upload"
            elif r.mode == "typeahead" or not f.is_choice:
                op = "fill"
            else:
                op = "choose"
            actions.append(Action(op, f.fid, r.source))
        elif r.status in (ASK, NEVER):
            actions.append(Action("ask_user", f.fid, reason=r.reason))
        else:
            actions.append(Action("skip", f.fid, reason=r.reason))
    return FormPlan(page, pf, actions)


def validate_plan(plan: FormPlan, live_ords: set[int] | None = None) -> list[str]:
    """Problems that make a plan unsafe to execute. Empty list = valid."""
    problems: list[str] = []
    by_id = {f.fid: f for f in plan.fields}
    seen: set[str] = set()
    for a in plan.actions:
        f = by_id.get(a.field)
        if a.op not in ALLOWED_OPS:
            problems.append(f"operation '{a.op}' is not allowed")
            continue
        if f is None:
            problems.append(f"action refers to unknown field {a.field}")
            continue
        if a.field in seen:
            problems.append(f"two actions for {a.field}")
        seen.add(a.field)
        if f.type == "password":
            problems.append(f"{a.field}: password fields are never filled")
        if live_ords is not None and f.ord not in live_ords:
            problems.append(f"{a.field}: control {f.ord} does not exist on the page")
        if a.op in ("fill", "choose", "upload"):
            if f.sensitivity in NEVER_AUTO:
                problems.append(f"{a.field}: {f.sensitivity} fields are never filled automatically")
            if not a.value_ref or not _REF.match(a.value_ref):
                problems.append(f"{a.field}: value_ref must be a source reference, not a value")
            if a.op == "fill" and f.type not in _TEXT_OK:
                problems.append(f"{a.field}: cannot 'fill' a {f.type}")
            if a.op == "choose" and f.type not in _CHOICE_OK:
                problems.append(f"{a.field}: cannot 'choose' on a {f.type}")
            if a.op == "upload" and f.type != "file":
                problems.append(f"{a.field}: cannot 'upload' on a {f.type}")
    for f in plan.fields:
        if f.required and f.fid not in seen:
            problems.append(f"{f.fid}: required field has no action")
    return problems
