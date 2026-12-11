#!/usr/bin/env python3
"""Progress of an SDLC phase: its questions and answers, and where it stopped.

Reads three things the pipeline already keeps, so nothing depends on an agent's
memory:

  * .claude/logs/phase-journal.jsonl, written by the capture_qa.py hook: every
    question round put to the user (`asked`) and its answers (`answered`), plus the
    `note` and `abandoned` events this script adds;
  * .claude/logs/tool-usage.jsonl: the phase's runs and its approval events;
  * the phase document's front matter, and `git status` of the phase folder.

Commands:

  status       --story ID --phase id [--json]
      Where the phase is. `interrupted:*` states mean an earlier run stopped before
      the phase was approved and committed; the /sdlc orchestrator then asks the
      user whether to continue or start over.
  resume-brief --story ID --phase id
      The RESUME block for a new phase agent: the answered questions, the draft and
      any pending change request.
  note         --story ID --phase id --kind change-request --text "..."
      Record something said outside a question dialog (a change request).
  abandon      --story ID --phase id [--include-extra]
      Start over: the current attempt's questions are kept but marked superseded;
      uncommitted files in the phase folder are copied to
      .claude/logs/phase-state/<ID>/<phase>/attempt-<time>/ and then removed or
      restored to their committed version. --include-extra does the same for the
      phase's extra_writable paths (e.g. shop/ for implementation).
  qa-report    --story ID --phase id [--version V]
      Write docs/sdlc/<ID>/reports/<phase folder>-qa.md (one section per version,
      newest first) and refresh reports/README.md. Run at the approval gate.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdlc_lib import (  # noqa: E402
    REPO, PipelineConfigError, document_path, find_phase, front_matter, load_pipeline,
    qa_report_path,
)
from tool_usage import LOG_REL, _parse_ts, _table, _time, _yaml_str, read_log, write_overview  # noqa: E402

JOURNAL_REL = Path(".claude") / "logs" / "phase-journal.jsonl"
BACKUP_REL = Path(".claude") / "logs" / "phase-state"
RECENT = timedelta(minutes=10)
QA_SECTION = re.compile(r"<!-- qa: (?P<meta>\{.*?\}) -->\n.*?<!-- end qa -->\n?", re.DOTALL)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_journal(path: Path) -> list[dict]:
    return read_log(path)  # same format: one JSON object with "ts" per line


def append(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


# --- selecting a phase's entries ---------------------------------------------------

def phase_runs(entries: list[dict], story: str, phase: str) -> set[str]:
    return {e["run"] for e in entries if e.get("run") and e.get("story") == story and e.get("phase") == phase}


def belongs(entry: dict, story: str, phase: str, runs: set[str]) -> bool:
    """Tagged with this phase, and with this story (or, before the ID was known, one of its runs)."""
    if entry.get("phase") != phase:
        return False
    return entry["story"] == story if entry.get("story") else entry.get("run") in runs


def approvals(tool_entries: list[dict], story: str, phase: str) -> list[dict]:
    return [e for e in tool_entries
            if e.get("event") == "approved" and e.get("story") == story and e.get("phase") == phase]


def between(entries: list[dict], begin: datetime | None, end: datetime | None) -> list[dict]:
    return [e for e in entries
            if (begin is None or _parse_ts(e["ts"]) > begin) and (end is None or _parse_ts(e["ts"]) <= end)]


# --- question rounds ---------------------------------------------------------------

def rounds_of(entries: list[dict]) -> list[dict]:
    """Pair each `asked` round with its `answered` event (by tool_use_id, else the next one of its session)."""
    by_id = {e["tool_use_id"]: e for e in entries if e.get("event") == "answered" and e.get("tool_use_id")}
    used: set[int] = set()
    rounds = []
    for i, a in enumerate(entries):
        if a.get("event") != "asked":
            continue
        ans = by_id.get(a.get("tool_use_id")) if a.get("tool_use_id") else None
        if ans is None and not a.get("tool_use_id"):
            for j in range(i + 1, len(entries)):
                e = entries[j]
                if j not in used and e.get("event") == "answered" and e.get("session") == a.get("session"):
                    used.add(j)
                    ans = e
                    break
        rounds.append({"asked": a, "answered": ans})
    return rounds


def answer_for(rnd: dict, question: dict) -> tuple[str, str]:
    """(answer, notes) for one question of a round; ("", "") if it wasn't answered."""
    ans = rnd.get("answered")
    if not ans:
        return "", ""
    text = (ans.get("answers") or {}).get(question.get("question", ""), "")
    if not text and ans.get("raw") and len(rnd["asked"].get("questions") or []) == 1:
        text = ans["raw"]
    elif not text and ans.get("raw"):
        text = f"(see the recorded response) {ans['raw'][:300]}"
    return text, (ans.get("notes") or {}).get(question.get("question", ""), "")


