"""Deterministic executor (UFE step 6). M3 = DRY RUN: it fills fields and reads them back; it never
clicks a button, never goes to the next step and never submits.

It only ever interacts with the form controls named by a validated plan: it types into inputs,
selects options, ticks a radio option, and attaches the chosen resume. If the page no longer
matches what was planned (drift) it stops that field and reports it; it never improvises.
Typed values are never logged or returned: results carry the source and a status only.
"""

from __future__ import annotations

import logging
import random
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..browser.form_extract import extract, locate
from ..logging_setup import log_event
from .fields import Field, fields_from_data
from .options import Want, norm, pick, real_options
from .plan import FormPlan
from .values import Resolution

log = logging.getLogger("jobagent.executor")

# statuses
VERIFIED, UNVERIFIED, MISMATCH, FAILED, ASKED, SKIPPED = (
    "verified",
    "unverified",
    "mismatch",
    "failed",
    "asked",
    "skipped",
)

_OPTION_SELS = ("[role=option]", "[role=listbox] li", "ul[role=listbox] > *")


@dataclass
class FieldResult:
    fid: str
    ord: int
    label: str
    type: str
    required: bool
    intent: str | None
    via: str
    confidence: float
    op: str
    source: str
    verified_source: bool
    status: str
    detail: str = ""
    dynamic_question: str = ""  # set when a combobox's real options did not match: ask the user


def _digits(s: str) -> str:
    return re.sub(r"\D+", "", s or "")


