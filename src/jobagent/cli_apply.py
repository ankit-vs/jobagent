"""`agent apply`, `agent applications`, `agent linkedin-confirm` (v0.9.0, D-43).

`agent apply` is the tracked `form fill`: it fills the form like before, then leaves Chrome
open and WATCHES the page while you review and press Submit yourself. When the page shows the
confirmation (or you press Enter, or Chrome closes) the outcome is decided from what the page says:

* confirmed by the page              -> SUBMITTED -> VERIFIED, evidence saved,
                                        LinkedIn "Did you apply?" = Yes
  (the form is opened by clicking Apply on the LinkedIn job page, so LinkedIn shows that prompt;
  `--no-linkedin` skips the click and the answer)
* you say it went through (unclear)  -> SUBMITTED_UNVERIFIED (LinkedIn is NOT touched)
* not submitted, questions open      -> PENDING_INFORMATION (which questions)
* not submitted, nothing else        -> stays IN_PROGRESS with the reason (still attempted)
* crash / form would not open        -> FAILED;   login/CAPTCHA/not a form -> BLOCKED

Every try is a row in `attempts` with its reason. Nothing is marked applied without evidence the
page itself showed, or your own explicit "yes". The agent never clicks Submit in this release.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import joblink, repo
from .browser import apply_nav
from .browser.budget import BudgetExceeded
from .browser.common import BlockedError, ensure_logged_in
from .browser.did_you_apply import answer_yes, has_captcha
from .browser.form_snapshot import employer_host_ok
from .browser.session import NavigationError, launch_agent_chrome
from .cli_common import connect_ready
from .cli_form import (
    Prepared,
    _country,
    _load_inputs,
    _prepare_form,
    _record_form,
    adapter_for,
)
from .cli_runtime import EXIT_ERROR, EXIT_OK, config_for, first_page, guarded, limits, short
from .config import Config
from .engine import submission
from .engine.detect import host_of
from .engine.intents import NEVER_AUTO
from .engine.render import banner, clip, rule, section, table
from .engine.ufe import needs_user
from .engine.values import ASK, NEVER
from .logging_setup import log_event
from .paths import get_paths
from .runctx import RunContext, StopRequested
from .state_machine import InvalidTransition, JobState, transition_job

log = logging.getLogger("jobagent.apply")
PRESS = submission.enter_pressed  # indirection so tests can stand in for the user

APPLY_STATES = ("READY", "IN_PROGRESS", "PENDING_INFORMATION", "BLOCKED", "FAILED")
LINKEDIN_JOB_URL = "https://www.linkedin.com/jobs/view/{job_id}/"


# -- outcome (pure: easy to test) ---------------------------------------------------------------


@dataclass
class Outcome:
    outcome: str  # verified | submitted_unverified | not_submitted | pending_information |
    #               blocked | failed | stopped
    target: JobState | None  # None = the job stays IN_PROGRESS
    reason: str


def decide_outcome(
    ended: str,
    verdict: submission.Verdict | None,
    unanswered: list[str],
    attested: str | None,
    blocked: str = "",
) -> Outcome:
    """What happened to this try, from the watch result, the open questions and your answer."""
    if blocked:
        return Outcome("blocked", JobState.BLOCKED, blocked)
    if verdict is not None and verdict.status == "confirmed":
        return Outcome("verified", JobState.VERIFIED, verdict.reason)
    if attested == "yes":
        why = verdict.reason if verdict else "the page could not be read"
        return Outcome(
            "submitted_unverified", JobState.SUBMITTED_UNVERIFIED,
            f"you said it was submitted, but the page did not confirm it ({why})",
        )  # fmt: skip
    ended_text = {
        "user_done": "you pressed Enter without a confirmation on the page",
        "closed": "Chrome was closed without a confirmation page",
        "timeout": "no confirmation appeared before the time limit",
    }.get(ended, "no confirmation was seen")
    if attested == "no":
        ended_text = "you said the application was not submitted"
    elif attested == "unsure":
        ended_text = "you were not sure it was submitted"
    extra = f"; {verdict.reason}" if verdict and verdict.status in ("failed", "pending") else ""
    if unanswered:
        names = "; ".join(clip(u, 40) for u in unanswered[:5])
        more = f" (+{len(unanswered) - 5} more)" if len(unanswered) > 5 else ""
        return Outcome(
            "pending_information", JobState.PENDING_INFORMATION,
            f"not submitted: {len(unanswered)} required question(s) had no answer: {names}{more}"
            f"; {ended_text}",
        )  # fmt: skip
    return Outcome("not_submitted", None, f"not submitted: {ended_text}{extra}")


def required_gaps(p: Prepared) -> tuple[list[str], list[str]]:
    """(required fields still without an answer, the subset that are consent/legal boxes)."""
    done = {r.fid for r in p.results if r.status in ("verified", "unverified", "mismatch")}
    open_: dict[str, str] = {}
    consent: list[str] = []
    for f in p.a.fields:
        r = p.a.resolutions[f.fid]
        if f.required and r.status in (ASK, NEVER) and f.fid not in done:
            open_[f.fid] = f.label
            if r.status == NEVER or (r.intent and r.intent in NEVER_AUTO):
                consent.append(f.label)
    for f, _why in needs_user(p.results, p.a):
        open_.setdefault(f.fid, f.label)
    return list(open_.values()), consent


# -- state handling -----------------------------------------------------------------------------


def enter_attempt(conn: Any, job: dict[str, Any], run_id: str, explicit: bool) -> str | None:
    """Move the job to IN_PROGRESS. Returns an error message if that is not allowed."""
    jid, state = job["id"], job["state"]
    try:
        if state == "IN_PROGRESS":
            return None
        if state == "FAILED":
            transition_job(conn, jid, JobState.READY, "retry requested: agent apply", run_id)
            state = "READY"
        if explicit and state == "DISCOVERED":
            transition_job(conn, jid, JobState.ANALYZED, "you chose this job explicitly", run_id)
            state = "ANALYZED"
        if explicit and state in ("ANALYZED", "SKIPPED_LOW_SCORE"):
            transition_job(conn, jid, JobState.READY, "you chose this job explicitly", run_id)
            state = "READY"
        if state not in ("READY", "PENDING_INFORMATION", "BLOCKED"):
            return f"state is {state}: not ready to apply (run 'agent analyze' first?)"
        transition_job(conn, jid, JobState.IN_PROGRESS, "agent apply started", run_id)
    except InvalidTransition as e:
        return str(e)
    return None


def finish_job(
    conn: Any, job: dict[str, Any], run_id: str, attempt_id: int, oc: Outcome,
    detail: dict[str, Any], evidence: str | None,
) -> str:  # fmt: skip
    """Write the outcome: job state (+ event), attempt row. Returns the job's new state."""
    jid = job["id"]
    if oc.outcome in ("verified", "submitted_unverified"):
        transition_job(conn, jid, JobState.SUBMITTED,
                       "submission seen" if oc.outcome == "verified" else "you said it was sent",
                       run_id)  # fmt: skip
        transition_job(conn, jid, oc.target or JobState.SUBMITTED_UNVERIFIED, oc.reason, run_id)
    elif oc.target is not None:
        transition_job(conn, jid, oc.target, oc.reason, run_id)
    else:
        repo.note_job(conn, jid, oc.reason, run_id)
    repo.finish_attempt(conn, attempt_id, oc.outcome, oc.reason, detail, evidence)
    row = conn.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()
    return str(row["state"])