def kind_of_answer(answer: str) -> str:
    a = answer.strip().lower()
    if not a:
        return "unanswered"
    if a.startswith("decide for me"):
        return "decided for me"
    if a == "skip" or a.startswith("skip "):
        return "skipped"
    return "answered"


def numbered(rounds: list[dict]) -> list[dict]:
    """Clarification rounds with their questions numbered Q1, Q2, ... and their round number."""
    out, n = [], 0
    clarify = [r for r in rounds if r["asked"].get("kind", "clarify") == "clarify"]
    # A round left unanswered and followed by another was asked again (resume) or
    # dropped: it gets no question numbers, so the re-asked round keeps its IDs.
    clarify = [r for i, r in enumerate(clarify) if r["answered"] is not None or i == len(clarify) - 1]
    for idx, r in enumerate(clarify, 1):
        qs = []
        for q in r["asked"].get("questions") or []:
            n += 1
            answer, notes = answer_for(r, q)
            qs.append({**q, "id": f"Q{n}", "answer": answer, "notes": notes, "result": kind_of_answer(answer)})
        out.append({"round": r["asked"].get("round") or idx, "area": r["asked"].get("area", ""),
                    "asked_at": r["asked"]["ts"], "answered": r["answered"] is not None,
                    "answered_at": (r["answered"] or {}).get("ts", ""), "questions": qs})
    return out


# --- git ---------------------------------------------------------------------------

def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def dirty(root: Path, rel: str) -> list[tuple[str, str]] | None:
    """Uncommitted changes under a path as (XY code, path); None if git can't tell."""
    try:
        res = git(root, "status", "--porcelain", "--untracked-files=all", "--", rel)
    except OSError:
        return None
    if res.returncode != 0:
        return None
    out = []
    for line in res.stdout.splitlines():
        if len(line) > 3:
            out.append((line[:2], line[3:].strip().strip('"')))
    return out


# --- progress ----------------------------------------------------------------------

