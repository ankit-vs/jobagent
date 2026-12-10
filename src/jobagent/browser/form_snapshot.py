"""Read-only capture of an employer application page's STRUCTURE (labels, types, options).

Purpose: design and measure the Universal Form Engine's rules on the user's real forms and build offline
test fixtures. It never types, clicks or submits, never reads field values, and writes no page HTML.
Only the question text, control types, required flags, option texts and hints are recorded.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..engine.detect import host_of, path_shape
from ..logging_setup import log_event
from ..runctx import RunContext
from .pacing import Pacer
from .session import NavigationError, safe_goto

log = logging.getLogger("jobagent.form_snapshot")

# Values are never read (no `.value`, no `.checked`); only labels, types and option texts.
FORM_JS = r"""
() => {
  const clean = (s, n = 200) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const text = (el) => clean(el && (el.innerText || el.textContent));
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const byId = (id) => id ? document.getElementById(id) : null;
  const labelOf = (el) => {
    const out = [];
    if (el.labels && el.labels.length) Array.from(el.labels).forEach(l => out.push(text(l)));
    const al = el.getAttribute('aria-label'); if (al) out.push(clean(al));
    const lb = el.getAttribute('aria-labelledby');
    if (lb) lb.split(/\s+/).forEach(id => { const n = byId(id); if (n) out.push(text(n)); });
    if (!out.length) { const w = el.closest('label'); if (w) out.push(text(w)); }
    return out.filter(Boolean)[0] || '';
  };
  const groupLabel = (el) => {
    const g = el.closest('fieldset, [role=radiogroup], [role=group]');
    if (!g) return '';
    const lg = g.querySelector('legend'); if (lg) return text(lg);
    const al = g.getAttribute('aria-label'); if (al) return clean(al);
    const lb = g.getAttribute('aria-labelledby'); if (lb) { const n = byId(lb.split(/\s+/)[0]); if (n) return text(n); }
    return '';
  };
  const sel = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image]):not([type=reset]), ' +
    'textarea, select, [role=combobox], [role=textbox], [role=switch], [role=radio], [role=checkbox], [role=listbox]';
  const controls = []; const groups = new Map();
  document.querySelectorAll(sel).forEach((el, i) => {
    const tag = el.tagName.toLowerCase();
    const type = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase()
      : tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea' : (el.getAttribute('role') || tag);
    if (el.closest('[aria-hidden=true]') && !visible(el)) return;
    const name = el.getAttribute('name') || '';
    const label = labelOf(el) || clean(el.getAttribute('placeholder')) ;
    const required = !!(el.required || el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(label));
    const base = {
      type, label: label.replace(/\s*\*\s*$/, ''), required, visible: visible(el),
      autocomplete: el.getAttribute('autocomplete') || '', name: clean(name, 60),
      placeholder: clean(el.getAttribute('placeholder'), 80),
      accept: el.getAttribute('accept') || '', maxlength: el.getAttribute('maxlength') || '',
      multiple: !!el.multiple,
    };
    if (type === 'radio' || type === 'checkbox') {
      const group = groupLabel(el);
      const key = type + ':' + (name || group || ('i' + i));
      const optionText = label || text(el.parentElement);
      if (type === 'radio' || (name && document.querySelectorAll('input[type=checkbox][name="' + name + '"]').length > 1)) {
        if (!groups.has(key)) { const g = {...base, type: type === 'radio' ? 'radio-group' : 'checkbox-group',
          label: group || '', options: []}; groups.set(key, g); controls.push(g); }
        groups.get(key).options.push(optionText);
        if (el.required) groups.get(key).required = true;
        return;
      }
      base.label = label || text(el.parentElement); base.group = group;
    }
    if (type === 'select') {
      base.options = Array.from(el.options).slice(0, 80).map(o => clean(o.textContent, 80));
      base.options_total = el.options.length;
    }
    controls.push(base);
  });
  const hosts = (q, attr) => Array.from(new Set(Array.from(document.querySelectorAll(q)).map(e => {
    try { return new URL(e.getAttribute(attr), location.href).hostname.toLowerCase(); } catch (x) { return ''; }
  }).filter(Boolean)));
  const body = ((document.body && document.body.innerText) || '').slice(0, 6000).toLowerCase();
  const buttons = Array.from(document.querySelectorAll('button, [role=button], a[role=button], input[type=submit]'))
    .filter(visible).map(b => clean(b.innerText || b.value || b.getAttribute('aria-label'), 60)).filter(Boolean);
  return {
    title: clean(document.title, 120),
    headings: Array.from(document.querySelectorAll('h1, h2')).filter(visible).slice(0, 8).map(h => text(h)),
    forms: document.forms.length,
    controls,
    buttons: Array.from(new Set(buttons)).slice(0, 30),
    iframe_hosts: hosts('iframe[src]', 'src').slice(0, 12),
    script_hosts: hosts('script[src]', 'src').slice(0, 40),
    shadow_hosts: Array.from(document.querySelectorAll('*')).filter(e => e.shadowRoot).length,
    captcha: !!document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha'),
    login_hint: /(sign in|log in|create (an )?account|register)/.test(body),
  };
}
"""

_RENDER_PROBE = (
    "() => document.querySelectorAll('input:not([type=hidden]), textarea, select').length"
    " + document.querySelectorAll('iframe').length"
)


def wait_rendered(page: Any, timeout_s: float = 8.0) -> bool:
    """Single-page apps render after load. Wait (bounded) until some input or iframe exists.

    Returns True if something rendered. Never raises; a page with no form simply times out.
    """
    try:
        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception:  # noqa: BLE001
        pass
    waited = 0.0
    while waited < timeout_s:
        try:
            if page.evaluate(_RENDER_PROBE) > 0:
                page.wait_for_timeout(800)  # let late fields appear
                return True
        except Exception:  # noqa: BLE001 - page may be navigating
            pass
        page.wait_for_timeout(500)
        waited += 0.5
    return False


def summarize(data: dict[str, Any]) -> dict[str, Any]:
    controls = data.get("controls", [])
    kinds: dict[str, int] = {}
    for c in controls:
        kinds[c["type"]] = kinds.get(c["type"], 0) + 1
    visible = [c for c in controls if c.get("visible")]
    return {
        "controls": len(controls),
        "visible_controls": len(visible),
        "required": sum(1 for c in controls if c.get("required")),
        "without_label": sum(1 for c in controls if not c.get("label")),
        "by_type": dict(sorted(kinds.items(), key=lambda kv: -kv[1])),
    }


def render_text(shape: str, data: dict[str, Any]) -> str:
    s = data["summary"]
    lines = [
        f"# Form structure: {shape}",
        f"title: {data.get('title', '')}",
        f"controls: {s['controls']} (visible {s['visible_controls']}, required {s['required']}, "
        f"no label {s['without_label']})  types: {s['by_type']}",
        f"buttons: {data.get('buttons')}",
        f"iframes: {data.get('iframe_hosts')}  shadow hosts: {data.get('shadow_hosts')}  "
        f"captcha: {data.get('captcha')}  login hint: {data.get('login_hint')}",
        "",
    ]
    for i, c in enumerate(data.get("controls", []), 1):
        opts = c.get("options")
        extra = f"  options={opts[:8]}{'...' if opts and len(opts) > 8 else ''}" if opts else ""
        hint = f"  autocomplete={c['autocomplete']}" if c.get("autocomplete") else ""
        req = "*" if c.get("required") else " "
        vis = "" if c.get("visible") else "  (hidden)"
        lines.append(
            f"{i:>3}{req} [{c['type']}] {c.get('label') or '(no label)'}{hint}{extra}{vis}"
        )
    return "\n".join(lines)


def _safe_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "page"


def capture_form(page: Any, url: str, ctx: RunContext, pacer: Pacer, index: int) -> list[Path]:
    """Open one employer URL (no clicks, no typing) and write structure JSON + .txt + screenshot."""
    host = host_of(url)
    if not url.startswith(("http://", "https://")) or not host or host.endswith("linkedin.com"):
        raise NavigationError(f"not an employer URL: {url.split('?')[0]}")
    safe_goto(page, url)
    rendered = wait_rendered(page)
    pacer.settle(page)
    data = page.evaluate(FORM_JS)
    data["summary"] = summarize(data)
    data["rendered"] = rendered
    shape = host + path_shape(url)
    data["url_shape"] = shape
    ctx.screenshot(page, f"form-{_safe_name(host)}")
    out_dir = ctx.run_dir / "forms"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{index:02d}-{_safe_name(host)}"
    jpath, tpath = out_dir / f"{stem}.json", out_dir / f"{stem}.txt"
    jpath.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tpath.write_text(render_text(shape, data), encoding="utf-8")
    log_event(
        log, "form_captured", host=host, controls=data["summary"]["controls"], rendered=rendered
    )
    return [tpath, jpath]


def employer_host_ok(url: str) -> bool:
    p = urlparse(url)
    return (
        p.scheme in ("http", "https")
        and bool(p.hostname)
        and not (p.hostname or "").endswith("linkedin.com")
    )
