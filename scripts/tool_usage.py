#!/usr/bin/env python3
"""Tool usage of SDLC pipeline phases, from .claude/logs/tool-usage.jsonl.

The log is written by the .claude/hooks/log_tool_use.py hook. Lines logged while a
phase runs are tagged with its story, phase and run, so a phase can span several
conversations and still be counted as one. A phase:

  1. runs  `start --phase <id> [--story <ID>]`  when it starts or resumes (again
     with --story once the story ID is known);
  2. at the approval gate, runs  `summary --story <ID> --phase <id>`  and pastes
     the YAML it prints into its document's front matter (`tools_used`);
  3. after the approval is recorded in the document, runs
     `finish --story <ID> --phase <id>`: it marks the approval in the log, stops
     tagging, and writes the phase's report under docs/sdlc/<ID>/reports/.

`report --story <ID> --phase <id> [--version V]` writes a report again without
finishing anything. Each approved version of a phase counts the calls logged since
the previous approval of that phase. Calls a guard hook blocked are listed in the
report but not counted in `tools_used`, because they never ran.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdlc_lib import (  # noqa: E402
    REPO,
    PipelineConfigError,
    document_path,
    find_phase,
    front_matter,
    load_pipeline,
    qa_report_path,
    report_path,
    reports_dir,
)

LOG_REL = Path(".claude") / "logs" / "tool-usage.jsonl"
MAIN = "orchestrator"  # calls made in the main conversation rather than by a subagent
SKIP_TOOLS = {"SubagentHandback"}
FILE_TOOLS = ("Write", "Edit", "NotebookEdit")
MAX_TARGETS = 5
MAX_TIMELINE = 300
QA_META = re.compile(r"<!-- qa: (\{.*?\}) -->")
SECTION = re.compile(r"<!-- report: (?P<meta>\{.*?\}) -->\n.*?<!-- end report -->\n?", re.DOTALL)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --- reading the log ---------------------------------------------------------------

def read_log(log: Path) -> list[dict]:
    """Every readable line of the log, in the order it was written."""
    if not log.is_file():
        return []
    entries = []
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
            if isinstance(entry, dict) and "ts" in entry:
                _parse_ts(entry["ts"])
                entries.append(entry)
        except ValueError:
            continue
    return entries


def phase_window(entries: list[dict], story: str, phase: str, version: str | None = None):
    """Calls of one version of a phase, and the approval event that closed it.

    The window starts after the phase's previous approval event and ends at the
    approval event of `version`, or at the end of the log if there is none (the
    phase is still running). Returns (calls, event or None).
    """
    runs = {e["run"] for e in entries if e.get("run") and e.get("story") == story and e.get("phase") == phase}
    approvals = [
        i for i, e in enumerate(entries)
        if e.get("event") == "approved" and e.get("story") == story and e.get("phase") == phase
    ]
    matching = [i for i in approvals if version is not None and entries[i].get("version") == version]
    end = matching[-1] if matching else len(entries)
    earlier = [i for i in approvals if i < end]
    begin = earlier[-1] + 1 if earlier else 0
    calls = [
        e for e in entries[begin:end]
        if e.get("tool") and e.get("tool") not in SKIP_TOOLS
        and e.get("phase") == phase and e.get("run") in runs
    ]
    return calls, (entries[end] if matching else None)


def who(entry: dict) -> str:
    return entry.get("agent_type") or MAIN


# --- tools_used YAML ---------------------------------------------------------------

def summarise(entries: list[dict]) -> "OrderedDict[tuple[str, str], dict]":
    """Count the calls that ran, per (who, tool); `who` is the subagent type or MAIN."""
    tools: "OrderedDict[tuple[str, str], dict]" = OrderedDict()
    for e in entries:
        if e.get("blocked") or e.get("tool") in SKIP_TOOLS:
            continue
        t = tools.setdefault((who(e), e["tool"]), {"calls": 0, "targets": []})
        t["calls"] += 1
        target = (e.get("target") or "").strip()
        if target and target not in t["targets"]:
            t["targets"].append(target)
    return tools


def _yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid YAML string


def _used_for(targets: list[str]) -> str:
    shown = targets[:MAX_TARGETS]
    more = len(targets) - len(shown)
    return ", ".join(shown) + (f" (+{more} more)" if more else "")


def to_yaml(tools: "OrderedDict[tuple[str, str], dict]", source: str = "tool-usage log") -> str:
    lines = [f"tools_used_source: {_yaml_str(source)}"]
    if not tools:
        return "\n".join(lines + ["tools_used: []"]) + "\n"
    lines.append("tools_used:")
    for (by, name), info in tools.items():
        lines.append(f"  - by: {by}")
        lines.append(f"    tool: {name}")
        lines.append(f"    calls: {info['calls']}")
        if info["targets"]:
            lines.append(f"    used_for: {_yaml_str(_used_for(info['targets']))}")
    return "\n".join(lines) + "\n"


# --- the Markdown report -----------------------------------------------------------

def _cell(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ") or "—"


def _time(ts: str) -> str:
    return _parse_ts(ts).strftime("%Y-%m-%d %H:%M:%S")


def _elapsed(seconds: float) -> str:
    seconds = int(seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h} h {m:02d} m" if h else f"{m} m {s:02d} s"


def _table(header: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return out


def build_section(calls: list[dict], info: dict) -> tuple[str, dict]:
    """Markdown section for one version of a phase, and its metadata."""
    ran = [e for e in calls if not e.get("blocked")]
    blocked = [e for e in calls if e.get("blocked")]
    start, end = _parse_ts(calls[0]["ts"]), _parse_ts(calls[-1]["ts"])
    questions = [e for e in ran if e["tool"] == "AskUserQuestion"]
    n_questions = sum(int(m.group(1)) for e in questions if (m := re.match(r"(\d+)", e.get("target", ""))))
    agents = Counter(who(e) for e in ran)
    meta = {
        "version": info["version"],
        "status": info["status"],
        "approved_by": info.get("approved_by") or "",
        "approved_on": info.get("approved_on") or "",
        "calls": len(ran),
        "blocked": len(blocked),
        "conversations": len({e.get("session") for e in calls}),
        "elapsed": _elapsed((end - start).total_seconds()),
        "agents": dict(agents),
    }

    if info["status"].lower() == "approved":
        heading = f"## Version {info['version']}: approved on {meta['approved_on']} by {meta['approved_by']}"
    else:
        heading = f"## Version {info['version']}: {info['status']}, not approved yet"
    lines = [f"<!-- report: {json.dumps(meta, ensure_ascii=False)} -->", heading, ""]
    lines += _table(["", ""], [
        ["Time span (UTC)", f"{_time(calls[0]['ts'])} to {_time(calls[-1]['ts'])} ({meta['elapsed']})"],
        ["Conversations", meta["conversations"]],
        ["Tool calls", f"{meta['calls']}" + (f" (+{meta['blocked']} blocked)" if blocked else "")],
        ["Questions to the user", f"{len(questions)} round(s), {n_questions} question(s)"],
    ])

    lines += ["", "### Calls by agent", ""]
    per_agent = {a: Counter(e["tool"] for e in ran if who(e) == a) for a in agents}
    lines += _table(["Agent", "Calls", "Tools"], [
        [a, n, ", ".join(f"{t} {c}" for t, c in per_agent[a].most_common())]
        for a, n in agents.most_common()
    ])

    lines += ["", "### Calls by tool", ""]
    lines += _table(["Agent", "Tool", "Calls", "Used for"], [
        [by, tool, d["calls"], _used_for(d["targets"])] for (by, tool), d in summarise(calls).items()
    ])

    written: "OrderedDict[str, Counter]" = OrderedDict()
    for e in ran:
        if e["tool"] in FILE_TOOLS and e.get("target"):
            written.setdefault(e["target"], Counter())[(who(e), e["tool"])] += 1
    lines += ["", "### Files written", ""]
    if written:
        lines += _table(["File", "By"], [
            [f, ", ".join(f"{a} {t} {n}" for (a, t), n in c.items())] for f, c in written.items()
        ])
    else:
        lines.append("None.")

    lines += ["", "### Blocked by guardrails", ""]
    if blocked:
        lines += _table(["Time (UTC)", "Agent", "Tool", "Target", "Reason"], [
            [_time(e["ts"]), who(e), e["tool"], e.get("target", ""), e["blocked"]] for e in blocked
        ])
    else:
        lines.append("None.")

    shown = calls[:MAX_TIMELINE]
    lines += ["", "### Timeline", "", f"<details><summary>{len(calls)} call(s)</summary>", ""]
    lines += _table(["Time (UTC)", "Agent", "Tool", "Target"], [
        [_time(e["ts"]), who(e), e["tool"] + (" (blocked)" if e.get("blocked") else ""), e.get("target", "")]
        for e in shown
    ])
    if len(calls) > len(shown):
        lines += ["", f"(first {len(shown)} of {len(calls)} shown)"]
    lines += ["", "</details>", "<!-- end report -->", ""]
    return "\n".join(lines), meta


def write_phase_report(root: Path, config: dict, story: str, phase: dict, section: str, version: str) -> Path:
    """Replace that version's section in the phase's report, or put it first if it's new."""
    path = root / report_path(config, story, phase)
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    sections = [m.group(0) for m in SECTION.finditer(old)]
    versions = [json.loads(SECTION.match(s).group("meta")).get("version") for s in sections]
    if version in versions:
        sections[versions.index(version)] = section
    else:
        sections.insert(0, section)
    head = [
        "---",
        f"story_id: {story}",
        f"phase: {phase['id']}",
        f"document: {_yaml_str(phase['folder'] + '/' + phase['document'])}",
        'source: "tool-usage log"',
        'generated_by: "python scripts/tool_usage.py"',
        "---",
        "",
        f"# Tool usage: {story}, phase {phase['number']} ({phase['id']})",
        "",
        "Generated from the tool-usage log when the phase is approved; don't edit it by hand.",
        "Newest version first. Each version counts the calls made since the previous approval.",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(s.rstrip("\n") + "\n" for s in sections)
    path.write_text("\n".join(head) + "\n" + body, encoding="utf-8", newline="\n")
    return path


def write_overview(root: Path, config: dict, story: str) -> Path:
    """reports/README.md: the newest version of every phase that has a report."""
    rows = []
    for p in config["phases"]:
        path = root / report_path(config, story, p)
        m = SECTION.search(path.read_text(encoding="utf-8")) if path.is_file() else None
        if not m:
            continue
        meta = json.loads(m.group("meta"))
        approved = f"{meta['approved_on']} by {meta['approved_by']}" if meta["status"].lower() == "approved" else ""
        qa_path = root / qa_report_path(config, story, p)
        qa = QA_META.search(qa_path.read_text(encoding="utf-8")) if qa_path.is_file() else None
        qa_cell = (f"{json.loads(qa.group(1)).get('questions', 0)} in "
                   f"{json.loads(qa.group(1)).get('rounds', 0)} round(s), [{qa_path.name}]({qa_path.name})") if qa else ""
        rows.append([
            f"{p['number']}. {p['id']}", meta["version"], meta["status"], approved, meta["calls"],
            meta["blocked"], ", ".join(f"{a} {n}" for a, n in meta["agents"].items()),
            meta["elapsed"], f"[{path.name}]({path.name})", qa_cell,
        ])
    lines = [
        f"# Tool-usage reports: {story}",
        "",
        "One report per phase, generated from the tool-usage log at each approval, and "
        "one questions-and-answers record per phase. This table shows the newest version of each phase.",
        "",
    ]
    lines += _table(["Phase", "Version", "Status", "Approved", "Tool calls", "Blocked", "By agent",
                     "Time span", "Report", "Questions"], rows)
    path = root / reports_dir(config, story) / "README.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def make_report(root: Path, log: Path, story: str, phase_id: str, version: str | None = None) -> list[Path]:
    config = load_pipeline(root)
    phase = find_phase(config, phase_id)
    doc = root / document_path(config, story, phase)
    fields = front_matter(doc.read_text(encoding="utf-8", errors="replace")) if doc.is_file() else {}
    version = version or fields.get("version") or "?"
    calls, event = phase_window(read_log(log), story, phase_id, version)
    if not calls:
        raise LookupError(f"no tool calls logged for {story}, phase {phase_id}, version {version}")
    if event:
        info = {"version": version, "status": "Approved",
                "approved_by": event.get("approved_by"), "approved_on": event.get("approved_on")}
    else:
        info = {"version": version, "status": fields.get("status") or "Draft",
                "approved_by": fields.get("approved_by"), "approved_on": fields.get("approved_on")}
    section, _ = build_section(calls, info)
    return [write_phase_report(root, config, story, phase, section, version), write_overview(root, config, story)]


# --- commands ----------------------------------------------------------------------

def active_dir(log: Path) -> Path:
    return log.parent / "active"


def cmd_start(root: Path, log: Path, phase_id: str, story: str | None) -> str:
    find_phase(load_pipeline(root), phase_id)  # fail early on a typo
    run = uuid.uuid4().hex[:12]
    marker = {"run": run, "phase": phase_id, "started": now()}
    if story:
        marker["story"] = story
    active_dir(log).mkdir(parents=True, exist_ok=True)
    (active_dir(log) / f"pending-{run}.json").write_text(json.dumps(marker), encoding="utf-8")
    return f"tagging tool calls of this conversation with phase '{phase_id}'" + (f", story {story}" if story else "")


def cmd_finish(root: Path, log: Path, story: str, phase_id: str) -> list[Path]:
    config = load_pipeline(root)
    doc = root / document_path(config, story, find_phase(config, phase_id))
    fields = front_matter(doc.read_text(encoding="utf-8", errors="replace")) if doc.is_file() else {}
    if fields.get("status", "").lower() != "approved":
        raise LookupError(f"{doc.relative_to(root).as_posix()} is not Approved; record the approval first")
    if not phase_window(read_log(log), story, phase_id)[0]:
        raise LookupError(f"no tool calls logged for {story}, phase {phase_id}")
    event = {"ts": now(), "event": "approved", "story": story, "phase": phase_id,
             "version": fields.get("version", "?"), "approved_by": fields.get("approved_by", ""),
             "approved_on": fields.get("approved_on", "")}
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")
    # Stop tagging: remove this phase's markers, in this and any other conversation.
    for marker in active_dir(log).glob("*.json") if active_dir(log).is_dir() else []:
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("phase") == phase_id and data.get("story") in (story, None):
                marker.unlink()
        except (OSError, ValueError):
            continue
    return make_report(root, log, story, phase_id, event["version"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO, help=argparse.SUPPRESS)
    parser.add_argument("--log", type=Path, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="tag this conversation's tool calls with a phase")
    s.add_argument("--phase", required=True)
    s.add_argument("--story")
    for name, text in (("summary", "print the tools_used YAML for front matter"),
                       ("finish", "mark the approval in the log and write the phase report"),
                       ("report", "write a phase report again")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--story", required=True)
        s.add_argument("--phase", required=True)
        if name == "report":
            s.add_argument("--version", help="default: the document's current version")
    args = parser.parse_args(argv)
    log = args.log or args.root / LOG_REL

    try:
        if args.cmd == "start":
            print(cmd_start(args.root, log, args.phase, args.story))
        elif args.cmd == "summary":
            find_phase(load_pipeline(args.root), args.phase)
            calls, _ = phase_window(read_log(log), args.story, args.phase)
            if not summarise(calls):
                raise LookupError(
                    f"no tool calls logged for {args.story}, phase {args.phase}. Was "
                    "`tool_usage.py start` run with this phase and story, and is the "
                    "log_tool_use.py hook registered in .claude/settings.json?"
                )
            sys.stdout.write(to_yaml(summarise(calls)))
        else:
            if args.cmd == "finish":
                paths = cmd_finish(args.root, log, args.story, args.phase)
            else:
                paths = make_report(args.root, log, args.story, args.phase, args.version)
            for p in paths:
                print(p.resolve().relative_to(args.root.resolve()).as_posix())
    except (PipelineConfigError, LookupError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