def phase_progress(root: Path, story: str, phase_id: str, *, config: dict | None = None,
                   tool_entries: list[dict] | None = None, journal: list[dict] | None = None,
                   at: datetime | None = None) -> dict:
    config = config or load_pipeline(root)
    phase = find_phase(config, phase_id)
    tool_entries = read_log(root / LOG_REL) if tool_entries is None else tool_entries
    journal = read_journal(root / JOURNAL_REL) if journal is None else journal
    at = at or datetime.now(timezone.utc)

    rel = document_path(config, story, phase)
    doc = root / rel
    fm = front_matter(doc.read_text(encoding="utf-8", errors="replace")) if doc.is_file() else {}
    status = (fm.get("status") or "").lower()

    runs = phase_runs(tool_entries + journal, story, phase_id)
    approved = approvals(tool_entries, story, phase_id)
    last_approval = _parse_ts(approved[-1]["ts"]) if approved else None
    mine = [e for e in journal if belongs(e, story, phase_id, runs)]
    abandons = [e for e in between(mine, last_approval, None) if e.get("event") == "abandoned"]
    begin = _parse_ts(abandons[-1]["ts"]) if abandons else last_approval

    calls = [e for e in between(tool_entries, begin, None)
             if e.get("tool") and not e.get("blocked") and belongs(e, story, phase_id, runs)]
    attempt = [e for e in between(mine, begin, None) if e.get("event") != "abandoned"]
    rounds = rounds_of(attempt)
    clarify = numbered(rounds)
    # Change requests made after the last time the gate was asked: by position in the
    # journal, not time, since a note can share its second with the gate question.
    gate_at = max((i for i, e in enumerate(attempt) if e.get("event") == "asked" and e.get("kind") == "gate"),
                  default=-1)
    changes = [e["text"] for e in attempt[gate_at + 1:]
               if e.get("event") == "note" and e.get("kind") == "change-request"]
    stamps = [_parse_ts(e["ts"]) for e in calls + attempt]
    last_activity = max(stamps) if stamps else None
    pending = clarify[-1] if clarify and not clarify[-1]["answered"] else None
    answered = [q for r in clarify if r["answered"] for q in r["questions"]]

    draft = None
    gate_step = None
    changed = None
    if doc.is_file() and status == "approved":
        changed = dirty(root, f"{config['docs_root']}/{story}/{phase['folder']}")
        if changed:
            state = "interrupted:gate"
            done = any(e.get("version") == fm.get("version") for e in approved)
            gate_step = "commit" if done else "finish"
        elif calls or attempt:
            state = None  # a revision was started after the approval
        else:
            state = "approved"
    elif doc.is_file():
        draft = {"path": rel, "version": fm.get("version", "")}
        state = ("interrupted:pending-round" if pending
                 else "interrupted:changes" if changes else "interrupted:draft")
    else:
        state = None if calls or attempt else "not-started"
    if state is None:
        state = ("interrupted:pending-round" if pending
                 else "interrupted:questions" if answered else "interrupted:started")

    return {
        "story": story,
        "phase": phase_id,
        "state": state,
        "document": rel,
        "draft": draft,
        "gate_step": gate_step,
        "uncommitted": [p for _, p in changed] if changed else [],
        "last_activity": last_activity.isoformat(timespec="seconds") if last_activity else "",
        "recent": bool(last_activity and at - last_activity < RECENT),
        "rounds_answered": sum(1 for r in clarify if r["answered"]),
        "answered": answered,
        "pending_round": pending,
        "next_question": f"Q{sum(len(r['questions']) for r in clarify if r['answered']) + 1}",
        "next_round": sum(1 for r in clarify if r["answered"]) + 1,
        "change_requests": changes,
        "superseded_attempts": len(abandons),
    }


def describe(p: dict) -> str:
    """One line for people, e.g. for sdlc_status.py."""
    state = p["state"]
    if not state.startswith("interrupted"):
        return state
    bits = {
        "interrupted:started": "agent started, nothing answered yet",
        "interrupted:questions": f"{p['rounds_answered']} round(s) answered, no draft yet",
        "interrupted:pending-round": f"{p['rounds_answered']} round(s) answered, round "
                                     f"{p['pending_round']['round'] if p['pending_round'] else '?'} not answered",
        "interrupted:draft": f"draft v{(p['draft'] or {}).get('version', '?')} written, not approved",
        "interrupted:changes": f"changes requested on draft v{(p['draft'] or {}).get('version', '?')}, not applied yet",
        "interrupted:gate": f"approved but not {'committed' if p['gate_step'] == 'commit' else 'finished (report, commit)'}",
    }[state]
    when = f"; last activity {_time(p['last_activity'])} UTC" if p["last_activity"] else ""
    recent = " (less than 10 minutes ago: another conversation may still be running it)" if p["recent"] else ""
    return f"INTERRUPTED: {bits}{when}{recent}"


