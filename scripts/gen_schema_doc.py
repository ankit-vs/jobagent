#!/usr/bin/env python3
"""Generate docs/SCHEMA.md from the code, so it cannot drift from it.

    python scripts/gen_schema_doc.py           # rewrite docs/SCHEMA.md
    python scripts/gen_schema_doc.py --check   # exit 1 if the file is out of date (tests run this)

Covers: SQLite schema (from the migrations), job state machine, CLI commands, config and profile
models, and a module map (first docstring line of every module). Output is deterministic and holds
no personal values: only names, types and code defaults.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import pkgutil
import sqlite3
import sys
import types
import typing
from pathlib import Path

from pydantic import BaseModel

import jobagent
from jobagent import cli, config, db, state_machine
from jobagent.profile import models as profile_models

OUT = Path(__file__).resolve().parents[1] / "docs" / "SCHEMA.md"


def type_name(tp: object) -> str:
    """Readable, deterministic type text (no memory addresses, Annotated metadata dropped)."""
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is typing.Annotated:
        return type_name(args[0])
    if origin in (typing.Union, types.UnionType):
        return " | ".join(type_name(a) for a in args)
    if origin is typing.Literal:
        return "Literal[" + ", ".join(repr(a) for a in args) + "]"
    if origin is not None:
        return (
            f"{getattr(origin, '__name__', str(origin))}[{', '.join(type_name(a) for a in args)}]"
        )
    if tp is type(None):
        return "None"
    return getattr(tp, "__name__", str(tp))


def table(headers: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(c.replace("|", "/") for c in r) + " |" for r in rows]
    return out + [""]


def db_section() -> list[str]:
    conn = sqlite3.connect(":memory:")
    db.migrate(conn)
    out = [f"## Database (SQLite, schema version {db.LATEST_VERSION})", ""]
    out += ["Migrations are append-only in `db.MIGRATIONS`; this section is read from them.", ""]
    names = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
            " AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    for name in names:
        out.append(f"### `{name}`")
        rows = []
        for _cid, col, typ, notnull, default, pk in conn.execute(f"PRAGMA table_info({name})"):
            flags = ", ".join(f for f, on in (("PK", pk), ("NOT NULL", notnull)) if on)
            rows.append([f"`{col}`", typ or "", flags, "" if default is None else f"`{default}`"])
        out += table(["column", "type", "flags", "default"], rows)
        fks = [
            f"`{f[3]}` -> `{f[2]}.{f[4]}`" for f in conn.execute(f"PRAGMA foreign_key_list({name})")
        ]
        idx = [
            f"`{i[1]}`{' (unique)' if i[2] else ''}"
            for i in conn.execute(f"PRAGMA index_list({name})")
            if not i[1].startswith("sqlite_autoindex")
        ]
        if fks:
            out.append("Foreign keys: " + ", ".join(fks) + "  ")
        if idx:
            out.append("Indexes: " + ", ".join(idx))
        if fks or idx:
            out.append("")
    return out


def states_section() -> list[str]:
    out = ["## Job state machine (`state_machine.ALLOWED`)", ""]
    out += [
        "Every transition is validated and logged to `events`.",
        "Change states only through `state_machine`.",
        "",
    ]
    rows = [
        [
            f"`{s.value}`",
            ", ".join(f"`{d.value}`" for d in sorted(dst, key=lambda x: x.value)) or "(final)",
        ]
        for s, dst in state_machine.ALLOWED.items()
    ]
    return out + table(["from", "may move to"], rows)


def cli_section() -> list[str]:
    out = ["## CLI commands (`agent ...`)", ""]
    parser = cli.build_parser()
    rows: list[list[str]] = []

    def walk(p: argparse.ArgumentParser, prefix: str) -> None:
        subs = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs:
            flags = sorted(
                o
                for a in p._actions
                for o in a.option_strings
                if o.startswith("--") and o != "--help"
            )
            rows.append([f"`{prefix}`", " ".join(f"`{f}`" for f in flags)])
            return
        for sp in subs:
            for name, child in sorted(sp.choices.items()):
                walk(child, f"{prefix} {name}".strip())

    walk(parser, "agent")
    return out + table(["command", "options"], rows)


def models_section(title: str, module: object, root: type[BaseModel]) -> list[str]:
    out = [f"## {title}", ""]
    classes = [
        c
        for _, c in inspect.getmembers(module, inspect.isclass)
        if issubclass(c, BaseModel)
        and c.__module__ == getattr(module, "__name__", "")
        and not c.__name__.startswith("_")
    ]
    classes.sort(key=lambda c: (c is not root, c.__name__))
    for cls in classes:
        out.append(f"### `{cls.__name__}`")
        doc = (cls.__doc__ or "").strip().splitlines()
        if doc:
            out.append(doc[0])
            out.append("")
        rows = []
        for fname, f in cls.model_fields.items():
            if f.is_required():
                default = "required"
            elif f.default_factory is not None:
                default = "(factory)"
            else:
                default = f"`{f.default!r}`"[:44]
            rows.append([f"`{fname}`", f"`{type_name(f.annotation)}`", default])
        out += table(["field", "type", "default"], rows)
    return out


def modules_section() -> list[str]:
    out = ["## Module map (first line of each module docstring)", ""]
    rows = []
    for m in sorted(pkgutil.walk_packages(jobagent.__path__, "jobagent."), key=lambda x: x.name):
        mod = importlib.import_module(m.name)
        doc = (mod.__doc__ or "").strip().splitlines()
        rows.append(
            [f"`{m.name.replace('jobagent.', '')}{'/' if m.ispkg else ''}`", doc[0] if doc else ""]
        )
    return out + table(["module", "purpose"], rows)


def build() -> str:
    parts = [
        ["# Schema reference", ""],
        [
            "Generated by `python scripts/gen_schema_doc.py` from the code. Do not edit by hand:",
            "a test fails when this file is out of date.",
            "Layers and recipes: `docs/ARCHITECTURE.md`.",
            "",
        ],
        db_section(),
        states_section(),
        cli_section(),
        models_section("Config model (`~/.job-agent/config.json`)", config, config.Config),
        models_section(
            "Profile model (`~/.job-agent/profile.yaml`)", profile_models, profile_models.Profile
        ),
        modules_section(),
    ]
    return "\n".join(line for part in parts for line in part).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    text = build()
    if ap.parse_args().check:
        if not OUT.is_file() or OUT.read_text() != text:
            print("docs/SCHEMA.md is out of date: run `python scripts/gen_schema_doc.py`")
            return 1
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
