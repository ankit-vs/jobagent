"""SYNTHETIC pages that imitate the *shape* of the LinkedIn Jobs tracker. They are NOT copies of
LinkedIn's real DOM (which the development sandbox cannot see); they exercise the scanner's
loop, tab guard and parsing logic only."""

from __future__ import annotations

import json


def card(i: int, base: int = 1000000000, easy: bool = False) -> str:
    n = base + i
    button = "<button>Easy Apply</button>" if easy else "<button>Apply</button>"
    return (
        f'<li class="card" style="height:120px"><div><a href="/jobs/view/senior-engineer-at-acme-{n}/'
        f'?trackingId=abc"><span>Role {i}</span><span class="visually-hidden">Role {i}</span></a></div>'
        f"<div>Company {i}</div><div>City {i}, India</div><div>Saved 2 days ago</div>{button}"
        f'<button aria-label="Remove">...</button></li>'
    )


def tabs(selected: str = "Saved", saved: int = 25, clickable: bool = True) -> str:
    items = [
        ("Saved", saved),
        ("In Progress", 3),
        ("Applied", 9),
        ("Interview", 0),
        ("Archived", None),
    ]
    out = ['<div role="tablist">']
    for name, count in items:
        label = f"{name} · {count}" if count is not None else name
        sel = "true" if name == selected else "false"
        handler = ' onclick="pick(this)"' if clickable else ""
        out.append(
            f'<button role="tab" aria-selected="{sel}" data-name="{name}"{handler}>{label}</button>'
        )
    out.append("</div>")
    return "".join(out)


def page(body: str, script: str = "") -> str:
    return f"<!doctype html><html><body><main>{body}</main><script>{script}</script></body></html>"


def show_more_page(total: int = 25, per: int = 10, shown_total: int | None = None) -> str:
    cards = [card(i, easy=(i % 5 == 0)) for i in range(total)]
    script = f"""
    const ALL = {json.dumps(cards)}; let n = {per};
    const ul = document.getElementById('list');
    function render() {{ ul.innerHTML = ALL.slice(0, n).join(''); }}
    function more() {{ n += {per}; render(); if (n >= ALL.length) document.getElementById('more').remove(); }}
    render();
    """
    body = (
        tabs("Saved", shown_total if shown_total is not None else total)
        + '<ul id="list"></ul><button id="more" onclick="more()">Show more</button>'
    )
    return page(body, script)


def paginated_page(total: int = 25, per: int = 10) -> str:
    cards = [card(i) for i in range(total)]
    script = f"""
    const ALL = {json.dumps(cards)}; let p = 0;
    function render() {{
      document.getElementById('list').innerHTML = ALL.slice(p*{per}, (p+1)*{per}).join('');
      const nb = document.getElementById('next');
      if ((p+1)*{per} >= ALL.length && nb) nb.remove();
    }}
    function nextPage() {{ p++; render(); }}
    render();
    """
    body = (
        tabs("Saved", total)
        + '<ul id="list"></ul><button id="next" aria-label="Next" onclick="nextPage()">Next</button>'
    )
    return page(body, script)


def infinite_scroll_page(total: int = 30, per: int = 10) -> str:
    cards = [card(i) for i in range(total)]
    script = f"""
    const ALL = {json.dumps(cards)}; let n = {per};
    const ul = document.getElementById('list');
    function render() {{ ul.innerHTML = ALL.slice(0, n).join(''); }}
    window.addEventListener('scroll', () => {{
      if (n < ALL.length && window.innerHeight + window.scrollY >= document.body.scrollHeight - 80) {{ n += {per}; render(); }}
    }});
    render();
    """
    return page(tabs("Saved", total) + '<ul id="list"></ul>', script)


def tab_switch_page(clickable: bool = True) -> str:
    """Opens on the APPLIED tab (jobs 2000...), the Saved tab (jobs 1000...) must be clicked."""
    saved = [card(i, 1000000000) for i in range(6)]
    applied = [card(i, 2000000000) for i in range(4)]
    script = f"""
    const SAVED = {json.dumps(saved)}, APPLIED = {json.dumps(applied)};
    const ul = document.getElementById('list');
    function show(name) {{
      ul.innerHTML = (name === 'Saved' ? SAVED : APPLIED).join('');
      document.querySelectorAll('[role=tab]').forEach(t => t.setAttribute('aria-selected', t.dataset.name === name ? 'true' : 'false'));
    }}
    function pick(el) {{ show(el.dataset.name); }}
    show('Applied');
    """
    body = tabs("Applied", 6, clickable=clickable) + '<ul id="list"></ul>'
    html = page(body, script)
    if not clickable:  # Saved tab present but inert: clicking must not be able to select it
        html = html.replace('onclick="pick(this)"', "")
    return html