def resume_brief(p: dict) -> str:
    answered = [{"id": q["id"], "header": q["header"], "question": q["question"],
                 "answer": q["answer"], **({"notes": q["notes"]} if q["notes"] else {})}
                for q in p["answered"]]
    draft = f"{p['draft']['path']} v{p['draft']['version']}" if p["draft"] else "none"
    changes = "\n".join(f"- {c}" for c in p["change_requests"]) or "none"
    return (
        "RESUME:\n"
        f"ANSWERED:\n```json\n{json.dumps(answered, indent=2, ensure_ascii=False)}\n```\n"
        f"NEXT_QUESTION: {p['next_question']}\n"
        f"NEXT_ROUND: {p['next_round']}\n"
        f"DRAFT: {draft}\n"
        f"PENDING_CHANGES: {changes}\n"
    )


# --- abandon (start over) ----------------------------------------------------------

def abandon(root: Path, story: str, phase_id: str, include_extra: bool = False) -> dict:
    config = load_pipeline(root)
    phase = find_phase(config, phase_id)
    folder = f"{config['docs_root']}/{story}/{phase['folder']}"
    targets = [folder] + (list(phase.get("extra_writable", [])) if include_extra else [])
    changes: list[tuple[str, str]] = []
    for t in targets:
        found = dirty(root, t)
        if found is None:
            raise LookupError("git status failed; is this a git repository?")
        changes += found
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = root / BACKUP_REL / story / phase_id / f"attempt-{stamp}"
    moved, restored, skipped = [], [], []
    for code, path in changes:
        if " -> " in path:  # a rename: leave it to the user
            skipped.append(path)
            continue
        src = root / path
        if src.is_file():
            dest = backup / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        if code == "??" or "A" in code:
            if "A" in code:
                git(root, "rm", "-q", "--cached", "-f", "--", path)
            if src.is_file():
                src.unlink()
            moved.append(path)
        else:
            res = git(root, "restore", "--source=HEAD", "--staged", "--worktree", "--", path)
            (restored if res.returncode == 0 else skipped).append(path)
    for d in sorted((root / folder).rglob("*"), reverse=True) if (root / folder).is_dir() else []:
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    extra_left = [] if include_extra else [p for t in phase.get("extra_writable", []) for _, p in (dirty(root, t) or [])]
    # Stop tagging calls with the abandoned attempt: its markers go, so the next
    # `tool_usage.py start` begins a new run.
    active = root / LOG_REL.parent / "active"
    for marker in active.glob("*.json") if active.is_dir() else []:
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("phase") == phase_id and data.get("story") in (story, None):
                marker.unlink()
        except (OSError, ValueError):
            continue
    append(root / JOURNAL_REL, {"ts": now(), "event": "abandoned", "story": story, "phase": phase_id,
                                "backup": backup.relative_to(root).as_posix() if moved or restored else ""})
    return {"backup": backup.relative_to(root).as_posix() if (moved or restored) else "",
            "removed": moved, "restored": restored, "skipped": skipped, "extra_uncommitted": extra_left}


# --- the Q&A report ----------------------------------------------------------------

def _md(text: str) -> str:
    return str(text).replace("\r", "").strip()


def _round_md(r: dict) -> list[str]:
    when = f" ({_time(r['asked_at'])} UTC)"
    lines = [f"#### Round {r['round']}" + (f": {r['area']}" if r["area"] else "") + when, ""]
    for q in r["questions"]:
        lines.append(f"**{q['id']}. {_md(q['header'])}.** {_md(q['question'])}")
        if q.get("options"):
            lines.append("- Options: " + " · ".join(_md(o["label"]) for o in q["options"]))
        lines.append(f"- **Answer:** {_md(q['answer']) or '(not answered)'}"
                     + (f" ({q['result']})" if q["result"] not in ("answered", "unanswered") else ""))
        if q["notes"]:
            lines.append(f"- Notes: {_md(q['notes'])}")
        lines.append("")
    return lines


