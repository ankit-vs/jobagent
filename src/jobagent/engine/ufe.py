"""Universal Form Engine v1 (rules only, no LLM): analysis, coverage and the page-level run.

`analyze` is pure and offline (used for fixtures, `agent form coverage` and the dry-run).
`run_page` drives a real page: extract -> analyze -> validate -> execute (dry run) -> report.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..logging_setup import log_event
from ..profile.models import Profile
from ..profile.store import AnswerBank
from .executor import FAILED, MISMATCH, UNVERIFIED, VERIFIED, Executor, FieldResult
from .fields import Field, fields_from_data, page_kind
from .intents import NEVER_AUTO, sensitivity_of
from .plan import FormPlan, build_plan, validate_plan
from .render import banner, clip, rule, section
from .rules import RuleMatch, match_field
from .values import ASK, FILL, NEVER, SKIP, JobContext, Resolution, Resolver

log = logging.getLogger("jobagent.ufe")


@dataclass
class Analysis:
    kind: str
    fields: list[Field]
    matches: dict[str, RuleMatch | None]
    resolutions: dict[str, Resolution]
    plan: FormPlan
    problems: list[str] = field(default_factory=list)


def analyze(
    data: dict[str, Any],
    profile: Profile,
    bank: AnswerBank,
    job: JobContext,
    live_ords: set[int] | None = None,
    session: dict[str, str] | None = None,
) -> Analysis:
    fields = _drop_companions(fields_from_data(data))
    matches = {f.fid: match_field(f) for f in fields}
    _positional(fields, matches)
    resolver = Resolver(profile, bank, job, session)
    resolutions = {f.fid: resolver.resolve(f, matches[f.fid]) for f in fields}
    kind = page_kind(data)
    plan = build_plan(
        {"kind": kind, "title": str(data.get("title", ""))[:120]}, fields, matches, resolutions
    )
    return Analysis(kind, fields, matches, resolutions, plan, validate_plan(plan, live_ords))


def _drop_companions(fields: list[Field]) -> list[Field]:
    """Unlabeled text input right after a combobox/search/list widget is that widget's own
    helper input (react-select style), not a question: it is not asked and not filled."""
    out: list[Field] = []
    for i, f in enumerate(fields):
        prev = fields[i - 1] if i else None
        if (
            prev is not None
            and f.type in {"text", "search", "combobox", "listbox"}
            and not f.label
            and (prev.popup or prev.type in {"combobox", "listbox", "search"})
        ):
            continue
        out.append(f)
    return out


def _positional(fields: list[Field], matches: dict[str, RuleMatch | None]) -> None:
    """A 'Country' list directly before the phone input is the phone's dialing-code selector."""
    for cur, nxt in zip(fields, fields[1:], strict=False):
        m, n = matches[cur.fid], matches[nxt.fid]
        if (
            m
            and n
            and m.intent == "location.country"
            and n.intent == "contact.phone"
            and cur.type in {"combobox", "select", "listbox"}
        ):
            matches[cur.fid] = RuleMatch("contact.phone_country", 0.85, "position")


def coverage(a: Analysis) -> dict[str, Any]:
    """How well the rules understood a form (no values involved)."""
    c: Counter[str] = Counter()
    unmapped: list[str] = []
    asks: list[str] = []
    for f in a.fields:
        m, r = a.matches[f.fid], a.resolutions[f.fid]
        c["fields"] += 1
        c["required"] += f.required
        if m is None:
            c["unmapped"] += 1
            unmapped.append(f"{'*' if f.required else ' '} {f.describe()}")
        else:
            c["rule_mapped"] += 1
            c["sensitive"] += sensitivity_of(m.intent) in NEVER_AUTO
        c[f"would_{r.status}"] += 1
        if r.status in (ASK, NEVER):
            asks.append(f"  {f.describe()} -> {r.reason}")
    return {"counts": dict(c), "unmapped": unmapped, "needs_you": asks}


def render_coverage(name: str, a: Analysis, *, plain: bool = False) -> str:
    """Per-form coverage block: one headline, then only what needs attention."""
    cov = coverage(a)
    c = cov["counts"]
    kind = a.kind.replace("_", " ")
    out = [
        section(f"{name}  ·  {kind}", plain=plain),
        f"  fields {c.get('fields', 0)} (required {c.get('required', 0)})   "
        f"understood by rules {c.get('rule_mapped', 0)}   not understood {c.get('unmapped', 0)}",
        f"  with your profile: would fill {c.get('would_fill', 0)}, "
        f"ask you {c.get('would_ask', 0)}, never auto {c.get('would_never', 0)}, "
        f"leave blank {c.get('would_skip', 0)}",
    ]
    asks = [
        (f, a.resolutions[f.fid]) for f in a.fields if a.resolutions[f.fid].status in (ASK, NEVER)
    ]
    req = [(f, r) for f, r in asks if f.required]
    if req:
        out += ["", f"  {ASK_MARK} NEEDS YOU ({len(req)} required)"]
        out += [f"    · {clip(f.label or '(no label)', 62)}   [{f.type}]" for f, _ in req]
    unm = [f for f in a.fields if a.matches[f.fid] is None and not f.required]
    if unm:
        out += ["", f"  {BLANK_MARK} NOT UNDERSTOOD, optional, left blank ({len(unm)})"]
        out += [f"    · {clip(f.label or '(no label)', 62)}   [{f.type}]" for f in unm]
    for p in a.problems:
        out += ["", f"  ✖ PLAN PROBLEM: {p}"]
    return "\n".join(out)