def empty_saved_page() -> str:
    return page(tabs("Saved", 0) + '<ul id="list"></ul><p>Nothing saved yet</p>')


def login_page() -> str:
    return page('<form class="login__form"><input id="username" name="session_key"></form>')


def job_page(kind: str, employer_url: str = "") -> str:
    if kind == "easy":
        control = '<button class="jobs-apply-button" aria-label="Easy Apply to Role at Acme">Easy Apply</button>'
    elif kind == "external_new_tab":
        control = f'<a class="jobs-apply-button" aria-label="Apply on company website" href="{employer_url}" target="_blank">Apply</a>'
    elif kind == "external_same_tab":
        control = f'<a class="jobs-apply-button" aria-label="Apply on company website" href="{employer_url}">Apply</a>'
    elif kind == "external_nothing":
        control = '<button class="jobs-apply-button" aria-label="Apply on company website" onclick="void 0">Apply</button>'
    elif kind == "none":
        control = "<p>nothing to click</p>"
    elif kind == "closed":
        control = "<p>No longer accepting applications</p>"
    elif kind == "applied":
        control = "<p>Applied 3 days ago</p><a href='#'>See application status</a>"
    else:
        raise ValueError(kind)
    dialog = ""
    if kind == "external_new_tab":
        dialog = ""
    return page(f"<h1>Role</h1>{control}{dialog}")


def did_you_apply_dialog() -> str:
    return page(
        '<h1>Role</h1><div role="dialog" id="d"><p>Did you apply?</p><button onclick="document.getElementById(\'d\').remove()" '
        'aria-label="Dismiss">x</button><button id="yes">Yes</button></div>'
        '<script>document.addEventListener("keydown",e=>{if(e.key==="Escape")document.getElementById("d")?.remove()})</script>'
    )


def linkedin_like_page(active: str = "Saved", total: int = 12) -> str:
    """Mimics the REAL tracker markup seen in a user snapshot: tabs are <div role=radio> pills holding
    <input type=checkbox checked> + <label>; the active state is the checked input and each card's link text is one
    glued string '<T> (Verified job)<T> <Company> · <Place>Posted 1d ago'."""
    pills = []
    for name, count in [
        ("Saved", total),
        ("In Progress", 43),
        ("Applied", 131),
        ("Interview", 0),
        ("Archived", None),
    ]:
        label = f"{name} · {count}" if count is not None else name
        on = name == active
        style = (
            "background:rgb(0,115,85);color:rgb(255,255,255)"
            if on
            else "background:rgba(0,0,0,0);color:rgb(60,60,60)"
        )
        chk = " checked" if on else ""
        pills.append(
            f'<div class="pill" role="radio" data-name="{name}" style="display:inline-block;padding:8px" '
            f'onclick="pick(this)"><div><input type="checkbox" id="c{name.replace(chr(32), chr(95))}"{chk}>'
            f'<label for="c{name.replace(chr(32), chr(95))}" style="{style}">{label}</label></div></div>'
        )
    base = 1000000000 if active == "Saved" else 2000000000
    cards = "".join(
        f'<div class="row"><a href="/jobs/view/{base + i}/"><span>Role {i} (Verified job)Role {i} '
        f"Company {i} · City {i} (Hybrid)Posted {i + 1}d ago</span></a><button>Apply</button></div>"
        for i in range(total)
    )
    script = """
    function pick(el){ document.querySelectorAll('.pill').forEach(p => {
      const on = p === el;
      p.querySelector('input').checked = on; });
      if (el.dataset.name === 'Saved') document.getElementById('list').innerHTML = __ROWS__; }
    """.replace(
        "__ROWS__",
        json.dumps(
            "".join(
                f'<div class="row"><a href="/jobs/view/{1000000000 + i}/"><span>Role {i} (Verified job)Role {i} '
                f"Company {i} · City {i} (Hybrid)Posted {i + 1}d ago</span></a><button>Apply</button></div>"
                for i in range(total)
            )
        ),
    )
    return page("".join(pills) + f'<div id="list">{cards}</div>', script)