def _decision_md(rounds: list[dict]) -> list[str]:
    lines = []
    for r in rounds:
        a = r["asked"]
        for q in a.get("questions") or []:
            answer, notes = answer_for(r, q)
            lines.append(f"- {_time(a['ts'])} UTC, {a.get('kind', 'clarify')}: **{_md(q['question'])}** "
                         f"→ {_md(answer) or '(not answered)'}" + (f" (notes: {_md(notes)})" if notes else ""))
    return lines


def build_qa_section(entries: list[dict], info: dict) -> tuple[str, dict]:
    """Markdown for one version of a phase: its attempts, rounds, gate decisions and change requests."""
    attempts, current = [], []
    for e in entries:
        if e.get("event") == "abandoned":
            attempts.append((current, e))
            current = []
        else:
            current.append(e)
    rounds = rounds_of(current)
    clarify = numbered(rounds)
    others = [r for r in rounds if r["asked"].get("kind", "clarify") != "clarify"]
    notes = [e for e in current if e.get("event") == "note"]
    qs = [q for r in clarify for q in r["questions"]]
    counts = {k: sum(1 for q in qs if q["result"] == k)
              for k in ("answered", "decided for me", "skipped", "unanswered")}
    meta = {"version": info["version"], "status": info["status"], "rounds": len(clarify),
            "questions": len(qs), **{k.replace(" ", "_"): v for k, v in counts.items()},
            "change_requests": len([n for n in notes if n.get("kind") == "change-request"]),
            "superseded_attempts": len(attempts)}

    if info["status"].lower() == "approved":
        heading = f"## Version {info['version']}: approved on {info.get('approved_on', '')} by {info.get('approved_by', '')}"
    else:
        heading = f"## Version {info['version']}: {info['status']}, not approved yet"
    lines = [f"<!-- qa: {json.dumps(meta, ensure_ascii=False)} -->", heading, ""]
    breakdown = ", ".join(f"{v} {k}" for k, v in counts.items() if v) or "none"
    lines += _table(["", ""], [
        ["Clarifying questions", f"{len(clarify)} round(s), {len(qs)} question(s): {breakdown}"],
        ["Other decisions", f"{sum(len(r['asked'].get('questions') or []) for r in others)} (approval gate and pipeline choices)"],
        ["Change requests", meta["change_requests"]],
        ["Superseded attempts", f"{len(attempts)} (started over)" if attempts else "none"],
    ])
    lines += ["", "### Clarifying questions", ""]
    if clarify:
        for r in clarify:
            lines += _round_md(r)
    else:
        lines += ["None recorded.", ""]
    lines += ["### Approval gate and other decisions", ""]
    lines += (_decision_md(others) or ["None recorded."]) + [""]
    lines += ["### Change requests", ""]
    reqs = [n for n in notes if n.get("kind") == "change-request"]
    lines += ([f"{i}. {_md(n.get('text', ''))} ({_time(n['ts'])} UTC)" for i, n in enumerate(reqs, 1)]
              or ["None."]) + [""]
    if attempts:
        lines += ["### Superseded attempts", ""]
        for i, (old, event) in enumerate(attempts, 1):
            old_rounds = numbered(rounds_of(old))
            n_q = sum(len(r["questions"]) for r in old_rounds)
            lines += [f"<details><summary>Attempt {i}, started over on {_time(event['ts'])} UTC: "
                      f"{len(old_rounds)} round(s), {n_q} question(s)</summary>", ""]
            for r in old_rounds:
                lines += _round_md(r)
            lines += _decision_md([r for r in rounds_of(old) if r["asked"].get("kind", "clarify") != "clarify"])
            lines += ["", "</details>", ""]
    lines += ["<!-- end qa -->", ""]
    return "\n".join(lines), meta