ASK_MARK, BLANK_MARK = "?", "–"


def summarize_results(results: list[FieldResult]) -> dict[str, int]:
    return dict(Counter(r.status for r in results))


def write_report(
    run_dir: Path, index: int, host: str, a: Analysis, results: list[FieldResult], meta: dict
) -> list[Path]:
    """Report with labels, intents, sources and statuses. No typed value is ever written."""
    out = run_dir / "forms"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"fill-{index:02d}-{host.replace('.', '-')[:40]}"
    doc = {
        "meta": meta,
        "page_kind": a.kind,
        "plan": a.plan.to_json(),
        "results": [
            {k: v for k, v in r.__dict__.items() if k not in ("dynamic_question",)} for r in results
        ],
        "summary": summarize_results(results),
    }
    jp, tp = out / f"{stem}.json", out / f"{stem}.txt"
    jp.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    tp.write_text(render_results(host, a, results, meta, plain=True), encoding="utf-8")
    return [tp, jp]


def result_counts(results: list[FieldResult]) -> dict[str, int]:
    c = summarize_results(results)
    return {
        "filled": c.get(VERIFIED, 0),
        "check": c.get(UNVERIFIED, 0) + c.get(MISMATCH, 0),
        "failed": c.get(FAILED, 0),
        "need": c.get("asked", 0),
        "blank": c.get("skipped", 0),
    }


def render_results(
    host: str, a: Analysis, results: list[FieldResult], meta: dict, *, plain: bool = False
) -> str:
    n = result_counts(results)
    adapter = meta.get("adapter", "generic")
    out = [
        banner(f"DRY-RUN FILL  ·  {host}", "(nothing was submitted)", plain=plain),
        f" Page: {a.kind.replace('_', ' ')}  ·  {len(a.fields)} fields  ·  adapter {adapter}",
        *([f" Job countries: {meta['countries']}"] if meta.get("countries") else []),
        "",
        f" RESULT   ✔ filled & verified {n['filled']}   ~ to check {n['check']}   "
        f"✖ failed {n['failed']}   ? need you {n['need']}   – left blank {n['blank']}",
    ]

    def block(title: str, mark: str, rows: list[FieldResult], hint: str = "", *, why: bool) -> None:
        if not rows:
            return
        out.extend(["", section(f"{mark} {title}", len(rows), hint, plain=plain)])
        for r in rows:
            label = clip(r.label or "(no label)", 46) + (" *" if r.required else "")
            note = (r.detail or r.source) if why else r.source
            out.append(f"   {label:<50} {clip(note, 46)}")

    by = {
        st: [r for r in results if r.status == st]
        for st in (VERIFIED, UNVERIFIED, MISMATCH, FAILED, "asked", "skipped")
    }
    block("FILLED AND READ BACK", "✔", by[VERIFIED], why=False)
    block("CHECK ON THE SCREENSHOT", "~", by[UNVERIFIED] + by[MISMATCH], why=True)
    block("FAILED", "✖", by[FAILED], why=True)
    block("NEEDS YOU", "?", by["asked"], "answer with: agent review --questions", why=True)
    block("LEFT BLANK", "–", by["skipped"], why=True)
    out += ["", rule(), " * = required field"]
    return "\n".join(out)


def run_page(
    target: Any,
    page: Any,
    profile: Profile,
    bank: AnswerBank,
    job: JobContext,
    *,
    execute: bool,
    check_stop: Any = lambda: None,
    session: dict[str, str] | None = None,
    only_labels: set[str] | None = None,
) -> tuple[Analysis, list[FieldResult]]:
    """Extract the form on `target`, plan it and (if `execute`) fill it. Never submits."""
    from ..browser.form_extract import extract

    data = extract(target)
    live = {int(c["ord"]) for c in data.get("controls", []) if "ord" in c}
    a = analyze(data, profile, bank, job, live_ords=live, session=session)
    log_event(log, "form_analyzed", kind=a.kind, fields=len(a.fields), problems=len(a.problems))
    if a.kind != "application_form" or a.problems or not execute:
        return a, []
    ex = Executor(target, page, a.plan, a.fields, a.resolutions, check_stop=check_stop,
                  only_labels=only_labels)  # fmt: skip
    results = ex.run()
    log_event(log, "form_filled", **{k: v for k, v in summarize_results(results).items()})
    return a, results


def needs_user(results: list[FieldResult], a: Analysis) -> list[tuple[Field, str]]:
    """Fields that need the user: asked/never (required) and widgets whose options did not match."""
    out: list[tuple[Field, str]] = []
    by_id = {f.fid: f for f in a.fields}
    for r in results:
        f = by_id[r.fid]
        if r.status == "asked" and r.required:
            out.append((f, r.detail))
        elif r.dynamic_question:
            out.append((f, r.detail))
        elif r.status == "failed" and r.required:
            out.append((f, r.detail))
    return out


__all__ = [
    "FILL", "SKIP", "VERIFIED", "Analysis", "analyze", "coverage", "needs_user", "render_coverage",
    "render_results", "run_page", "summarize_results", "write_report",
]  # fmt: skip
