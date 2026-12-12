"""`agent form coverage|fill`: Universal Form Engine v1 on employer application forms.

`coverage` is offline (reads saved `agent snapshot form` JSON). `fill` opens a real form in the
dedicated Chrome, fills it from YOUR verified profile and answers, reads every field back and
saves a screenshot. It NEVER clicks Submit / Next / "Autofill": there is no submit option.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import repo
from .ats.base import Adapter
from .ats.greenhouse import GreenhouseAdapter
from .browser.form_snapshot import employer_host_ok, wait_rendered
from .browser.session import NavigationError, launch_agent_chrome, safe_goto
from .cli_ai import ai_drafts
from .cli_interactive import ask_in_terminal, learn_from_browser
from .cli_runtime import EXIT_ERROR, EXIT_OK, config_for, first_page, guarded, limits, short
from .engine.detect import host_of, path_shape
from .engine.executor import FieldResult
from .engine.learn import askable, merge_results
from .engine.locations import canonical_country, countries_from_page_text
from .engine.render import banner, rule, section, table
from .engine.skills import load_book
from .engine.ufe import (
    Analysis,
    analyze,
    coverage,
    needs_user,
    render_coverage,
    render_results,
    result_counts,
    run_page,
    write_report,
)
from .engine.values import ASK, NEVER, JobContext
from .logging_setup import log_event
from .paths import Paths, get_paths
from .profile.models import Profile
from .profile.store import AnswerBank, ProfileError, load_profile
from .runctx import RunContext

log = logging.getLogger("jobagent.form")
ADAPTERS: list[Adapter] = [GreenhouseAdapter()]


def adapter_for(url: str) -> Adapter:
    for a in ADAPTERS:
        if a.matches(url):
            return a
    return Adapter()


def _load_inputs(paths: Paths) -> tuple[Profile, AnswerBank] | None:
    try:
        profile = load_profile(paths)
        bank = AnswerBank.load(paths)
    except ProfileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return None
    if profile is None:
        print("ERROR: no profile yet. Run: agent profile", file=sys.stderr)
        return None
    return profile, bank


def _country(arg: str | None) -> tuple[str | None, bool]:
    """(canonical country or None, ok). An unknown --country is refused, never guessed."""
    if not arg:
        return None, True
    c = canonical_country(arg)
    if c is None:
        print(f"ERROR: unknown country '{arg}' (use a full country name). Nothing was run.",
              file=sys.stderr)  # fmt: skip
        return None, False
    return c, True


# -- coverage (offline) -------------------------------------------------------------------------


def _snapshot_files(paths: Paths, given: list[str]) -> list[Path]:
    if given:
        return [Path(g).expanduser() for g in given]
    return sorted(
        p for p in paths.runs_dir.glob("*/forms/*.json") if not p.name.startswith("fill-")
    )


def cmd_form_coverage(args: argparse.Namespace) -> int:
    paths = get_paths()
    country, ok = _country(args.country)
    if not ok:
        return EXIT_ERROR
    loaded = _load_inputs(paths)
    if loaded is None:
        return EXIT_ERROR
    profile, bank = loaded
    files = _snapshot_files(paths, args.paths)
    book = load_book(paths.root / "skills.yaml")
    print(banner("FORM COVERAGE", f"{len(files)} saved form file(s)  ·  offline, nothing opened"))
    rows: list[list[str]] = []
    failed = 0
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or "controls" not in data:
                raise ValueError("not a form snapshot (no 'controls')")
        except (OSError, ValueError) as e:
            print(f"\n{f.name}: SKIPPED ({e})")
            failed += 1
            continue
        job = JobContext(country=country or profile.residence.country or None, title="",
                         description="", company="", skills=book)  # fmt: skip
        a = analyze(data, profile, bank, job)
        print()
        print(render_coverage(f"{f.parent.parent.name} / {f.name}", a))
        c = coverage(a)["counts"]
        rows.append([f.name[:34], a.kind.replace("_", " "), str(c.get("fields", 0)),
                     str(c.get("would_fill", 0)), str(c.get("would_ask", 0)),
                     str(c.get("would_skip", 0))])  # fmt: skip
    if not rows:
        print("COVERAGE FAIL: no form snapshots were examined. Create some with: "
              "agent snapshot form --limit 5", file=sys.stderr)  # fmt: skip
        return EXIT_ERROR
    print()
    print(section("SUMMARY"))
    print(table(["form", "page", "fields", "fill", "ask", "blank"], rows))
    print(rule())
    print(
        f"COVERAGE DONE: {len(rows)} form(s) examined" + (f", {failed} skipped" if failed else "")
    )
    return EXIT_OK


# -- fill (live, dry-run) -----------------------------------------------------------------------


def _pick_jobs(conn: Any, args: argparse.Namespace) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if args.url:
        if not employer_host_ok(args.url):
            return []
        return [{"id": None, "linkedin_job_id": "-", "employer_url": args.url, "title": "",
                 "company": "", "location": "", "country": None, "description": ""}]  # fmt: skip
    done = ("SUBMITTED", "SUBMITTED_UNVERIFIED", "VERIFIED", "LINKEDIN_UPDATED", "ALREADY_APPLIED")
    skipped = ("SKIPPED_LOW_SCORE", "SKIPPED_FILTER", "SKIPPED_EASY_APPLY", "AWAITING_DECISION")
    bad = done if args.job_id else done + skipped  # an explicit --job-id may pick a skipped job
    sql = (
        "SELECT * FROM jobs WHERE employer_url IS NOT NULL AND state NOT IN ("
        + ",".join("'" + b + "'" for b in bad)
        + ") "
    )
    rows = conn.execute(sql + "ORDER BY COALESCE(score,0) DESC, id").fetchall()
    for r in rows:
        d = dict(r)
        if args.job_id and d["linkedin_job_id"] not in args.job_id:
            continue
        if (
            not args.job_id
            and args.ats
            and (d.get("ats") or "") != args.ats
            and adapter_for(d["employer_url"]).name != args.ats
        ):
            continue
        if not employer_host_ok(d["employer_url"]):
            continue
        out.append(d)
        if len(out) >= args.limit and not args.job_id:
            break
    return out


def _queue(conn: Any, job_id: int, host: str, a: Any, results: list[Any]) -> tuple[int, set[str]]:
    """Queue what only the user can answer; returns (new questions, keys still asked)."""
    from .profile.store import label_key

    asked: dict[str, tuple[Any, str]] = {}
    done = {r.fid for r in results if r.status in ("verified", "unverified", "mismatch")}
    for f in a.fields:
        r = a.resolutions[f.fid]
        if f.required and r.status in (ASK, NEVER) and f.fid not in done:
            asked[f.fid] = (f, r.reason)
    for f, why in needs_user(results, a):
        asked.setdefault(f.fid, (f, why))
    new = 0
    keys: set[str] = set()
    for f, why in asked.values():
        m = a.matches.get(f.fid)
        keys.add(label_key(f.label) or f"unlabeled-{f.type}")
        new += repo.queue_question(conn, job_id, host, f.label, f.type, f.options, f.required,
                                   m.intent if m else None, why)  # fmt: skip
    return new, keys


def _open_form(page: Any, adapter: Adapter, url: str, pacer: Any) -> None:
    safe_goto(page, url)
    wait_rendered(page)
    pacer.settle(page)


def cmd_form_fill(args: argparse.Namespace) -> int:
    paths = get_paths()
    country_arg, ok = _country(args.country)
    if not ok:
        return EXIT_ERROR
    if not (args.job_id or args.url or args.ats):
        print("ERROR: choose what to open: --job-id ID [ID...] | --url URL | --ats greenhouse",
              file=sys.stderr)  # fmt: skip
        return EXIT_ERROR
    loaded = _load_inputs(paths)
    if loaded is None:
        return EXIT_ERROR
    profile, bank = loaded

    def body(ctx: RunContext) -> int:
        assert ctx.conn is not None
        cfg = config_for(paths)
        jobs = _pick_jobs(ctx.conn, args)
        if args.job_id:
            known = {j["linkedin_job_id"] for j in jobs}
            unknown = [i for i in args.job_id if i not in known]
            if unknown:
                print(f"ERROR: no saved job with an employer link for: {', '.join(unknown)}. "
                      "Nothing was run.", file=sys.stderr)  # fmt: skip
                return EXIT_ERROR
        if not jobs:
            n = ctx.conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE employer_url IS NOT NULL"
            ).fetchone()[0]
            q = "SELECT ats, COUNT(*) FROM jobs WHERE employer_url IS NOT NULL GROUP BY ats"
            hist = {r[0] or "unknown": r[1] for r in ctx.conn.execute(q)}
            print(f"FORM FILL: no matching jobs. Jobs with an employer URL: {n} (by ATS: {hist}). "
                  "Use --ats <name> from that list, --job-id, or --url; run 'agent resolve-apply "
                  "--click' to learn more employer URLs.", file=sys.stderr)  # fmt: skip
            return EXIT_ERROR
        _, pacer = limits(cfg, ctx, args.slow)
        print(banner("FORM FILL  ·  dry run", f"{len(jobs)} form(s)"))
        print(" Nothing is submitted. Submit, Next and 'Autofill' are never clicked.")
        processed = 0
        summary: list[list[str]] = []
        with launch_agent_chrome(cfg, paths) as context:
            page = first_page(context)
            for i, job in enumerate(jobs, 1):
                ctx.check_stop()
                if i > 1:
                    pacer.between_jobs(page, i - 1, len(jobs))
                url = job["employer_url"]
                host = host_of(url)
                label = f"{job['linkedin_job_id']} {host}"
                try:
                    done = _one_form(ctx, page, job, url, host, profile, bank, args,
                                     country_arg, pacer, i)  # fmt: skip
                except NavigationError as e:
                    print(f"\n  [{i}/{len(jobs)}] {label}: FAILED {short(str(e), 90)}")
                    continue
                if done:
                    processed += 1
                    summary.append([f"{i}", host[:34], *[str(done[k]) for k in
                                    ("filled", "check", "failed", "need", "blank")]])  # fmt: skip
        print()
        print(section("SUMMARY"))
        if summary:
            print(table(["#", "form", "filled", "check", "failed", "need you", "blank"], summary))
        print(rule())
        print(f"FORM FILL DONE: {processed} of {len(jobs)} form(s) processed")
        print(f"  reports:     {ctx.run_dir}/forms/fill-*.txt")
        print(f"  screenshots: {ctx.run_dir}/screenshots/")
        if processed:
            print("NEXT: agent review --questions    (answer what the forms asked)")
        return EXIT_OK if processed else EXIT_ERROR

    return guarded(paths, "form-fill", body)


def _widen_countries(jc: JobContext, page: Any) -> None:
    """The saved card may show one city of a multi-city job: add countries the page itself names."""
    try:
        text = page.inner_text("body", timeout=4000)
    except Exception:  # noqa: BLE001 - a missing hint only means fewer countries are known
        return
    extra = countries_from_page_text(text)
    merged = list(dict.fromkeys([*jc.all_countries, *extra]))
    if len(merged) > 1:
        jc.countries = tuple(merged)


def _interact(args: argparse.Namespace, ctx: RunContext, page: Any, adapter: Adapter,
              a: Analysis, results: list[FieldResult], profile: Profile, bank: AnswerBank,
              jc: JobContext) -> tuple[Analysis, list[FieldResult]]:  # fmt: skip
    """--ask: answer empty fields in the terminal and type them in; --learn: remember hand-typed."""
    target = adapter.target(page)
    if args.ask or getattr(args, "ai", False):
        drafts = {}
        if getattr(args, "ai", False):
            drafts = ai_drafts(get_paths(), profile, bank, askable(a, results),
                               job_title=jc.title, company=jc.company,
                               with_resume=not getattr(args, "no_resume", False),
                               show_prompt=getattr(args, "show_prompt", False))  # fmt: skip
        hints = {
            c: f"{profile.pay[c].expected} {profile.pay[c].currency}"
            for c in jc.all_countries
            if c in profile.pay and profile.pay[c].expected
        }
        typed = ask_in_terminal(a, results, bank, drafts, hints)
        if typed:
            a2, r2 = run_page(target, page, profile, bank, jc, execute=True,
                              check_stop=ctx.check_stop, session=typed,
                              only_labels=set(typed))  # fmt: skip
            if a2.kind == "application_form" and not a2.problems:
                results = merge_results(results, r2, a.fields)  # keep the first analysis
    if args.learn:
        learn_from_browser(target, a, results, bank)
    return a, results


@dataclass
class Prepared:
    """A form that has been opened, analysed, filled and reported (nothing submitted)."""

    adapter: Adapter
    work: Any  # the page the form is on (a new tab if Apply opened one)
    a: Analysis
    results: list[FieldResult]
    jc: JobContext
    execute: bool


def _prepare_form(
    ctx: RunContext, page: Any, job: dict[str, Any], url: str, host: str, profile: Profile,
    bank: AnswerBank, args: argparse.Namespace, country_arg: str | None, pacer: Any, index: int,
) -> Prepared:  # fmt: skip
    adapter = adapter_for(url)
    execute = (adapter.fill_allowed or args.any_host) and not args.plan_only
    _open_form(page, adapter, url, pacer)
    adapter.wait_for_form(page)
    jc = JobContext.from_job(job)
    jc.skills = load_book(get_paths().root / "skills.yaml")
    if country_arg:
        jc.country = country_arg
        jc.countries = ()
    else:
        _widen_countries(jc, page)
    work = page
    a, results = run_page(adapter.target(work), work, profile, bank, jc, execute=execute,
                          check_stop=ctx.check_stop)  # fmt: skip
    if a.kind == "job_details":
        nxt = adapter.open_apply_form(work)
        if nxt is not None:
            work = nxt
            wait_rendered(work)
            pacer.settle(work)
            if not country_arg:
                _widen_countries(jc, work)
            a, results = run_page(adapter.target(work), work, profile, bank, jc, execute=execute,
                                  check_stop=ctx.check_stop)  # fmt: skip
    if results and (args.ask or args.learn or getattr(args, "ai", False)):
        a, results = _interact(args, ctx, work, adapter, a, results, profile, bank, jc)
    ctx.screenshot(work, f"fill-{host.replace('.', '-')[:30]}", full_page=True)
    meta = {"adapter": adapter.name, "url_shape": host + path_shape(url),
            "executed": bool(execute and results), "job": job["linkedin_job_id"],
            "countries": ", ".join(jc.all_countries) or "unknown"}  # fmt: skip
    write_report(ctx.run_dir, index, host, a, results, meta)
    print()
    print(f"[{index}] job {job['linkedin_job_id']}")
    print(render_results(host, a, results, meta) if results else render_coverage(host, a))
    if not execute:
        why = "plan only" if args.plan_only else f"no verified adapter for {host} (use --any-host)"
        print(f"\n  (not filled: {why})")
    return Prepared(adapter, work, a, results, jc, execute)


def _record_form(ctx: RunContext, job: dict[str, Any], host: str, p: Prepared) -> int:
    """Save the field log and queue the questions only you can answer; returns open questions."""
    if job["id"] is None or ctx.conn is None:
        return 0
    if p.results:
        repo.save_form_fields(ctx.conn, job["id"], ctx.run_id, host, p.results)
    new, keys = _queue(ctx.conn, job["id"], host, p.a, p.results)
    closed = repo.reconcile_questions(ctx.conn, job["id"], keys)
    if new or closed or keys:
        print(f"  questions for you: {len(keys)} open ({new} new, {closed} now resolved)")
    return len(keys)


def _one_form(
    ctx: RunContext, page: Any, job: dict[str, Any], url: str, host: str, profile: Profile,
    bank: AnswerBank, args: argparse.Namespace, country_arg: str | None, pacer: Any, index: int,
) -> dict[str, int] | None:  # fmt: skip
    p = _prepare_form(ctx, page, job, url, host, profile, bank, args, country_arg, pacer, index)
    a, results = p.a, p.results
    interactive = bool(args.ask or args.learn or getattr(args, "ai", False))
    if sys.stdin.isatty() and (args.pause or (interactive and not args.no_hold)):
        print("\n  Chrome stays open. Review the form; to apply, submit it yourself in Chrome")
        print("  (the agent never clicks Submit). Nothing is marked as applied by the agent.")
        print("  To track the application and verify the submission, use: agent apply")
        input("  >> Press Enter here when you are done: Chrome will close... ")
    if a.kind != "application_form":
        print(f"  page is '{a.kind}', not an application form: nothing filled")
        log_event(log, "form_not_a_form", host=host, kind=a.kind)
        return None
    _record_form(ctx, job, host, p)
    return result_counts(results) if results else {
        "filled": 0, "check": 0, "failed": 0, "need": 0, "blank": 0}  # fmt: skip


def add_parsers(sub: Any) -> None:
    fm = sub.add_parser("form", help="application-form engine: coverage (offline), fill (dry run)")
    fsub = fm.add_subparsers(dest="form_cmd", required=True)
    cv = fsub.add_parser("coverage", help="offline: how well the rules understand saved forms")
    cv.add_argument("paths", nargs="*", help="snapshot .json files (default: all saved forms)")
    cv.add_argument("--country", help="job country to answer for (default: where you live)")
    cv.set_defaults(fn=cmd_form_coverage)

    fl = fsub.add_parser("fill", help="open a real form and fill it (dry run: never submits)")
    fl.add_argument("--job-id", nargs="+", metavar="ID", help="LinkedIn job ids")
    fl.add_argument("--url", help="one employer form URL")
    fl.add_argument("--ats", choices=["greenhouse"], help="pick saved jobs on this ATS")
    fl.add_argument("--limit", type=int, default=3)
    fl.add_argument("--country", help="override the job country used for per-country answers")
    fl.add_argument("--plan-only", action="store_true", help="analyze but do not type anything")
    fl.add_argument(
        "--any-host", action="store_true", help="fill on a site without a verified adapter"
    )
    fl.add_argument("--pause", action="store_true", help="wait for Enter so you can look")
    fl.add_argument(
        "--ask", action="store_true", help="ask empty/unknown fields here and type your answers in"
    )
    fl.add_argument(
        "--ai",
        action="store_true",
        help="draft answers with your LLM; you approve each (implies --ask)",
    )
    fl.add_argument("--no-resume", action="store_true", help="--ai: do not send the resume text")
    fl.add_argument("--show-prompt", action="store_true", help="--ai: print what is sent")
    fl.add_argument(
        "--learn", action="store_true", help="after you fill fields in Chrome, offer to save them"
    )
    fl.add_argument(
        "--no-hold", action="store_true", help="with --ask/--learn/--ai: close Chrome right away"
    )
    fl.add_argument("--slow", action="store_true")
    fl.set_defaults(fn=cmd_form_fill)