def make_qa_report(root: Path, story: str, phase_id: str, version: str | None = None) -> list[Path]:
    config = load_pipeline(root)
    phase = find_phase(config, phase_id)
    doc = root / document_path(config, story, phase)
    fm = front_matter(doc.read_text(encoding="utf-8", errors="replace")) if doc.is_file() else {}
    version = version or fm.get("version") or "?"
    tool_entries = read_log(root / LOG_REL)
    journal = read_journal(root / JOURNAL_REL)
    runs = phase_runs(tool_entries + journal, story, phase_id)
    approved = approvals(tool_entries, story, phase_id)
    match = [i for i, e in enumerate(approved) if e.get("version") == version]
    end_i = match[-1] if match else None
    end = _parse_ts(approved[end_i]["ts"]) if end_i is not None else None
    prior = approved[end_i - 1] if end_i else (approved[-1] if end_i is None and approved else None)
    begin = _parse_ts(prior["ts"]) if prior else None
    entries = between([e for e in journal if belongs(e, story, phase_id, runs)], begin, end)
    if end_i is not None:
        e = approved[end_i]
        info = {"version": version, "status": "Approved", "approved_by": e.get("approved_by", ""),
                "approved_on": e.get("approved_on", "")}
    else:
        info = {"version": version, "status": fm.get("status") or "Draft",
                "approved_by": fm.get("approved_by", ""), "approved_on": fm.get("approved_on", "")}
    section, _ = build_qa_section(entries, info)

    path = root / qa_report_path(config, story, phase)
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    sections = [m.group(0) for m in QA_SECTION.finditer(old)]
    versions = [json.loads(QA_SECTION.match(s).group("meta")).get("version") for s in sections]
    if version in versions:
        sections[versions.index(version)] = section
    else:
        sections.insert(0, section)
    head = [
        "---", f"story_id: {story}", f"phase: {phase['id']}",
        f"document: {_yaml_str(phase['folder'] + '/' + phase['document'])}",
        'source: "phase journal (capture_qa.py hook)"', 'generated_by: "python scripts/phase_state.py qa-report"',
        "---", "",
        f"# Questions and answers: {story}, phase {phase['number']} ({phase['id']})", "",
        "Every question put to the user in this phase and the answer given, recorded by the "
        "capture_qa.py hook as it happened; don't edit it by hand. Newest version first.", "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(head) + "\n" + "\n".join(s.rstrip("\n") + "\n" for s in sections),
                    encoding="utf-8", newline="\n")
    return [path, write_overview(root, config, story)]


# --- command line ------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, text in (("status", "where the phase is"), ("resume-brief", "RESUME block for a new agent"),
                       ("note", "record a change request"), ("abandon", "start the phase over"),
                       ("qa-report", "write the phase's Q&A report")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--story", required=True)
        s.add_argument("--phase", required=True)
        if name == "status":
            s.add_argument("--json", action="store_true")
        if name == "note":
            s.add_argument("--kind", default="change-request", choices=["change-request"])
            s.add_argument("--text", required=True)
        if name == "abandon":
            s.add_argument("--include-extra", action="store_true",
                           help="also set aside uncommitted changes in the phase's extra_writable paths")
        if name == "qa-report":
            s.add_argument("--version", help="default: the document's current version")
    args = parser.parse_args(argv)
    root = args.root
    for stream in (sys.stdout, sys.stderr):  # answers may hold any character; a cp1252 console can't
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if args.cmd == "status":
            p = phase_progress(root, args.story, args.phase)
            print(json.dumps(p, indent=2, ensure_ascii=False) if args.json else f"{args.story} {args.phase}: {describe(p)}")
        elif args.cmd == "resume-brief":
            sys.stdout.write(resume_brief(phase_progress(root, args.story, args.phase)))
        elif args.cmd == "note":
            find_phase(load_pipeline(root), args.phase)
            append(root / JOURNAL_REL, {"ts": now(), "event": "note", "kind": args.kind,
                                        "story": args.story, "phase": args.phase, "text": args.text})
            print(f"recorded {args.kind} for {args.story}, phase {args.phase}")
        elif args.cmd == "abandon":
            print(json.dumps(abandon(root, args.story, args.phase, args.include_extra), indent=2))
        else:
            for path in make_qa_report(root, args.story, args.phase, args.version):
                print(path.resolve().relative_to(root.resolve()).as_posix())
    except (PipelineConfigError, LookupError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