def _pick_apply_jobs(conn: Any, args: argparse.Namespace) -> list[dict[str, Any]]:
    marks = ",".join("?" * len(APPLY_STATES))
    rows = conn.execute(
        f"SELECT * FROM jobs WHERE employer_url IS NOT NULL AND "
        f"(state IN ({marks}) OR (? AND state IN "
        "('SKIPPED_LOW_SCORE','DISCOVERED','ANALYZED'))) "
        "ORDER BY COALESCE(score,0) DESC, id",
        (*APPLY_STATES, 1 if args.job_id else 0),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        if args.job_id and d["linkedin_job_id"] not in args.job_id:
            continue
        if not args.job_id and args.ats and (d.get("ats") or "") != args.ats \
                and adapter_for(d["employer_url"]).name != args.ats:  # fmt: skip
            continue
        if not employer_host_ok(d["employer_url"]):
            continue
        out.append(d)
        if len(out) >= args.limit and not args.job_id:
            break
    return out


# -- LinkedIn "Did you apply?" ------------------------------------------------------------------


def confirm_on_linkedin(
    ctx: RunContext, context: Any, conn: Any, job: dict[str, Any], budget: Any, pacer: Any,
    li_page: Any = None,
) -> tuple[str, str]:  # fmt: skip
    """After VERIFIED: answer LinkedIn's "Did you apply?" with Yes. Fail-safe.

    `li_page` is the LinkedIn tab whose Apply button `agent apply` clicked (LinkedIn then shows
    the prompt when you come back to it); without it a fresh page of the job is opened.
    Returns (status, detail); 'answered' moves the job to LINKEDIN_UPDATED, anything else leaves
    it VERIFIED. A page reload costs one LinkedIn page load (daily budget)."""
    own = li_page is None or li_page.is_closed()
    page = context.new_page() if own else li_page
    url = job.get("linkedin_url") or LINKEDIN_JOB_URL.format(job_id=job["linkedin_job_id"])
    try:
        if not own:
            page.bring_to_front()
            page.wait_for_timeout(2500)
            res = answer_yes(page)
        else:
            res = None
        if res is None or res.status == "no_prompt":
            budget.spend("did-you-apply")
            if own:
                pacer.goto(page, url)
            else:
                page.reload(wait_until="domcontentloaded")
            ensure_logged_in(page)
            pacer.settle(page)
            res = answer_yes(page)
        ctx.screenshot(page, f"linkedin-{job['linkedin_job_id']}-{res.status}")
        if res.status == "answered":
            transition_job(conn, job["id"], JobState.LINKEDIN_UPDATED, res.detail, ctx.run_id)
        return res.status, res.detail
    except BlockedError as e:
        return "failed", f"LinkedIn needs you: {e.result.reason}"
    except BudgetExceeded as e:
        return "failed", f"skipped, page-load budget: {e}"
    except StopRequested:
        raise
    except Exception as e:  # noqa: BLE001 - LinkedIn trouble must never undo a verified submission
        return "failed", f"{type(e).__name__}: {short(str(e), 100)}"
    finally:
        if own:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass


# -- the watch ----------------------------------------------------------------------------------


def _ask_attest(verdict: submission.Verdict | None, ended: str) -> str | None:
    """The page was not clear: ask. Returns yes | no | unsure | None (no terminal)."""
    if not sys.stdin.isatty():
        return None
    why = verdict.reason if verdict else "the page could not be read"
    print(f"\n  I could not confirm the submission from the page ({why}).")
    from . import prompts

    raw = prompts.read_single_line(
        "  Did the application go through?  [y] yes   [n] no   [u] not sure: "
    ).lower()
    if raw.startswith("y"):
        return "yes"
    if raw.startswith("n"):
        return "no"
    return "unsure"


def _save_evidence(
    ctx: RunContext, job: dict[str, Any], attempt_id: int, verdict: submission.Verdict | None,
    snap: submission.PageSnap | None, page: Any,
) -> str | None:  # fmt: skip
    if verdict is None or snap is None:
        return None
    ev_dir = ctx.run_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    data = verdict.evidence(snap)
    data.update({"job": job["linkedin_job_id"], "attempt": attempt_id,
                 "at": datetime.now().astimezone().isoformat(timespec="seconds")})  # fmt: skip
    path = ev_dir / f"job-{job['linkedin_job_id']}-attempt-{attempt_id}.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if page is not None:
        ctx.screenshot(page, f"evidence-{job['linkedin_job_id']}", full_page=True)
    return str(path)


def _employer_pages(context: Any) -> list[Any]:
    """Open tabs that are not LinkedIn (a LinkedIn tab may say 'applied' for other reasons)."""
    out = []
    for pg in context.pages:
        try:
            if not pg.is_closed() and "linkedin.com" not in pg.url:
                out.append(pg)
        except Exception:  # noqa: BLE001
            continue
    return out


def _click_through(
    ctx: RunContext, context: Any, page: Any, job: dict[str, Any], budget: Any, pacer: Any
) -> Outcome | None:  # fmt: skip
    """Click Apply on the LinkedIn job page (so LinkedIn will later show "Did you apply?").

    Same code as `resolve-apply --click`. Returns an Outcome if the job cannot go on (closed,
    already applied, Easy Apply, no button); None to carry on with the form in a new tab."""
    res = apply_nav.resolve_apply(
        context, page, job["linkedin_job_id"], budget, ctx, click=True, pacer=pacer
    )
    if res.status == apply_nav.ALREADY_APPLIED:
        return Outcome("already_applied", JobState.ALREADY_APPLIED, res.detail)
    if res.status == apply_nav.CLOSED:
        return Outcome("closed", JobState.SKIPPED_FILTER, f"job closed on LinkedIn: {res.detail}")
    if res.status in (apply_nav.EASY_APPLY, apply_nav.NO_APPLY_BUTTON):
        return Outcome("blocked", JobState.BLOCKED, f"LinkedIn: {res.status}: {res.detail}")
    if res.status != apply_nav.RESOLVED:
        print(f"  note: Apply click did not reach the employer ({res.detail}); opening the form "
              "directly: LinkedIn will not show 'Did you apply?'")  # fmt: skip
    return None


def _watch_and_decide(
    ctx: RunContext, context: Any, p: Prepared, job: dict[str, Any], attempt_id: int,
    unanswered: list[str], timeout_min: float,
) -> tuple[Outcome, dict[str, Any], str | None]:  # fmt: skip
    print("\n  Chrome stays open. Review the form and press Submit yourself in Chrome.")
    print("  I am watching the page for the confirmation. Press Enter here when you are done")
    print("  (or if I miss it). The agent never clicks Submit.")
    seen: list[str] = []

    def tick(v: submission.Verdict | None) -> None:
        if v is not None and (not seen or seen[-1] != v.status):
            seen.append(v.status)
            print(f"  ... {v.status}: {v.reason}")

    res = submission.watch(
        lambda: _employer_pages(context), pressed=lambda secs: PRESS(secs), interval=2.0,
        max_seconds=timeout_min * 60, check_stop=ctx.check_stop, on_tick=tick,
    )  # fmt: skip
    verdict = res.verdict
    attested: str | None = None
    if verdict is None or verdict.status != "confirmed":
        attested = _ask_attest(verdict, res.ended)
    page = next(iter(_employer_pages(context)), None)
    detail: dict[str, Any] = {"ended": res.ended, "attested": attested, "unanswered": unanswered}
    if verdict is not None and res.snap is not None:
        detail["page"] = verdict.evidence(res.snap)
    oc = decide_outcome(res.ended, verdict, unanswered, attested)
    evidence = None
    if oc.outcome in ("verified", "submitted_unverified"):
        evidence = _save_evidence(ctx, job, attempt_id, verdict, res.snap, page)
    return oc, detail, evidence


# -- the command --------------------------------------------------------------------------------


def _blocked_reason(cfg: Config, p: Prepared, consent: list[str], captcha: bool) -> str:
    """Automatic mode stops at consent/legal boxes and CAPTCHA (D-43); manual leaves them to you."""
    if cfg.mode != "automatic":
        return ""
    if captcha:
        return "a CAPTCHA is on the form and automatic mode never handles it (solve it by hand)"
    if consent:
        return (f"{len(consent)} consent/legal box(es) need you: " + "; ".join(consent[:3])
                + " (automatic mode never ticks them)")  # fmt: skip
    return ""


def _fill_and_watch(
    ctx: RunContext, context: Any, tab: Any, job: dict[str, Any], aid: int, url: str, host: str,
    profile: Any, bank: Any, args: argparse.Namespace, country_arg: str | None, cfg: Config,
    pacer: Any, i: int, detail: dict[str, Any],
) -> Outcome:  # fmt: skip
    """Open the form in `tab`, fill it, then watch for your submit. Fills `detail`."""
    p = _prepare_form(ctx, tab, job, url, host, profile, bank, args, country_arg, pacer, i)
    if p.a.kind != "application_form":
        return Outcome("blocked", JobState.BLOCKED,
                       f"the page is '{p.a.kind}', not an application form")  # fmt: skip
    _record_form(ctx, job, host, p)
    unanswered, consent = required_gaps(p)
    captcha = has_captcha(p.work)
    if captcha and cfg.mode != "automatic":
        print("\n  A CAPTCHA is on this form: solve it yourself (never bypassed).")
    if consent and cfg.mode != "automatic":
        print(f"\n  {len(consent)} consent/legal box(es) are left for you to tick: "
              + "; ".join(clip(c, 50) for c in consent[:4]))  # fmt: skip
    blocked = _blocked_reason(cfg, p, consent, captcha)
    if blocked:
        return Outcome("blocked", JobState.BLOCKED, blocked)
    oc, d, evidence = _watch_and_decide(ctx, context, p, job, aid, unanswered, args.timeout)
    detail.update(d)
    detail["_evidence"] = evidence
    return oc


def _attempt_one(
    ctx: RunContext, context: Any, page: Any, job: dict[str, Any], i: int, total: int,
    profile: Any, bank: Any, args: argparse.Namespace, country_arg: str | None, cfg: Config,
    pacer: Any, budget: Any,
) -> list[str]:  # fmt: skip
    """One job, start to finish. Returns a summary row. Never leaves an attempt open."""
    conn = ctx.conn
    assert conn is not None
    url = job["employer_url"]
    host = host_of(url)
    err = enter_attempt(conn, job, ctx.run_id, bool(args.job_id))
    if err:
        print(f"\n  [{i}/{total}] {job['linkedin_job_id']} {host}: SKIPPED {err}")
        return [str(i), job["linkedin_job_id"], host[:30], "skipped", job["state"], clip(err, 40)]
    aid = repo.start_attempt(conn, job["id"], ctx.run_id, host, url)
    oc: Outcome
    detail: dict[str, Any] = {}
    evidence: str | None = None
    li_tab = None
    work_tab = page
    use_li = not args.no_linkedin and not job["linkedin_job_id"].startswith(joblink.EXT_PREFIX)
    try:
        pre: Outcome | None = None
        if use_li:
            pre = _click_through(ctx, context, page, job, budget, pacer)
            li_tab, work_tab = page, context.new_page()
        if pre is not None:
            oc = pre
            detail["linkedin_click"] = pre.reason
        else:
            oc = _fill_and_watch(
                ctx,
                context,
                work_tab,
                job,
                aid,
                url,
                host,
                profile,
                bank,
                args,
                country_arg,
                cfg,
                pacer,
                i,
                detail,
            )
            evidence = detail.pop("_evidence", None)
        detail.setdefault("host", host)
    except StopRequested:
        stop = Outcome("stopped", None, "stopped: STOP file present")
        finish_job(conn, job, ctx.run_id, aid, stop, detail, None)
        raise
    except KeyboardInterrupt:
        stop = Outcome("stopped", None, "stopped: you pressed Ctrl-C")
        finish_job(conn, job, ctx.run_id, aid, stop, detail, None)
        raise
    except BlockedError:
        finish_job(conn, job, ctx.run_id, aid,
                   Outcome("blocked", JobState.BLOCKED, "blocked by a login/challenge page"),
                   detail, None)  # fmt: skip
        raise
    except Exception as e:  # noqa: BLE001 - a crash is recorded, never lost
        why = f"{type(e).__name__}: {short(str(e), 160)}"
        kind = "could not open the form" if isinstance(e, NavigationError) else "crashed"
        log_event(log, "apply_crash", logging.ERROR, job=job["linkedin_job_id"], error=why)
        oc = Outcome("failed", JobState.FAILED, f"{kind}: {why}")
    state = finish_job(conn, job, ctx.run_id, aid, oc, detail, evidence)
    print(f"\n  RESULT: {oc.outcome.upper().replace('_', ' ')}  ->  job state {state}")
    print(f"          {oc.reason}")
    if oc.outcome == "verified" and use_li:
        status, why = confirm_on_linkedin(ctx, context, conn, job, budget, pacer, li_tab)
        detail["linkedin"] = {"status": status, "detail": why}
        repo.finish_attempt(conn, aid, oc.outcome, oc.reason, detail, evidence)
        if status == "answered":
            state = "LINKEDIN_UPDATED"
        print(f"  LinkedIn: {why}")
        if status != "answered":
            print("            the job stays VERIFIED; retry later with: agent linkedin-confirm")
    if work_tab is not page:
        try:
            work_tab.close()
        except Exception:  # noqa: BLE001
            pass
    return [str(i), job["linkedin_job_id"], host[:30], oc.outcome, state, clip(oc.reason, 40)]


def _add_links(ctx: RunContext, links: list[str]) -> list[str] | None:
    """Add jobs from links. Returns the ids that can be applied to now (employer links), or None
    if any link is unusable (nothing is added in that case)."""
    assert ctx.conn is not None
    parsed = [(raw, joblink.parse_link(raw)) for raw in links]
    bad = [raw for raw, link in parsed if link is None]
    if bad:
        print("ERROR: not a job link I can use (need a LinkedIn /jobs/view/ID link or an "
              "employer http(s) link): " + "; ".join(clip(b, 70) for b in bad)
              + ". Nothing was added.", file=sys.stderr)  # fmt: skip
        return None
    ready: list[str] = []
    rows: list[list[str]] = []
    for _raw, link in parsed:
        assert link is not None
        _jid, created = joblink.add_link(ctx.conn, link, ctx.run_id)
        state = ctx.conn.execute("SELECT state FROM jobs WHERE linkedin_job_id=?",
                                 (link.job_id,)).fetchone()["state"]  # fmt: skip
        rows.append([link.job_id, link.kind, "added" if created else "already known", state,
                     clip(link.url.split("?")[0], 56)])  # fmt: skip
        if link.kind == "employer":
            ready.append(link.job_id)
    print(table(["job", "kind", "result", "state", "link"], rows, left=True))
    if any(r[1] == "linkedin" for r in rows):
        print(
            "  LinkedIn links: find the employer form with `agent resolve-apply --click`, then "
            "`agent apply --job-id ID`."
        )
    return ready


def cmd_add_job(args: argparse.Namespace) -> int:
    """Add jobs from links without applying (no browser)."""
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        return EXIT_OK if _add_links(ctx, args.links) is not None else EXIT_ERROR

    return guarded(paths, "add-job", body)


def cmd_apply(args: argparse.Namespace) -> int:
    paths = get_paths()
    country_arg, ok = _country(args.country)
    if not ok:
        return EXIT_ERROR
    if not (args.job_id or args.ats or args.url):
        print("ERROR: choose what to apply to: --job-id ID [ID...] | --url LINK | --ats greenhouse",
              file=sys.stderr)  # fmt: skip
        return EXIT_ERROR
    loaded = _load_inputs(paths)
    if loaded is None:
        return EXIT_ERROR
    profile, bank = loaded
    args.plan_only = False
    args.pause = False
    args.no_hold = True
    args.learn = bool(getattr(args, "learn", False))
    args.ask = not args.no_ask

    def body(ctx: RunContext) -> int:
        assert ctx.conn is not None
        cfg = config_for(paths)
        stale = repo.close_stale_attempts(ctx.conn)
        if stale:
            print(f"(closed {stale} attempt(s) left open by an earlier run that did not finish)")
        if args.url:
            ids = _add_links(ctx, args.url)
            if ids is None:
                return EXIT_ERROR
            args.job_id = [*(args.job_id or []), *ids]
            if not args.job_id:
                return EXIT_OK  # only LinkedIn links were given: they were added, nothing to open
        jobs = _pick_apply_jobs(ctx.conn, args)
        if args.job_id:
            known = {j["linkedin_job_id"] for j in jobs}
            unknown = [x for x in args.job_id if x not in known]
            if unknown:
                for x in unknown:
                    r = ctx.conn.execute(
                        "SELECT state, employer_url FROM jobs WHERE linkedin_job_id=?", (x,)
                    ).fetchone()
                    if r is None:
                        why = "no such job (see: agent jobs)"
                    elif not r["employer_url"]:
                        why = f"state {r['state']}, no employer link yet (agent resolve-apply)"
                    else:
                        why = f"state {r['state']} cannot be applied to"
                    print(f"ERROR: job {x}: {why}. Nothing was run.", file=sys.stderr)
                return EXIT_ERROR
        if not jobs:
            print("APPLY: no job to apply to (need READY jobs with an employer link; "
                  "see: agent jobs --state READY).", file=sys.stderr)  # fmt: skip
            return EXIT_ERROR
        budget, pacer = limits(cfg, ctx, args.slow)
        print(banner("APPLY  ·  you press Submit, I verify", f"{len(jobs)} job(s)"))
        print(f" mode: {cfg.mode}" + ("  (auto-submit is not available before v0.10.0: you "
              "submit)" if cfg.auto_submit else ""))  # fmt: skip
        rows: list[list[str]] = []
        with launch_agent_chrome(cfg, paths) as context:
            page = first_page(context)
            for i, job in enumerate(jobs, 1):
                ctx.check_stop()
                if i > 1:
                    pacer.between_jobs(page, i - 1, len(jobs))
                rows.append(_attempt_one(ctx, context, page, job, i, len(jobs), profile, bank,
                                         args, country_arg, cfg, pacer, budget))  # fmt: skip
        print()
        print(section("SUMMARY"))
        print(table(["#", "job", "site", "outcome", "job state", "why"], rows, left=True))
        print(rule())
        done = sum(1 for r in rows if r[3] in ("verified", "submitted_unverified"))
        print(f"APPLY DONE: {len(rows)} job(s) tried, {done} submitted")
        print("  history: agent applications")
        return EXIT_OK

    return guarded(paths, "apply", body)


# -- listings -----------------------------------------------------------------------------------


def _local(ts: str | None) -> str:
    if not ts:
        return "-"
    try:
        return datetime.fromisoformat(ts).astimezone().strftime("%m-%d %H:%M")
    except ValueError:
        return ts[:16]


def cmd_applications(args: argparse.Namespace) -> int:
    paths = get_paths()
    conn = connect_ready(paths, 7)
    if conn is None:
        return EXIT_ERROR
    try:
        rows = repo.list_attempts(conn, args.limit, args.job_id)
        if args.json:
            print(json.dumps([dict(r) for r in rows], indent=2, default=str))
            return EXIT_OK
        print(banner("APPLICATIONS", f"{len(rows)} attempt(s), newest first"))
        if not rows:
            print("APPLICATIONS: none yet. Start one with: agent apply --job-id ID")
            return EXIT_OK
        print(table(
            ["attempt", "started", "job", "company", "site", "outcome", "job state", "why"],
            [[str(r["id"]), _local(r["started_at"]), r["linkedin_job_id"],
              clip(r["company"] or "-", 18), clip(r["host"] or "-", 24),
              r["outcome"] or "OPEN", r["job_state"], clip(r["reason"] or "", 60)]
             for r in rows], left=True))  # fmt: skip
        states = conn.execute(
            "SELECT state, COUNT(*) AS n FROM jobs WHERE state IN ('IN_PROGRESS',"
            "'PENDING_INFORMATION','BLOCKED','FAILED','SUBMITTED_UNVERIFIED','VERIFIED',"
            "'LINKEDIN_UPDATED') GROUP BY state ORDER BY n DESC"
        ).fetchall()
        if states:
            print()
            print(section("JOBS BY STATE"))
            print(table(["state", "jobs"], [[r["state"], str(r["n"])] for r in states]))
        print(rule())
        return EXIT_OK
    finally:
        conn.close()


def cmd_linkedin_confirm(args: argparse.Namespace) -> int:
    """Retry the LinkedIn 'Did you apply?' = Yes step for jobs already VERIFIED."""
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        assert ctx.conn is not None
        cfg = config_for(paths)
        rows = [dict(r) for r in ctx.conn.execute(
            "SELECT * FROM jobs WHERE state='VERIFIED' ORDER BY updated_at LIMIT ?",
            (args.limit,))]  # fmt: skip
        if args.job_id:
            rows = [r for r in rows if r["linkedin_job_id"] in args.job_id]
        if not rows:
            print("LINKEDIN-CONFIRM: no VERIFIED job is waiting for the LinkedIn answer.")
            return EXIT_OK
        budget, pacer = limits(cfg, ctx, args.slow)
        out: list[list[str]] = []
        with launch_agent_chrome(cfg, paths) as context:
            first_page(context)
            for i, job in enumerate(rows, 1):
                ctx.check_stop()
                if i > 1:
                    pacer.between_jobs(first_page(context), i - 1, len(rows))
                status, why = confirm_on_linkedin(ctx, context, ctx.conn, job, budget, pacer)
                out.append([job["linkedin_job_id"], status, clip(why, 60)])
        print(table(["job", "result", "detail"], out, left=True))
        return EXIT_OK

    return guarded(paths, "linkedin-confirm", body)


def add_parsers(sub: Any) -> None:
    ap = sub.add_parser(
        "apply", help="fill a form, watch for YOUR submit, verify it and record the outcome"
    )
    ap.add_argument("--job-id", nargs="+", metavar="ID", help="LinkedIn job ids")
    ap.add_argument("--ats", choices=["greenhouse"], help="pick READY jobs on this ATS")
    ap.add_argument(
        "--url",
        nargs="+",
        metavar="LINK",
        help="add a job from a link (employer form, or LinkedIn job) and apply to it; "
        "employer links never touch LinkedIn",
    )
    ap.add_argument("--limit", type=int, default=1)
    ap.add_argument("--country", help="override the job country used for per-country answers")
    ap.add_argument("--any-host", action="store_true", help="fill on a site without an adapter")
    ap.add_argument("--no-ask", action="store_true", help="do not ask unanswered fields here")
    ap.add_argument("--ai", action="store_true", help="draft answers with your LLM; you approve")
    ap.add_argument("--no-resume", action="store_true", help="--ai: do not send the resume text")
    ap.add_argument("--show-prompt", action="store_true", help="--ai: print what is sent")
    ap.add_argument(
        "--learn",
        action="store_true",
        help="before submitting, read every field and offer to save new answers",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        metavar="MIN",
        help="minutes to wait for the submission (default 30)",
    )
    ap.add_argument(
        "--no-linkedin",
        action="store_true",
        help="do not answer LinkedIn's 'Did you apply?' after a verified submit",
    )
    ap.add_argument("--slow", action="store_true")
    ap.set_defaults(fn=cmd_apply)

    aj = sub.add_parser("add-job", help="add jobs from links (LinkedIn job or employer form)")
    aj.add_argument("links", nargs="+", metavar="LINK")
    aj.set_defaults(fn=cmd_add_job)

    ls = sub.add_parser("applications", help="every apply attempt with its outcome and reason")
    ls.add_argument("--job-id", help="only this LinkedIn job id")
    ls.add_argument("--limit", type=int, default=30)
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(fn=cmd_applications)

    lc = sub.add_parser(
        "linkedin-confirm", help="answer LinkedIn's 'Did you apply?' = Yes for VERIFIED jobs"
    )
    lc.add_argument("--job-id", nargs="+", metavar="ID")
    lc.add_argument("--limit", type=int, default=5)
    lc.add_argument("--slow", action="store_true")
    lc.set_defaults(fn=cmd_linkedin_confirm)