class Executor:
    def __init__(
        self,
        target: Any,
        page: Any,
        plan: FormPlan,
        fields: list[Field],
        resolutions: dict[str, Resolution],
        *,
        check_stop: Callable[[], None] = lambda: None,
        pause_ms: tuple[int, int] = (250, 700),
        only_labels: set[str] | None = None,
    ) -> None:
        self.only_labels = only_labels  # second pass: touch only these questions (normalised text)
        self.t, self.page, self.plan = target, page, plan
        self.fields = {f.fid: f for f in fields}
        self.res = resolutions
        self.check_stop = check_stop
        self.pause_ms = pause_ms

    # -- drift ----------------------------------------------------------------------------
    def drift(self) -> list[str]:
        """Planned controls whose label/type changed since planning (page changed under us)."""
        live = {f.ord: f for f in fields_from_data(extract(self.t))}
        out = []
        for pf in self.plan.fields:
            cur = live.get(pf.ord)
            if cur is None or norm(cur.label) != norm(pf.label) or cur.type != pf.type:
                out.append(f"{pf.fid} '{pf.label[:40]}'")
        return out

    # -- run ------------------------------------------------------------------------------
    def run(self) -> list[FieldResult]:
        results: list[FieldResult] = []
        by_id = {p.fid: p for p in self.plan.fields}
        stale = self.drift()
        if stale:
            log_event(log, "form_drift", logging.WARNING, fields=len(stale))
        for a in self.plan.actions:
            self.check_stop()
            pf, f, r = by_id[a.field], self.fields[a.field], self.res[a.field]
            if self.only_labels is not None and norm(f.label) not in self.only_labels:
                continue
            base: dict[str, Any] = dict(
                fid=pf.fid, ord=pf.ord, label=pf.label, type=pf.type, required=pf.required,
                intent=pf.intent, via=pf.via, confidence=pf.confidence, op=a.op,
                source=a.value_ref or "", verified_source=r.verified,
            )  # fmt: skip
            if a.op == "ask_user":
                results.append(FieldResult(**base, status=ASKED, detail=a.reason))
                continue
            if a.op == "skip":
                results.append(FieldResult(**base, status=SKIPPED, detail=a.reason))
                continue
            if f"{pf.fid} '{pf.label[:40]}'" in stale:
                results.append(
                    FieldResult(**base, status=FAILED, detail="page changed since planning (drift)")
                )
                continue
            try:
                status, detail, dyn = self._do(a.op, f, r)
            except Exception as e:  # noqa: BLE001 - one broken widget must not stop the form
                status, detail, dyn = (
                    FAILED,
                    f"{type(e).__name__}: {str(e).splitlines()[0][:120]}",
                    "",
                )
            results.append(FieldResult(**base, status=status, detail=detail, dynamic_question=dyn))
            self.page.wait_for_timeout(random.randint(*self.pause_ms))
        return results

    # -- operations -----------------------------------------------------------------------
    def _loc(self, f: Field) -> Any:
        """Prefer the control's id (stable while option menus open and close), else its position."""
        if f.element_id and '"' not in f.element_id:
            by_id = self.t.locator(f'[id="{f.element_id}"]')
            if by_id.count() == 1:
                return by_id
        return locate(self.t, f.ord)

    def _do(self, op: str, f: Field, r: Resolution) -> tuple[str, str, str]:
        loc = self._loc(f)
        if op == "upload":
            return self._upload(loc, r)
        if f.type == "radio-group":
            return self._radio(f, r)
        if f.type == "select":
            return self._select(loc, f, r)
        if f.type in {"combobox", "listbox"} or f.popup:
            return self._combobox(loc, f, r)
        return self._fill(loc, f, r)

    def _fill(self, loc: Any, f: Field, r: Resolution) -> tuple[str, str, str]:
        value = r.value or ""
        loc.scroll_into_view_if_needed(timeout=4000)
        loc.fill(value, timeout=5000)
        detail = ""
        if f.type == "number" and loc.evaluate("e => !!(e.validity && e.validity.stepMismatch)"):
            try:
                whole = str(int(float(value)))  # never rounds UP: 8.2 -> 8
            except ValueError:
                return FAILED, "number field rejected the value", ""
            loc.fill(whole, timeout=5000)
            value, detail = whole, "field takes whole numbers: used the whole part (floor)"
        got = loc.input_value(timeout=3000)
        ok = (
            _digits(got) == _digits(value)
            if f.type == "tel" or "phone" in (r.source or "")
            else norm(got) == norm(value)
        )
        if ok:
            return VERIFIED, detail or "read back and matches", ""
        return MISMATCH, "field shows a different text than was typed", ""

    def _select(self, loc: Any, f: Field, r: Resolution) -> tuple[str, str, str]:
        if not r.option:
            return FAILED, "no option resolved", ""
        loc.select_option(label=r.option, timeout=5000)
        shown = loc.evaluate("e => (e.options[e.selectedIndex] || {}).text || ''")
        if norm(shown) == norm(r.option):
            return VERIFIED, "selected option read back", ""
        return MISMATCH, "selected option differs", ""

    def _radio(self, f: Field, r: Resolution) -> tuple[str, str, str]:
        if not r.option or r.option not in f.options:
            return FAILED, "option not in this group", ""
        idx = f.options.index(r.option)
        radio = locate(self.t, f.group_ords[idx])
        try:
            radio.check(timeout=4000)
        except Exception:  # noqa: BLE001 - custom radio hides the input: click its label instead
            radio.check(force=True, timeout=4000)
        if radio.is_checked():
            return VERIFIED, "option checked (read back)", ""
        return MISMATCH, "radio not checked after click", ""

    def _upload(self, loc: Any, r: Resolution) -> tuple[str, str, str]:
        loc.set_input_files(r.value, timeout=8000)
        variant = r.extra.get("variant", "?")
        try:  # many boards replace the <input> after an upload: reading it back can time out
            n = loc.evaluate("e => (e.files ? e.files.length : 0)", timeout=2500)
        except Exception:  # noqa: BLE001
            n = None
        if n == 1:
            return VERIFIED, f"1 file attached (variant {variant})", ""
        name = Path(str(r.value)).name
        try:
            shown = self.t.get_by_text(name, exact=False).count() > 0
        except Exception:  # noqa: BLE001
            shown = False
        if shown:
            return VERIFIED, f"file name shown on the page (variant {variant})", ""
        if n == 0:
            return MISMATCH, "no file attached after upload", ""
        return UNVERIFIED, "file sent; the page did not show its name: check screenshot", ""

    # combobox / react-select style widgets ------------------------------------------------
    def _visible_options(self) -> Any:
        """Locator of the options that are on screen now (menus of other fields stay hidden)."""
        for sel in _OPTION_SELS:
            loc = self.t.locator(f"{sel} >> visible=true")
            if loc.count():
                return loc
        return self.t.locator(f"{_OPTION_SELS[0]} >> visible=true")

    def _option_texts(self) -> list[str]:
        loc = self._visible_options()
        return [
            re.sub(r"\s+", " ", loc.nth(i).inner_text()).strip()
            for i in range(min(loc.count(), 400))
            if loc.nth(i).inner_text().strip()
        ]

    def _wait_options(self, timeout_ms: int = 4000) -> bool:
        waited = 0
        while waited < timeout_ms:
            if self._visible_options().count():
                return True
            self.page.wait_for_timeout(200)
            waited += 200
        return False

    def _open_list(self, loc: Any) -> list[str]:
        loc.scroll_into_view_if_needed(timeout=4000)
        loc.click(timeout=4000)
        if not self._wait_options(3500):
            loc.press("ArrowDown")
            self._wait_options(1500)
        return self._option_texts()

    def _shown_near(self, loc: Any) -> str:
        return str(
            loc.evaluate(
                """e => { let n = e, out = []; for (let i = 0; i < 4 && n; i++, n = n.parentElement)
                { out.push(n.innerText || ''); } return out.join(' | ').slice(0, 600); }"""
            )
        )

    def _click_option(self, text: str) -> bool:
        opts = self._visible_options()
        for i in range(opts.count()):
            o = opts.nth(i)
            if norm(o.inner_text()) == norm(text):
                o.click(timeout=4000)
                return True
        return False

    def _combobox(self, loc: Any, f: Field, r: Resolution) -> tuple[str, str, str]:
        if r.mode == "typeahead":
            return self._typeahead(loc, f, r)
        want = r.want or Want("text", r.value or "")
        options = real_options(f.options) or real_options(self._open_list(loc))
        if not options:
            self._escape()
            return FAILED, "the list showed no options", ""
        opt = r.option or pick(want, options)
        if not opt and want.kind == "yes_no" and want.text:  # "Yes - remote": exact text first
            opt = pick(Want("text", want.text), options)
        if not opt:
            self._escape()
            return (
                FAILED,
                "your saved answer matches none (or several) of the options",
                f.label,
            )
        if not self._click_option(opt):
            self._open_list(loc)
            if not self._click_option(opt):
                self._escape()
                return FAILED, "could not click the matching option", ""
        self.page.wait_for_timeout(300)
        shown = self._shown_near(loc)
        if norm(opt) in norm(shown):
            return VERIFIED, "selected option shown (read back)", ""
        if want.kind == "dialing":  # the widget shows a flag and "+91", not the country name
            code = re.search(r"\+\d{1,4}", opt)
            if code and code.group(0) in shown.replace(" ", ""):
                return VERIFIED, "dialing code shown (read back)", ""
        return (
            UNVERIFIED,
            "option clicked; the shown value could not be read back: check screenshot",
            "",
        )

    def _typeahead(self, loc: Any, f: Field, r: Resolution) -> tuple[str, str, str]:
        """Type a place and accept the single suggestion that contains the city name."""
        text = r.value or ""
        city = norm(text.split(",")[0])
        loc.scroll_into_view_if_needed(timeout=4000)
        loc.click(timeout=4000)
        loc.fill("", timeout=3000)
        loc.press_sequentially(text.split(",")[0], delay=60, timeout=8000)
        if not self._wait_options(5000):
            self._escape()
            return FAILED, "no suggestions appeared", f.label
        texts = self._option_texts()
        hits = [t for t in texts if city and city in norm(t)]
        same_city = [t for t in hits if norm(t.split(",")[0]) == city]  # not "Bengaluru Rural"
        pool = same_city or hits
        for key in ("region", "country"):  # still several: narrow by the profile's region/country
            if len(pool) > 1 and r.extra.get(key):
                narrowed = [t for t in pool if norm(r.extra[key]) in norm(t)]
                pool = narrowed or pool
        choice = pool[0] if len(pool) == 1 else None
        if not choice or not self._click_option(choice):
            self._escape()
            return FAILED, "suggestions did not point to exactly one place", f.label
        self.page.wait_for_timeout(300)
        if city in norm(self._shown_near(loc)):
            return VERIFIED, "suggestion accepted and shown (read back)", ""
        return UNVERIFIED, "suggestion clicked; value could not be read back: check screenshot", ""

    def _escape(self) -> None:
        try:
            self.page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
