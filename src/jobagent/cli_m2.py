"""M2 commands: analyze, review, rank, llm. (Kept out of cli.py to keep that file readable.)"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from . import db, prompts, repo
from .browser import selectors as sel
from .browser.budget import BudgetExceeded
from .browser.common import dismiss_did_you_apply, ensure_logged_in
from .browser.job_page import read_job_page
from .browser.session import NavigationError, launch_agent_chrome
from .cli_common import connect_ready
from .cli_runtime import EXIT_ERROR, EXIT_OK, config_for, first_page, guarded, limits
from .config import Config, ConfigError, load_config
from .engine.analyzer import Summary, rescore, run_analysis
from .engine.render import banner, rule, section, table
from .engine.skills import load_book
from .llm import keychain
from .llm.client import LLMClient, LLMError
from .paths import get_paths
from .runctx import RunContext


def _cli() -> Any:
    from . import cli  # late import: cli imports this module while building its parser

    return cli


def make_client(cfg: Config, *, min_interval: float | None = None) -> tuple[LLMClient | None, str]:
    """(client, '') or (None, reason). The reason is shown to the user, never the key."""
    prov = cfg.llm.provider
    if prov not in ("gemini", "mistral"):
        return None, f"llm.provider is '{prov}': scoring uses rules only (run: agent llm set)"
    if not cfg.llm.model:
        return None, "llm.model is not set (run: agent llm models, then agent llm set --model NAME)"
    key = keychain.get_key(prov)
    if not key:
        return None, f"no {prov} API key in the Keychain (run: agent llm key set)"
    return (
        LLMClient(
            provider=prov, model=cfg.llm.model, api_key=key, base_url=cfg.llm.base_url,
            min_interval=cfg.llm.min_interval_seconds if min_interval is None else min_interval,
        ),
        "",
    )  # fmt: skip


class _LazyJobFetcher:
    """Opens Chrome only when the first description is needed; one LinkedIn page load per job."""

    def __init__(self, cfg: Config, paths: Any, ctx: RunContext, slow: bool) -> None:
        self.cfg, self.paths, self.ctx = cfg, paths, ctx
        self.budget, self.pacer = limits(cfg, ctx, slow)
        self._cm: Any = None
        self._page: Any = None
        self.n = 0
        self.exhausted = False

    def __call__(self, row: Any) -> tuple[str, str, bool, bool]:
        if self.exhausted:
            return "", "not_fetched", False, False
        if self._page is None:
            self._cm = launch_agent_chrome(self.cfg, self.paths)
            context = self._cm.__enter__()
            self._page = first_page(context)
        self.ctx.check_stop()
        if self.n:
            self.pacer.between_jobs(self._page, self.n, 10_000)
        try:
            self.budget.spend(f"jd-{row['linkedin_job_id']}")
        except BudgetExceeded:
            self.exhausted = True
            return "", "not_fetched", False, False
        self.n += 1
        try:
            self.pacer.goto(self._page, sel.LINKEDIN_JOB_URL.format(job_id=row["linkedin_job_id"]))
            ensure_logged_in(self._page, sel.TRACKER_OK_PATH_PREFIXES)
            dismiss_did_you_apply(self._page)
            facts = read_job_page(self._page)
        except NavigationError:
            return "", "error", False, False
        if facts.jd_status == "empty" and not (facts.closed or facts.applied):
            self.ctx.screenshot(self._page, f"jd-empty-{row['linkedin_job_id']}")
        return facts.description, facts.jd_status, facts.closed, facts.applied

    def close(self) -> None:
        if self._cm is not None:
            self._cm.__exit__(None, None, None)
            self._cm = None


def cmd_analyze(args: argparse.Namespace) -> int:
    """Filter, read descriptions (lazily, paced), score. Writes the database only."""
    paths = get_paths()

    def body(ctx: RunContext) -> int:
        cfg = config_for(paths)
        assert ctx.conn is not None
        book = load_book(paths.root / "skills.yaml")
        client, why = (None, "") if args.no_llm else make_client(cfg)
        if why:
            print(f"NOTE: no LLM assessment this run: {why}")
        if client is None and not args.no_llm and why == "":
            pass
        mode = "all jobs (selection=all)" if cfg.selection == "all" else "filtered"
        print(banner("ANALYZE", "filter, read descriptions, score"))
        print(
            f"ANALYZE: selection={mode}, "
            f"{'DRY RUN, nothing is written' if args.dry_run else 'writing results'}"
        )
        fetcher = None
        use_jd = not args.no_jd
        if use_jd and args.fetch_limit > 0:
            fetcher = _LazyJobFetcher(cfg, paths, ctx, args.slow)
        summary = Summary()
        if args.rescore:
            rescore(
                ctx.conn,
                cfg,
                book,
                run_id=ctx.run_id,
                client=client,
                dry_run=args.dry_run,
                summary=summary,
            )
            print()
            print(section("RE-SCORED JOBS", len(summary.lines)))
            for line in summary.lines:
                print(line)
            print(rule())
            print(
                f"RESCORE DONE: {summary.examined} job(s) re-scored: ready {summary.ready}, "
                f"low score {summary.low_score}  (LLM calls {summary.llm_calls}, "
                f"cached {summary.llm_cached})"
            )
            print("NEXT: agent rank --top 10")
            return EXIT_OK
        try:
            run_analysis(
                ctx.conn, cfg, book, run_id=ctx.run_id, limit=args.limit, use_jd=use_jd,
                fetch=fetcher, fetch_limit=args.fetch_limit if fetcher else 0, client=client,
                dry_run=args.dry_run, summary=summary,
            )  # fmt: skip
        finally:
            if fetcher is not None:
                fetcher.close()
            print()
            print(section("JOBS EXAMINED", len(summary.lines)))
            for line in summary.lines:
                print(line)
        print(rule())
        print(
            f"ANALYZE DONE: examined {summary.examined}: ready {summary.ready}, low score "
            f"{summary.low_score}, skipped {summary.skipped}, awaiting your decision "
            f"{summary.awaiting}, still need a description {summary.pending_jd}"
        )
        print(
            f"  descriptions fetched {summary.jd_fetched} (LinkedIn page loads), LLM calls "
            f"{summary.llm_calls} (+{summary.llm_cached} cached, {summary.llm_failed} failed)"
        )
        if summary.awaiting:
            print("NEXT: agent review    (decide the jobs that are waiting for you)")
        if summary.pending_jd:
            print(
                "NEXT: run 'agent analyze --slow' again to read more descriptions "
                f"(each run reads up to --fetch-limit {args.fetch_limit})"
            )
        return EXIT_OK

    return guarded(paths, "analyze", body)


def _recheck(conn: Any, paths: Any) -> int:
    """Re-run the card filters on waiting jobs with the CURRENT config; release those that pass.

    Only jobs the user has not decided on are touched. Jobs that still need a decision stay.
    """
    from .engine.analyzer import card_shows_closed, decide_card

    cfg = load_config(paths)
    print(banner("REVIEW RECHECK", "re-run the card filters on waiting jobs"))
    released = kept = skipped = 0
    for r in repo.pending_decisions(conn):
        if r["decision_at"]:
            kept += 1
            continue
        if card_shows_closed(r["location"] or "", r["raw_text"] or ""):
            repo.release_pending(conn, r["id"], "re-check: card says closed", to_skipped=True)
            skipped += 1
            continue
        out, _info = decide_card(
            title=r["title"] or "", company=r["company"] or "", location=r["location"] or "",
            cfg=cfg, approved=repo.approved_kinds(r),
        )  # fmt: skip
        if out.kind == "pass":
            repo.release_pending(conn, r["id"], "re-check: filters now pass")
            released += 1
        elif out.kind == "skip":
            repo.release_pending(conn, r["id"], f"re-check: {out.reason}", to_skipped=True)
            skipped += 1
        else:  # still needs the user: refresh the (possibly stale) question and reason
            repo.refresh_pending(conn, r["id"], out.ask or "unknown", out.reason)
            kept += 1
    print(rule())
    print(
        f"RECHECK: {released} job(s) released back to analysis, {skipped} skipped "
        f"(closed or below your minimum level), {kept} still waiting"
    )
    if released:
        print("NEXT: agent analyze --no-jd   (then: agent analyze --fetch-limit 3 --slow)")
    return EXIT_OK


def cmd_review(args: argparse.Namespace) -> int:
    """List jobs waiting for a decision (D-21); approve or reject them."""
    paths = get_paths()
    conn = connect_ready(paths, 5)
    if conn is None:
        return EXIT_ERROR
    try:
        if getattr(args, "questions", False) or args.answer or args.dismiss:
            if db.schema_version(conn) < 6:
                print("ERROR: database schema is old. Run: agent init", file=sys.stderr)
                return EXIT_ERROR
            return _questions(conn, paths, args)
        if getattr(args, "recheck", False):
            return _recheck(conn, paths)
        pending = repo.pending_decisions(conn)
        chosen = {"approve": args.approve or [], "reject": args.reject or []}
        if chosen["approve"] or chosen["reject"]:
            ids_all = [r["linkedin_job_id"] for r in pending]
            for action in ("approve", "reject"):
                ids = ids_all if chosen[action] == ["all"] else chosen[action]
                for jid in ids:
                    print(f"  {jid}: {repo.decide(conn, jid, action == 'approve')}")
            print("Run 'agent analyze' next: approved jobs continue through analysis.")
            return EXIT_OK
        print(banner("REVIEW", "jobs waiting for your decision"))
        if not pending:
            print("REVIEW: nothing is waiting for your decision.")
            return EXIT_OK
        print(f"REVIEW: {len(pending)} job(s) waiting for your decision")
        for r in pending:
            print()
            print(
                f"  {r['linkedin_job_id']}  [{r['decision_kind']}] {r['title']} | {r['company']} | "
                f"{r['location']}"
            )
            print(f"      {r['state_reason']}")
        print(rule())
        print(
            "Approve: agent review --approve ID [ID...]   Reject: agent review --reject ID "
            "[ID...]   (or 'all')"
        )
        return EXIT_OK
    finally:
        conn.close()


_PROFILE_SECTION = {
    "work_auth": "countries", "relocation": "countries", "compensation": "countries",
    "contact": "identity", "eeo": "eeo", "resume": "resumes", "cover_letter": "resumes",
}  # fmt: skip


def _questions(conn: Any, paths: Any, args: argparse.Namespace) -> int:
    """The question queue: things forms asked that only you can answer (typed locally)."""
    from .engine.intents import NEVER_AUTO, bank_ok, sensitivity_of
    from .engine.options import match_text, real_options
    from .profile.store import AnswerBank, ProfileError, question_key

    if args.dismiss:
        q = repo.get_question(conn, args.dismiss)
        if q is None or q["state"] != "open":
            print(f"ERROR: no open question {args.dismiss}. Nothing was changed.", file=sys.stderr)
            return EXIT_ERROR
        repo.close_question(conn, args.dismiss, "dismissed")
        print(f"dismissed question {args.dismiss}")
        return EXIT_OK
    if args.answer:
        q = repo.get_question(conn, args.answer)
        if q is None or q["state"] != "open":
            print(f"ERROR: no open question {args.answer}. Nothing was changed.", file=sys.stderr)
            return EXIT_ERROR
        intent = q["intent"]
        options = json.loads(q["options"] or "[]")
        if intent and sensitivity_of(intent) in NEVER_AUTO:
            print("This is a legal / consent / signature question: it is never answered by the "
                  "agent. Answer it yourself on the form (dismiss with --dismiss "
                  f"{q['id']}).", file=sys.stderr)  # fmt: skip
            return EXIT_ERROR
        if intent and not bank_ok(intent):
            part = intent.split(".")[0]
            sec = _PROFILE_SECTION.get(part, "all")
            print(f"'{intent}' is answered in your profile, not here. Run: agent profile "
                  f"--section {sec}", file=sys.stderr)  # fmt: skip
            return EXIT_ERROR
        print(f"Question: {q['label']}")
        if options:
            print("Options: " + " | ".join(real_options(options)[:25]))
        try:
            if getattr(args, "file", None):
                value = prompts.read_file_answer(args.file)
            elif options:
                value = prompts.read_single_line("Your answer (blank cancels): ")
            else:  # free text may be several paragraphs: read until a lone '.'
                value = prompts.check_length(prompts.read_multiline())
        except prompts.AnswerInputError as e:
            print(f"ERROR: {e}. Nothing was saved.", file=sys.stderr)
            return EXIT_ERROR
        if not value:
            print("Cancelled. Nothing was saved.")
            return EXIT_ERROR
        if options:
            hit = match_text(value, options)
            if hit is None:
                print("ERROR: that is not one of the options (type one of them). Nothing was "
                      "saved.", file=sys.stderr)  # fmt: skip
                return EXIT_ERROR
            value = hit
        key = intent if intent and bank_ok(intent) else question_key(q["label"])
        try:
            bank = AnswerBank.load(paths)
            bank.set(key, value, label=q["label"], source="review")
            bank.save()
        except (KeyError, ValueError, ProfileError) as e:
            print(f"ERROR: {e}. Nothing was saved.", file=sys.stderr)
            return EXIT_ERROR
        repo.close_question(conn, args.answer, "answered")
        print(f"captured: {prompts.describe(value)}")
        print(f"saved as {key}. Re-run: agent form fill ... (it will use this answer)")
        return EXIT_OK
    rows = repo.open_questions(conn)
    print(banner("QUESTIONS FOR YOU", "asked by application forms; * = required"))
    if not rows:
        print("QUESTIONS: none waiting for you.")
        return EXIT_OK
    print(f"QUESTIONS: {len(rows)} waiting for you")
    by_host: dict[str, list[Any]] = {}
    for r in rows:
        by_host.setdefault(r["host"] or "(unknown site)", []).append(r)
    for host, group in by_host.items():
        print()
        print(section(host, len(group)))
        qrows = [
            [f"#{r['id']}", "yes" if r["required"] else "no", r["label"][:62],
             str(len(json.loads(r["options"] or "[]")) or "-"), r["reason"][:44]]
            for r in group
        ]  # fmt: skip
        print(table(["id", "required", "question", "options", "why asked"], qrows, left=True))
    print(rule())
    print("Answer: agent review --answer ID    Skip: agent review --dismiss ID")
    return EXIT_OK


def cmd_rank(args: argparse.Namespace) -> int:
    paths = get_paths()
    conn = connect_ready(paths, 5)
    if conn is None:
        return EXIT_ERROR
    try:
        rows = repo.ranked(conn, args.top, args.state)
        if args.json:
            print(json.dumps([dict(r) for r in rows], indent=2, default=str))
            return EXIT_OK
        print(banner("RANKING", f"top {len(rows)} by score"))
        print(
            f"{'score':>5}  {'linkedin id':<11} {'state':<17} {'mode':<7} title | company  [parts]"
        )
        print(rule())
        for r in rows:
            d = json.loads(r["score_detail"]) if r["score_detail"] else {}
            parts = d.get("parts", {})
            short = " ".join(f"{k[:3]}={v}" for k, v in parts.items() if v is not None)
            print(
                f"{r['score']:>3}  {r['linkedin_job_id']:<11} {r['state']:<18} "
                f"{(r['work_mode'] or '-'):<7} {(r['title'] or '')[:36]} | "
                f"{(r['company'] or '')[:22]}  [{short}]"
            )
        print(rule())
        print(f"({len(rows)} shown; details: agent rank --json)")
        return EXIT_OK
    finally:
        conn.close()


# --- llm ------------------------------------------------------------------------------------


def _write_llm_config(paths: Any, provider: str | None, model: str | None) -> Config:
    raw: dict[str, Any] = {}
    if paths.config_file.exists():
        raw = json.loads(paths.config_file.read_text(encoding="utf-8"))
    llm = raw.setdefault("llm", {})
    if provider:
        if provider != llm.get("provider") and model is None:
            llm["model"] = ""  # a model name belongs to one provider; pick one with `llm models`
        llm["provider"] = provider
    if model is not None:
        llm["model"] = model
    cfg = Config.model_validate(raw)  # raises on invalid values before anything is written
    paths.config_file.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    return cfg


def _csv(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


def cmd_prefs(args: argparse.Namespace) -> int:
    """Show or change what you want to work on (ranking) and basic filters."""
    paths = get_paths()
    try:
        cfg = load_config(paths)
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    if args.action == "set":
        raw: dict[str, Any] = {}
        if paths.config_file.exists():
            raw = json.loads(paths.config_file.read_text(encoding="utf-8"))
        pref = raw.setdefault("preferences", {})
        cur = cfg.preferences
        if args.primary is not None:
            pref["primary_focus"] = _csv(args.primary)
        if args.add_primary:
            pref["primary_focus"] = list(
                dict.fromkeys(pref.get("primary_focus", cur.primary_focus) + _csv(args.add_primary))
            )
        if args.secondary is not None:
            pref["secondary_focus"] = _csv(args.secondary)
        if args.add_secondary:
            pref["secondary_focus"] = list(
                dict.fromkeys(
                    pref.get("secondary_focus", cur.secondary_focus) + _csv(args.add_secondary)
                )
            )
        if args.focus_weight is not None:
            raw.setdefault("scoring", {})["focus"] = args.focus_weight
        if args.min_score is not None:
            raw["min_score_to_apply"] = args.min_score
        if args.work_mode is not None:
            raw.setdefault("filters", {})["work_mode_preference"] = _csv(args.work_mode)
        if args.locations is not None:
            from .engine.locations import normalize_allowed

            cleaned, unknown, notes = normalize_allowed(_csv(args.locations))
            for note in notes:
                print(f"NOTE: {note}")
            if unknown and not args.keep_unknown:
                print(
                    f"ERROR: not recognised: {', '.join(unknown)}. Check the spelling. Nothing was "
                    "saved. (To keep a country that is not in the built-in table, add "
                    "--keep-unknown.)",
                    file=sys.stderr,
                )
                return EXIT_ERROR
            raw.setdefault("filters", {})["locations_allowed"] = cleaned
        try:
            cfg = Config.model_validate(raw)
        except Exception as e:  # pydantic ValidationError: nothing is written
            print(f"ERROR: invalid value: {e}", file=sys.stderr)
            return EXIT_ERROR
        paths.config_file.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        print("saved. To apply to jobs you already scored: agent analyze --rescore")
    f = cfg.filters
    print(banner("PREFERENCES", "what the analyzer scores and filters on"))
    print(
        f"focus weight (scoring.focus): {cfg.scoring.focus}   min score: {cfg.min_score_to_apply}"
    )
    print(f"primary focus  (counts most): {', '.join(cfg.preferences.primary_focus)}")
    print(f"secondary focus:              {', '.join(cfg.preferences.secondary_focus)}")
    print(f"work mode order: {', '.join(f.work_mode_preference)}")
    print(f"countries: {', '.join(f.locations_allowed) or '(no restriction)'}")
    print(rule())
    print("Easy way to change all this: agent setup     (skills you claim: agent skills)")
    print(f"Stored in: {paths.config_file}  (sections: preferences, scoring.focus, filters)")
    return EXIT_OK


def cmd_llm(args: argparse.Namespace) -> int:
    paths = get_paths()
    try:
        cfg = load_config(paths)
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    act = args.action
    if act == "status":
        has_key = bool(keychain.get_key(cfg.llm.provider)) if cfg.llm.provider != "none" else False
        print(banner("LLM", "provider and key status"))
        print(f"provider: {cfg.llm.provider}")
        print(f"model:    {cfg.llm.model or '(not set)'}")
        print(f"api key:  {'found in Keychain/env' if has_key else 'NOT set (agent llm key set)'}")
        _, why = make_client(cfg)
        print("READY" if not why else f"NOT READY: {why}")
        return EXIT_OK if not why else EXIT_ERROR
    if act == "set":
        if not (args.provider or args.model):
            print("ERROR: give --provider and/or --model", file=sys.stderr)
            return EXIT_ERROR
        try:
            cfg = _write_llm_config(paths, args.provider, args.model)
        except (ValueError, ConfigError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return EXIT_ERROR
        print(f"llm: provider={cfg.llm.provider} model={cfg.llm.model or '(not set)'}")
        return EXIT_OK
    if act == "key":
        prov = cfg.llm.provider
        if prov not in ("gemini", "mistral"):
            print(f"ERROR: llm.provider is '{prov}'. Run: agent llm set --provider gemini")
            return EXIT_ERROR
        if args.key_action == "set":
            print(f"macOS will ask for your {prov} API key (it is stored in the Keychain only).")
            return EXIT_OK if keychain.set_key_interactive(prov) == 0 else EXIT_ERROR
        if args.key_action == "clear":
            keychain.delete_key(prov)
            print("key removed from the Keychain (if it existed)")
            return EXIT_OK
        print("ERROR: use 'agent llm key set' or 'agent llm key clear'", file=sys.stderr)
        return EXIT_ERROR
    # models / test need a key (and for test, a model)
    prov = cfg.llm.provider
    key = keychain.get_key(prov) if prov in ("gemini", "mistral") else None
    if not key:
        print("ERROR: no API key. Run: agent llm set --provider gemini ; agent llm key set")
        return EXIT_ERROR
    client = LLMClient(
        provider=prov, model=cfg.llm.model, api_key=key, base_url=cfg.llm.base_url, min_interval=0
    )
    try:
        if act == "models":
            names = client.list_models()
            print(f"{len(names)} model(s) available to this key:")
            for n in names:
                print(f"  {n}")
            print("Pick one and run: agent llm set --model NAME")
            return EXIT_OK
        t0 = time.monotonic()
        raw = client.generate_json("Reply with one JSON object only.", 'Return {"ok": true}')
        ok = '"ok"' in raw
        print(f"{'PASS' if ok else 'FAIL'}: {prov}/{cfg.llm.model} answered in "
              f"{time.monotonic() - t0:.1f}s")  # fmt: skip
        return EXIT_OK if ok else EXIT_ERROR
    except LLMError as e:
        print(f"FAIL: {e}")
        return EXIT_ERROR


def add_parsers(sub: Any) -> None:
    an = sub.add_parser("analyze", help="filter + score saved jobs (reads descriptions lazily)")
    an.add_argument("--limit", type=int, default=500, help="max jobs examined (default 500)")
    an.add_argument(
        "--fetch-limit", type=int, default=10,
        help="max job descriptions to read from LinkedIn this run (page loads; default 10)",
    )  # fmt: skip
    an.add_argument("--no-jd", action="store_true", help="card filters only; read no descriptions")
    an.add_argument("--no-llm", action="store_true", help="rules only; no LLM calls")
    an.add_argument("--dry-run", action="store_true", help="show decisions, write nothing")
    an.add_argument("--slow", action="store_true", help="double every wait (use for live runs)")
    an.add_argument(
        "--rescore", action="store_true",
        help="re-score finished jobs with the current preferences/weights (no page loads)",
    )  # fmt: skip
    an.set_defaults(fn=cmd_analyze)

    rv = sub.add_parser("review", help="jobs waiting for your decision (location / seniority)")
    rv.add_argument("--approve", nargs="+", metavar="ID", help="LinkedIn job ids, or 'all'")
    rv.add_argument("--reject", nargs="+", metavar="ID", help="LinkedIn job ids, or 'all'")
    rv.add_argument(
        "--recheck", action="store_true",
        help="re-run the card filters with the current config and release jobs that now pass",
    )  # fmt: skip
    rv.add_argument("--questions", action="store_true", help="list questions forms asked of you")
    rv.add_argument("--answer", type=int, metavar="QID", help="answer one question (typed locally)")
    rv.add_argument("--file", help="with --answer: read the answer from a text file (long answers)")
    rv.add_argument("--dismiss", type=int, metavar="QID", help="drop one question")
    rv.set_defaults(fn=cmd_review)

    rk = sub.add_parser("rank", help="scored jobs, best first")
    rk.add_argument("--top", type=int, default=20)
    rk.add_argument("--state", help="e.g. READY, SKIPPED_LOW_SCORE")
    rk.add_argument("--json", action="store_true")
    rk.set_defaults(fn=cmd_rank)

    pf = sub.add_parser("prefs", help="show/change what you want to work on (ranking) and filters")
    pf.add_argument("action", choices=["show", "set"], nargs="?", default="show")
    pf.add_argument("--primary", help="comma list; REPLACES the primary focus keywords")
    pf.add_argument("--add-primary", help="comma list added to the primary focus keywords")
    pf.add_argument("--secondary", help="comma list; REPLACES the secondary focus keywords")
    pf.add_argument("--add-secondary", help="comma list added to the secondary keywords")
    pf.add_argument("--focus-weight", type=float, help="0 = ignore focus; default 0.2; try 0.4")
    pf.add_argument("--min-score", type=int, help="minimum score to be READY (default 60)")
    pf.add_argument("--work-mode", help="best first, e.g. remote,hybrid,onsite")
    pf.add_argument("--locations", help="allowed countries, e.g. India,Germany,United Kingdom")
    pf.add_argument(
        "--keep-unknown", action="store_true",
        help="with --locations: keep countries that are not in the built-in table",
    )  # fmt: skip
    pf.set_defaults(fn=cmd_prefs)

    lm = sub.add_parser("llm", help="LLM provider, model and API key (Keychain)")
    lm.add_argument("action", choices=["status", "set", "key", "models", "test"])
    lm.add_argument("key_action", nargs="?", choices=["set", "clear"], help="for 'key'")
    lm.add_argument("--provider", choices=["gemini", "mistral", "none"])
    lm.add_argument("--model")
    lm.set_defaults(fn=cmd_llm)
