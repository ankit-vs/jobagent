"""Live form extraction and element location for the Universal Form Engine (read-only).

`EXTRACT_JS` returns the same control structure as `agent snapshot form` (form_snapshot.FORM_JS)
plus what the executor needs to find each control again: `ord` (position in document order among
the matched controls), `id`, the `section` heading, and for radio/checkbox groups the `ord` of every
option. Values (`.value`, `.checked`) are never read here.
"""

from __future__ import annotations

from typing import Any

SELECTOR = (
    "input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image])"
    ":not([type=reset]), textarea, select, [role=combobox], [role=textbox], [role=switch], "
    "[role=radio], [role=checkbox], [role=listbox]"
)

EXTRACT_JS = r"""
(sel) => {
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
  const sectionOf = (el) => {
    let n = el;
    for (let i = 0; i < 8 && n; i++, n = n.parentElement) {
      let p = n.previousElementSibling;
      while (p) { if (/^H[1-4]$/.test(p.tagName)) return text(p); p = p.previousElementSibling; }
    }
    return '';
  };
  const all = Array.from(document.querySelectorAll(sel));
  const controls = []; const groups = new Map();
  all.forEach((el, i) => {
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || '';
    const itype = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : '';
    const type = role === 'combobox' ? 'combobox'
      : tag === 'input' ? itype : tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea' : (role || tag);
    if (el.closest('[aria-hidden=true]') && !visible(el) && type !== 'file') return;
    const name = el.getAttribute('name') || '';
    let label = labelOf(el);
    const wrapPh = el.closest('div') && el.closest('div').parentElement
      ? clean(((el.closest('div').parentElement.querySelector('[class*=placeholder]') || {}).textContent), 80) : '';
    if (!label) label = clean(el.getAttribute('placeholder'));
    const required = !!(el.required || el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(label));
    const base = {
      ord: i, type, id: el.id || '', label: label.replace(/\s*\*\s*$/, ''), required, visible: visible(el),
      autocomplete: el.getAttribute('autocomplete') || '', name: clean(name, 60),
      placeholder: clean(el.getAttribute('placeholder'), 80) || wrapPh,
      accept: el.getAttribute('accept') || '', multiple: !!el.multiple,
      popup: role === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox' || role === 'listbox',
      section: sectionOf(el),
    };
    if (type === 'radio' || type === 'checkbox') {
      const group = groupLabel(el);
      const key = type + ':' + (name || group || ('i' + i));
      const optionText = label || text(el.parentElement);
      const multi = type === 'checkbox' && name && document.querySelectorAll('input[type=checkbox][name="' + name + '"]').length > 1;
      if (type === 'radio' || multi) {
        if (!groups.has(key)) {
          const g = {...base, type: type === 'radio' ? 'radio-group' : 'checkbox-group',
            label: group || '', options: [], group_ords: []};
          groups.set(key, g); controls.push(g);
        }
        const g = groups.get(key); g.options.push(optionText); g.group_ords.push(i);
        if (el.required) g.required = true;
        return;
      }
      base.label = label || text(el.parentElement);
    }
    if (type === 'select') {
      base.options = Array.from(el.options).slice(0, 120).map(o => clean(o.textContent, 80));
    }
    controls.push(base);
  });
  const buttons = Array.from(document.querySelectorAll('button, [role=button], a, input[type=submit]'))
    .filter(visible).map(b => clean(b.innerText || b.value || b.getAttribute('aria-label'), 60)).filter(Boolean);
  const hosts = (q, attr) => Array.from(new Set(Array.from(document.querySelectorAll(q)).map(e => {
    try { return new URL(e.getAttribute(attr), location.href).hostname.toLowerCase(); } catch (x) { return ''; }
  }).filter(Boolean)));
  return {
    title: clean(document.title, 120),
    headings: Array.from(document.querySelectorAll('h1, h2')).filter(visible).slice(0, 8).map(h => text(h)),
    controls, buttons: Array.from(new Set(buttons)).slice(0, 60),
    iframe_hosts: hosts('iframe[src]', 'src').slice(0, 12),
    captcha: !!document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha'),
    login_hint: /(sign in|log in|create (an )?account|register)/.test(((document.body && document.body.innerText) || '').slice(0, 3000).toLowerCase()),
    body_hint: ((document.body && document.body.innerText) || '').slice(0, 3000).toLowerCase(),
  };
}
"""


def extract(page_or_frame: Any) -> dict[str, Any]:
    """Run the extractor on a Playwright Page or Frame (read-only)."""
    data = page_or_frame.evaluate(EXTRACT_JS, SELECTOR)
    assert isinstance(data, dict)
    return data


def locate(page_or_frame: Any, ord_: int) -> Any:
    """Locator for the control at document-order position `ord_` (same query as extract)."""
    return page_or_frame.locator(SELECTOR).nth(ord_)
