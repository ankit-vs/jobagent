"""Glue for LLM help: drafts for unanswered form questions, projects, resume text, and
profile-time question suggestions. The data-sharing boundary is in engine/llm_answers.py.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import prompts
from .cli_m2 import make_client
from .cli_runtime import EXIT_ERROR, EXIT_OK, config_for
from .config import ConfigError
from .engine.learn import Item
from .engine.llm_answers import (
    MAX_QUESTIONS,
    AskedQuestion,
    Draft,
    draft_answers,
    redact,
    suggest_questions,
)
from .engine.options import norm
from .engine.similar import SUGGEST, similarity
from .llm.client import LLMError
from .paths import Paths, get_paths
from .profile.models import Profile, Project
from .profile.store import AnswerBank, load_profile, question_key, save_profile

_TEXT_LIMIT = 200_000


def read_resume_text(paths: Paths) -> str:
    try:
        return paths.resume_text_file.read_text(encoding="utf-8")
    except OSError:
        return ""


def related_answers(bank: AnswerBank, label: str, n: int = 3) -> list[tuple[str, str]]:
    scored: list[tuple[float, str, str]] = []
    for e in bank.entries.values():
        other = str(e.get("label") or "")
        if other and e.get("value"):
            s = similarity(label, other)
            if s >= SUGGEST - 0.15:
                scored.append((s, other, str(e["value"])))
    scored.sort(reverse=True)
    return [(q, a) for _, q, a in scored[:n]]


def _apply_skip_rules(paths: Paths, items: list[Item]) -> list[Item]:
    """Drop questions an LLM cannot know ("Website", "GitHub"...), per engine/skiplist.py."""
    from .engine import skiplist

    phrases = skiplist.active_phrases(paths.skip_questions_file)
    keep: list[Item] = []
    silent: list[str] = []
    for it in items:
        d = skiplist.decide(it.label, it.required, phrases)
        if d.action == "draft":
            keep.append(it)
        elif d.action == "skip":
            silent.append(it.label[:40])
        else:
            kind = "required" if it.required else "optional"
            print(
                f"\n  '{it.label[:70]}' ({kind}) looks like '{d.phrase}' (match {d.score:.2f}): "
                "the model cannot know this."
            )
            raw = prompts.read_single_line(
                "      [Enter] skip the AI for it   [d] let the AI draft it anyway: "
            ).lower()
            if raw.startswith("d"):
                keep.append(it)
            else:
                silent.append(it.label[:40] + " (you chose)")
    if silent:
        print(
            f"  not sent to the AI ({len(silent)}): "
            + "; ".join(silent[:8])
            + (" ..." if len(silent) > 8 else "")
            + "   (change with: agent profile skip-questions)"
        )
    return keep


def ai_drafts(
    paths: Paths, profile: Profile, bank: AnswerBank, items: list[Item],
    *, job_title: str = "", company: str = "", with_resume: bool = True,
    show_prompt: bool = False,
) -> dict[str, Draft]:  # fmt: skip
    """{normalised question: Draft} for the items the model could ground. {} + message on failure.

    Profile-only items (pay, authorisation, contact, EEO) are never sent or drafted.
    """
    from .engine.llm_answers import build_prompt

    usable = _apply_skip_rules(paths, [i for i in items if i.bank_key is not None])[:MAX_QUESTIONS]
    if not usable:
        return {}
    try:
        client, why = make_client(config_for(paths))
    except ConfigError as e:
        print(f"\n  --ai: {e}")
        return {}
    if client is None:
        print(f"\n  --ai skipped: {why}")
        return {}
    qs = [
        AskedQuestion(f"q{n}", i.label, i.field.type, i.options, i.required,
                      related_answers(bank, i.label))
        for n, i in enumerate(usable, 1)
    ]  # fmt: skip
    resume = read_resume_text(paths) if with_resume else ""
    kw: dict[str, Any] = {"job_title": job_title, "company": company,
                          "resume_text": resume, "with_resume": bool(resume)}  # fmt: skip
    if show_prompt:
        print("\n----- PROMPT SENT TO THE MODEL -----")
        print(build_prompt(qs, profile, **kw))
        print("----- END -----")
    print(f"\n  Asking {client.provider}/{client.model} to draft {len(qs)} answer(s) from your "
          "profile (no contact details, pay or authorisation are sent)...")  # fmt: skip
    trace: list[str] = []
    thin = not (profile.projects or profile.employment or resume)
    if thin:
        print("  note: no projects, employment summaries or resume text are stored yet, so the "
              "model has little to ground answers in (agent profile projects add / "
              "resume-text import).")  # fmt: skip
    try:
        drafts = draft_answers(client, qs, profile, trace=trace, **kw)
    except LLMError as e:
        print(f"  LLM draft failed: {e}. Continuing without drafts.")
        return {}
    by_q = {q.id: q.label for q in qs}
    for line in trace:
        if line.startswith("raw:"):
            if show_prompt:
                print("  ----- MODEL REPLY -----\n  " + line[4:].replace("\n", "\n  "))
        else:
            qid, _, why = line.partition(" ")
            print(f"  no draft for '{by_q.get(qid, qid)[:60]}': {why}")
    by_id = {q.id: i for q, i in zip(qs, usable, strict=True)}
    out = {norm(by_id[d.id].label): d for d in drafts}
    print(f"  {len(out)} draft(s) ready; you approve each one before it is typed.")
    return out


# -- projects -----------------------------------------------------------------------------------


def _split_tech(raw: str) -> list[str]:
    return [t.strip() for t in re.split(r"[,;]", raw) if t.strip()]


def projects_cmd(paths: Paths, args: argparse.Namespace) -> int:
    p = load_profile(paths) or Profile()
    names = list(args.names or [])
    act = names[0] if names else "list"
    if act == "list":
        if not p.projects:
            print("PROJECTS: none yet. Add one: agent profile projects add")
        if p.projects:
            from .engine.render import table

            print(
                table(
                    ["project", "company", "role", "tech"],
                    [
                        [
                            pr.name,
                            pr.company or "-",
                            (pr.role or "-")[:40],
                            ", ".join(pr.tech) or "-",
                        ]
                        for pr in p.projects
                    ],
                    left=True,
                )
            )
        return EXIT_OK
    if act == "remove":
        want = " ".join(names[1:]).strip().lower()
        keep = [x for x in p.projects if x.name.lower() != want]
        if len(keep) == len(p.projects):
            print(f"ERROR: no project named '{want}'. Nothing was changed.", file=sys.stderr)
            return EXIT_ERROR
        p.projects = keep
        save_profile(paths, Profile.model_validate(p.model_dump()))
        print(f"removed project '{want}'")
        return EXIT_OK
    if act != "add":
        print("ERROR: use: agent profile projects list | add | remove NAME", file=sys.stderr)
        return EXIT_ERROR
    if not sys.stdin.isatty() and not args.force_input:
        print("agent profile projects add asks questions: run it in a terminal.", file=sys.stderr)
        return EXIT_ERROR
    print("Describe a project you worked on. Stays on this Mac; used only to draft answers "
          "that you approve. Blank name stops.")  # fmt: skip
    name = prompts.read_single_line("Project name: ")
    if not name:
        return EXIT_OK
    company = prompts.read_single_line("Employer (blank if none): ")
    role = prompts.read_single_line("Your role: ")
    tech = _split_tech(prompts.read_single_line("Technologies (comma separated): "))
    print("What it was and what you did (finish with a line containing only '.'):")
    summary = prompts.read_multiline(prompt=False)
    outcome = prompts.read_single_line("Result / impact (numbers if you have them): ")
    try:
        p.projects.append(Project(name=name, company=company, role=role, tech=tech,
                                  summary=summary, outcome=outcome))  # fmt: skip
        save_profile(paths, Profile.model_validate(p.model_dump()))
    except ValidationError as e:
        err = e.errors()[0]
        field = ".".join(str(x) for x in err["loc"][-1:])
        print(f"ERROR: {field}: {err['msg']}. Nothing was saved. Run the command again.",
              file=sys.stderr)  # fmt: skip
        return EXIT_ERROR
    print(f"saved project '{name}'. Total: {len(p.projects)}")
    return EXIT_OK


# -- resume text --------------------------------------------------------------------------------


def _pdf_text(path: Path, notes: list[str]) -> str:
    """Text of a PDF: pdftotext, pypdf, then macOS PDFKit. `notes` collects why a reader failed."""
    exe = shutil.which("pdftotext")
    if exe:
        r = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, text=True,
                           timeout=60, check=False)  # fmt: skip
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout
        notes.append(f"pdftotext: {r.stderr.strip()[:120] or 'no text'}")
    else:
        notes.append("pdftotext: not installed (brew install poppler)")
    try:
        from pypdf import PdfReader  # optional

        txt = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)
        if txt.strip():
            return txt
        notes.append("pypdf: no text")
    except ImportError:
        notes.append("pypdf: not installed (pip install pypdf)")
    except Exception as e:  # noqa: BLE001 - a damaged PDF: try the next reader
        notes.append(f"pypdf: {type(e).__name__}")
    txt = _pdfplumber_text(path, notes)
    return txt or _pdf_text_macos(path, notes)


def _pdfplumber_text(path: Path, notes: list[str]) -> str:
    try:
        import pdfplumber  # optional
    except ImportError:
        return ""
    try:
        with pdfplumber.open(str(path)) as pdf:
            return "\n".join((pg.extract_text() or "") for pg in pdf.pages)
    except Exception as e:  # noqa: BLE001
        notes.append(f"pdfplumber: {type(e).__name__}")
        return ""


def _pdf_text_macos(path: Path, notes: list[str]) -> str:
    """macOS built-in PDFKit through osascript (no install needed)."""
    exe = shutil.which("osascript")
    if not exe:
        notes.append("PDFKit: not on macOS")
        return ""
    script = (
        "ObjC.import('PDFKit');"
        " function run(argv) {"
        "  var d = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));"
        "  if (!d) { return ''; }"
        "  var s = d.string; return s ? ObjC.unwrap(s) : ''; }"
    )
    try:
        r = subprocess.run([exe, "-l", "JavaScript", "-e", script, str(path)],
                           capture_output=True, text=True, timeout=60, check=False)  # fmt: skip
    except (OSError, subprocess.SubprocessError) as e:
        notes.append(f"PDFKit: {type(e).__name__}")
        return ""
    if r.returncode != 0:
        notes.append(f"PDFKit: {r.stderr.strip()[:160]}")
        return ""
    if not r.stdout.strip():
        notes.append("PDFKit: opened the file but found no text (scanned or protected PDF)")
    return r.stdout


def _docx_text(path: Path) -> str:
    """Text of a .docx (a zip of XML): paragraphs in order, no extra package needed."""
    import zipfile
    from xml.etree import ElementTree

    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    paras = ["".join(t.text or "" for t in p.iter(f"{ns}t")) for p in root.iter(f"{ns}p")]
    return "\n".join(paras)


def _read_resume_source(src: Path, notes: list[str]) -> str:
    ext = src.suffix.lower()
    try:
        if ext == ".pdf":
            return _pdf_text(src, notes)
        if ext == ".docx":
            return _docx_text(src)
        data = src.read_bytes()
    except Exception as e:  # noqa: BLE001 - bad zip, unreadable file...
        notes.append(f"{ext or 'file'}: {type(e).__name__}: {e}"[:160])
        return ""
    if b"\x00" in data[:2000]:
        notes.append("this looks like a binary file; use .pdf, .docx or .txt")
        return ""
    return data.decode("utf-8", errors="replace")


def resume_text_cmd(paths: Paths, args: argparse.Namespace) -> int:
    names = list(args.names or [])
    act = names[0] if names else "show"
    f = paths.resume_text_file
    if act == "show":
        t = read_resume_text(paths)
        print(f"RESUME TEXT: {len(t)} characters stored" if t else "RESUME TEXT: none stored. "
              "Import: agent profile resume-text import PATH.pdf|.txt")  # fmt: skip
        return EXIT_OK
    if act == "remove":
        f.unlink(missing_ok=True)
        print("resume text removed")
        return EXIT_OK
    if act != "import" or len(names) < 2:
        print("ERROR: use: agent profile resume-text import PATH | show | remove", file=sys.stderr)
        return EXIT_ERROR
    src = Path(" ".join(names[1:]).replace("\\ ", " ")).expanduser()  # pasted 'a\ b' paths
    if not src.is_file():
        print(f"ERROR: {src} not found. Nothing was changed.", file=sys.stderr)
        return EXIT_ERROR
    notes: list[str] = []
    text = redact(_read_resume_source(src, notes)).strip()[:_TEXT_LIMIT]
    if len(text) < 200:
        print("ERROR: could not extract enough text from the file. What happened:",
              file=sys.stderr)  # fmt: skip
        for n in notes or ["the file has almost no text"]:
            print(f"  - {n}", file=sys.stderr)
        print("Fix: install a reader (brew install poppler  or  pip install pypdf), or "
              "save the resume as .txt/.docx and import that. Nothing was changed.",
              file=sys.stderr)  # fmt: skip
        return EXIT_ERROR
    f.write_text(text + "\n", encoding="utf-8")
    f.chmod(0o600)
    print(f"stored {len(text)} characters (e-mails, phones and links removed) in {f}")
    return EXIT_OK


# -- profile-time question suggestions ------------------------------------------------------------


def questions_cmd(paths: Paths, args: argparse.Namespace) -> int:
    p = load_profile(paths)
    if p is None:
        print("ERROR: no profile yet. Run: agent profile", file=sys.stderr)
        return EXIT_ERROR
    client, why = make_client(config_for(paths))
    if client is None:
        print(f"ERROR: {why}", file=sys.stderr)
        return EXIT_ERROR
    count = max(3, min(int(args.count), 25))
    print(f"Asking {client.provider}/{client.model} for the questions forms usually ask someone "
          "with your background (profile text only; no contact details)...")  # fmt: skip
    try:
        sugg = suggest_questions(client, p, resume_text=read_resume_text(paths), count=count)
    except LLMError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    bank = AnswerBank.load(paths)
    todo = [s for s in sugg if bank.get(question_key(s.question)) is None]
    print(f"{len(sugg)} suggested, {len(todo)} not answered yet.")
    if not sys.stdin.isatty() and not args.force_input:
        for s in todo:
            print(f"  - {s.question}")
        return EXIT_OK
    saved = 0
    for n, s in enumerate(todo, 1):
        print(f"\n[{n}/{len(todo)}] {s.question}" + (f"\n      why: {s.why}" if s.why else ""))
        if s.kind == "yes_no":
            ans = prompts.read_single_line("      your answer (yes/no, Enter skips): ")
            ans = {"y": "Yes", "yes": "Yes", "n": "No", "no": "No"}.get(ans.lower(), "")
        else:
            print("      type your answer; finish with '.' (Enter then '.' skips)")
            ans = prompts.check_length(prompts.read_multiline(prompt=False))
        if ans:
            bank.set(question_key(s.question), ans, label=s.question, source="profile-questions")
            bank.save()
            saved += 1
    print(f"\nsaved {saved} answer(s); they are reused for the same or very similar questions.")
    return EXIT_OK


def cmd_names() -> tuple[str, ...]:
    return ("projects", "resume-text", "questions")


def run(paths: Paths | None, args: argparse.Namespace) -> int:
    paths = paths or get_paths()
    return {"projects": projects_cmd, "resume-text": resume_text_cmd,
            "questions": questions_cmd}[args.action](paths, args)  # fmt: skip
