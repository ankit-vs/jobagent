"""LinkedIn commands: saved-jobs, jobs, sites, resolve-apply, snapshot."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, cast

from . import db, repo
from .browser import apply_nav
from .browser.budget import BudgetExceeded
from .browser.common import BlockedError
from .browser.form_snapshot import capture_form, employer_host_ok
from .browser.pacing import Pacer
from .browser.saved_jobs import scan_saved_jobs
from .browser.session import NavigationError, launch_agent_chrome
from .browser.snapshot import snapshot_job, snapshot_saved
from .cli_common import connect_ready
from .cli_runtime import (
    EXIT_ERROR,
    EXIT_OK,
    config_for,
    first_page,
    guarded,
    limits,
    short,
)
from .config import (
    Config,
)
from .engine.render import banner, rule, section, table
from .paths import get_paths
from .runctx import RunContext


def cmd_saved_jobs(args: argparse.Namespace) -> int:
    """Read the Saved tab of the Jobs tracker into the database (idempotent)."""
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        cfg = config_for(paths)
        budget, pacer = limits(cfg, ctx, args.slow)
        print(
            banner(
                "SAVED JOBS",
                "reading your LinkedIn Saved tab" + ("  ·  dry run" if args.dry_run else ""),
            )
        )
        with launch_agent_chrome(cfg, paths) as context:
            result = scan_saved_jobs(
                first_page(context),
                budget,
                ctx,
                limit=args.limit,
                trust_saved_tab=args.trust_saved_tab,
                pacer=pacer,
            )
        found, expected = len(result.jobs), result.expected
        strict_ok = expected is not None and found == expected
        if args.trust_saved_tab and not strict_ok and not args.dry_run:
            ctx.set_result("failed", "count mismatch with --trust-saved-tab; nothing written")
            print(
                f"ERROR: found {found} but the Saved tab says {expected}. With "
                "--trust-saved-tab the counts must match exactly; nothing was written.",
                file=sys.stderr,
            )
            return EXIT_ERROR

        new = upd = 0
        if not args.dry_run:
            assert ctx.conn is not None
            for job in result.jobs:
                outcome = repo.upsert_saved_job(ctx.conn, job, ctx.run_id, cfg.skip_easy_apply)
                new += outcome == "inserted"
                upd += outcome == "updated"
        gone = 0
        if not args.dry_run and result.complete and expected is not None and args.limit is None:
            assert ctx.conn is not None
            gone = repo.mark_unseen_not_in_saved(ctx.conn, {j.linkedin_job_id for j in result.jobs})
        easy = sum(j.easy_apply for j in result.jobs)

        match = (
            "COUNT MATCH"
            if strict_ok or (expected is not None and found >= expected)
            else ("COUNT UNKNOWN" if expected is None else "COUNT MISMATCH")
        )
        shown = f"{expected}" if expected is not None else "?"
        print()
        print(section("RESULT"))
        print(f"SAVED JOBS: found {found} of {shown} shown on LinkedIn  [{match}]")
        verb = "would add" if args.dry_run else "new"
        print(
            f"  {verb}: {new if not args.dry_run else found}   updated: {upd}   "
            f"easy_apply flagged: {easy}   no longer in Saved: {gone}"
        )
        print(
            f"  page loads used: {budget.used}/{budget.limit} (today {budget.daily_used}/"
            f"{budget.daily_limit})   waited ~{int(pacer.waited_seconds)}s   "
            f"stopped because: {result.reason}"
        )
        print()
        print(section("FIRST JOBS READ", min(5, len(result.jobs))))
        for j in result.jobs[:5]:
            print(
                f"   - {short(j.title, 48)} | {short(j.company, 28)} | {short(j.location, 24)}"
                f"{' | EASY APPLY' if j.easy_apply else ''}"
            )
        if args.dry_run:
            print("  DRY RUN: nothing was written to the database")
        print(rule())
        print(f"  run: {ctx.run_id}")
        complete_enough = result.complete or args.limit is not None
        if not complete_enough:
            ctx.set_result("partial", result.reason)
            print(
                "PARTIAL: could not load every job. Re-run, or send the output of "
                "'agent snapshot saved'.",
                file=sys.stderr,
            )
            return EXIT_ERROR
        return EXIT_OK

    return guarded(paths, "saved-jobs", body)


def cmd_jobs(args: argparse.Namespace) -> int:
    paths = get_paths()
    conn = connect_ready(paths, 2)
    if conn is None:
        return EXIT_ERROR
    try:
        if args.stats:
            if db.schema_version(conn) >= 4:
                repo.refresh_sites_from_jobs(
                    conn
                )  # re-detect ATS for jobs still 'unknown' (no browser)
            c = repo.counts(conn)
            states = {
                r["state"]: r["n"]
                for r in conn.execute(
                    "SELECT state, COUNT(*) AS n FROM jobs GROUP BY state ORDER BY n DESC"
                )
            }
            out: dict[str, Any] = {**c, "states": states, "ats": repo.ats_histogram(conn)}
            if args.json:
                print(json.dumps(out, indent=2))
                return EXIT_OK
            print(banner("JOBS", "totals, states and application systems"))
            print(section("TOTALS"))
            for k, v in c.items():
                print(f"  {k}: {v}")
            print()
            print(section("BY STATE", len(states)))
            print(table(["state", "jobs"], [[k, str(v)] for k, v in states.items()]))
            print()
            print(section("BY APPLICATION SYSTEM (ATS)", len(out["ats"])))
            print(table(["ats", "jobs"], [[k, str(v)] for k, v in dict(out["ats"]).items()]))
            print(rule())
            return EXIT_OK
        rows = repo.list_jobs(conn, args.state, args.limit, args.saved_only)
        if args.json:
            print(json.dumps([dict(r) for r in rows], indent=2, default=str))
            return EXIT_OK
        print(
            banner(
                "JOBS", f"{len(rows)} job(s)" + (f"  ·  state {args.state}" if args.state else "")
            )
        )
        print(
            f"{'id':>4} {'linkedin id':<12} {'state':<20} {'apply':<10} {'ats':<15} title | company"
        )
        print(rule())
        for r in rows:
            print(
                f"{r['id']:>4} {r['linkedin_job_id']:<12} {r['state']:<20} "
                f"{(r['apply_type'] or '-'):<10} {(r['ats'] or '-'):<15} "
                f"{short(r['title'] or '', 40)} | {short(r['company'] or '', 24)}"
            )
        print(rule())
        print(f"({len(rows)} shown)")
        return EXIT_OK
    finally:
        conn.close()


def cmd_sites(args: argparse.Namespace) -> int:
    """List the employer/careers hosts seen so far: their ATS and what the pages looked like."""
    paths = get_paths()
    conn = connect_ready(paths, 4)
    if conn is None:
        return EXIT_ERROR
    try:
        changed = repo.refresh_sites_from_jobs(conn)
        sites = repo.list_sites(conn)
        if args.json:
            print(json.dumps(sites, indent=2, default=str))
            return EXIT_OK
        if changed:
            print(f"(re-detected the ATS of {changed} job(s) from their stored URLs)")
        print(banner("EMPLOYER SITES", f"{len(sites)} host(s) seen so far"))
        print(
            f"{'jobs':>3}       {'host':<38} {'ats':<24} {'fill':<14} {'page shapes':<22} signals"
        )
        print(rule())
        for s in sites:
            sig: dict[str, Any] = cast("dict[str, Any]", s["signals"] or {})
            hints = [
                name
                for name, on in (
                    ("form", sig.get("forms")),
                    ("file-upload", sig.get("file_inputs")),
                    ("login-hint", sig.get("login_hint")),
                    ("captcha", sig.get("captcha")),
                    (f"embeds {sig.get('embedded_ats')}", sig.get("embedded_ats")),
                )
                if on
            ]
            src = "" if s["ats_source"] in ("host", "unknown") else f" ({s['ats_source']})"
            print(
                f"{s['jobs']:>3} jobs  {s['host']:<38} {str(s['ats']) + src:<24} "
                f"{'supported' if s['supported'] else 'not supported':<14} "
                f"{', '.join(cast('list[str]', s['path_shapes'])[:2]):<22} {' '.join(hints)}"
            )
        print(rule())
        print(f"({len(sites)} hosts)")
        return EXIT_OK
    finally:
        conn.close()


def cmd_resolve_apply(args: argparse.Namespace) -> int:
    """Open saved jobs and learn each employer apply URL + ATS. Dry run unless --click."""
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        cfg = config_for(paths)
        assert ctx.conn is not None
        rows = repo.select_resolvable(ctx.conn, args.limit, args.job_id, args.force)
        if not rows:
            print(
                "RESOLVE: nothing to do (no DISCOVERED jobs without an employer URL). "
                "Run 'agent saved-jobs' first."
            )
            return EXIT_OK
        mode = "LIVE (clicking Apply)" if args.click else "DRY RUN (not clicking Apply)"
        print(banner("RESOLVE APPLY", f"{len(rows)} job(s)  ·  {mode}"))
        print(f"RESOLVE: {len(rows)} job(s), {mode}")
        budget, pacer = limits(cfg, ctx, args.slow)
        results: list[tuple[Any, apply_nav.Resolution]] = []
        with launch_agent_chrome(cfg, paths) as context:
            page = first_page(context)
            for i, row in enumerate(rows):
                ctx.check_stop()
                if i:  # no wait before the first job
                    pacer.between_jobs(page, i, len(rows))
                try:
                    res = apply_nav.resolve_apply(
                        context,
                        page,
                        row["linkedin_job_id"],
                        budget,
                        ctx,
                        click=args.click,
                        pacer=pacer,
                    )
                except (BlockedError, BudgetExceeded):
                    raise
                except NavigationError as e:
                    res = apply_nav.Resolution(apply_nav.NO_NAVIGATION, detail=str(e))
                repo.save_resolution(
                    ctx.conn,
                    row["id"],
                    status=res.status,
                    apply_type=res.apply_type,
                    employer_url=res.employer_url,
                    ats=res.ats,
                    error=res.detail if res.status in apply_nav.FAILURE_STATUSES else None,
                    run_id=ctx.run_id,
                    skip_easy_apply=cfg.skip_easy_apply,
                )
                if res.employer_url:
                    from .engine.detect import host_of, path_shape

                    repo.record_site(
                        ctx.conn,
                        host=host_of(res.employer_url),
                        ats=res.ats or "unknown",
                        ats_source=res.ats_source,
                        shape=path_shape(res.employer_url),
                        signals=res.site,
                    )
                if res.facts is not None and res.facts.description:
                    repo.save_description(
                        ctx.conn, row["id"], res.facts.description, res.facts.jd_status, ctx.run_id
                    )
                results.append((row, res))
                src = f", {res.ats_source}" if res.ats_source not in ("host", "unknown") else ""
                where = (
                    f" -> {_host_of(res.employer_url)} [{res.ats}{src}]" if res.employer_url else ""
                )
                print(
                    f"  {row['linkedin_job_id']} {short(row['title'] or '', 36)}: "
                    f"{res.status}{where}  {short(res.detail, 60)}"
                )
        bad = [r for r in results if r[1].status in apply_nav.FAILURE_STATUSES]
        print(rule())
        print(
            f"RESOLVE DONE: {len(results) - len(bad)} ok, {len(bad)} failed   "
            f"page loads: {budget.used}/{budget.limit} (today {budget.daily_used}/"
            f"{budget.daily_limit})   waited ~{int(pacer.waited_seconds)}s   run: {ctx.run_id}"
        )
        if args.click:
            print(
                "NOTE: LinkedIn may now show 'Did you apply?' for these jobs. The agent never "
                "answers it in M1; answer it yourself honestly."
            )
        return EXIT_ERROR if bad else EXIT_OK

    return guarded(paths, "resolve-apply", body)


def _host_of(url: str | None) -> str:
    from urllib.parse import urlparse

    return urlparse(url or "").hostname or ""


def _snapshot_forms(
    args: argparse.Namespace, ctx: RunContext, cfg: Config, paths: Any, pacer: Pacer
) -> int:
    """Read-only: open stored employer URLs and write each page's form STRUCTURE (no values)."""
    assert ctx.conn is not None
    rows = ctx.conn.execute(
        "SELECT linkedin_job_id, employer_url FROM jobs WHERE employer_url IS NOT NULL ORDER BY id"
    ).fetchall()
    chosen: list[str] = []
    seen_hosts: set[str] = set()
    for r in rows:
        url = r["employer_url"]
        host = repo_host(url)
        if not employer_host_ok(url):
            continue
        if args.job_id and r["linkedin_job_id"] not in args.job_id:
            continue
        if args.host and host != args.host.lower():
            continue
        if not args.job_id and host in seen_hosts:  # default: one page per host for variety
            continue
        seen_hosts.add(host)
        chosen.append(url)
        if len(chosen) >= args.limit:
            break
    if not chosen:
        print(
            "SNAPSHOT form: no matching resolved jobs. Run 'agent resolve-apply --click' first, "
            "or check --job-id / --host (see 'agent sites').",
            file=sys.stderr,
        )
        return EXIT_ERROR
    print(
        f"FORM SNAPSHOT: {len(chosen)} page(s); read-only (nothing is typed, clicked or submitted)"
    )
    written: list[Any] = []
    failed = 0
    with launch_agent_chrome(cfg, paths) as context:
        page = first_page(context)
        for i, url in enumerate(chosen, 1):
            ctx.check_stop()
            if i > 1:
                pacer.between_jobs(page, i - 1, len(chosen))
            try:
                files = capture_form(page, url, ctx, pacer, i)
            except NavigationError as e:
                failed += 1
                print(f"  {i}. {repo_host(url)}: FAILED {short(str(e), 80)}")
                continue
            written += files
            print(f"  {i}. {repo_host(url)}: {files[0].name} ({files[0].parent})")
    print("SNAPSHOT SAVED:")
    for f in written:
        print(f"  {f}")
    print(
        "Send me the .txt files (and the .json if you like). They hold question labels, control "
        "types and option texts only: no field values, no HTML, no query strings."
    )
    return EXIT_ERROR if failed and not written else EXIT_OK


def repo_host(url: str) -> str:
    from .engine.detect import host_of

    return host_of(url)


def cmd_snapshot(args: argparse.Namespace) -> int:
    """Save a structure dump + screenshot of a real LinkedIn page (for selector tuning)."""
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        cfg = config_for(paths)
        budget, pacer = limits(cfg, ctx, args.slow)
        if args.which == "form":
            return _snapshot_forms(args, ctx, cfg, paths, pacer)
        with launch_agent_chrome(cfg, paths) as context:
            page = first_page(context)
            if args.which == "saved":
                files = snapshot_saved(page, budget, ctx, pacer)
            else:
                if not args.job_id:
                    print("ERROR: 'snapshot job' needs --job-id", file=sys.stderr)
                    return EXIT_ERROR
                files = snapshot_job(page, budget, ctx, args.job_id[0], pacer)
        print("SNAPSHOT SAVED:")
        for f in files:
            print(f"  {f}")
        print(
            "Send me the .txt file and the screenshot. Do NOT share the .html (it may contain "
            "your name or other personal data)."
        )
        return EXIT_OK

    return guarded(paths, "snapshot", body)
