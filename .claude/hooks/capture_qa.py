#!/usr/bin/env python3
"""Pre/PostToolUse hook on AskUserQuestion: record every question and answer.

Every question the pipeline puts to the user, and the answer, is appended to
.claude/logs/phase-journal.jsonl, tagged with the story, phase and run of the phase
this conversation is running (the same tags as the tool-usage log, see
log_tool_use.py). scripts/phase_state.py reads the journal to

  * write the phase's Q&A record, docs/sdlc/<ID>/reports/<phase folder>-qa.md, at
    the approval gate, and
  * resume an interrupted phase without asking the answered questions again.

PreToolUse records the round as shown (`asked`); PostToolUse records the answers
(`answered`), matched by tool_use_id. A round that was asked but never answered
was interrupted, and is asked again on resume.

The orchestrator says what a question round is in AskUserQuestion's
`metadata.source`, which the user doesn't see:

  sdlc:clarify;round=2;area=Persistence   a phase agent's questions
  sdlc:gate                               the approval question
  sdlc:control                            start / resume / reopen / merge questions

Without it, a round with the header "Approval" counts as the gate and any other as
clarification. The hook never blocks anything; on any error it exits 0 silently.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from log_tool_use import phase_tags  # noqa: E402

JOURNAL_REL = Path(".claude") / "logs" / "phase-journal.jsonl"
KINDS = {"clarify", "gate", "control", "changes"}
MAX_RAW = 4000


def parse_source(source: str) -> dict:
    """`sdlc:clarify;round=2;area=Persistence` -> {"kind": "clarify", "round": 2, "area": "Persistence"}."""
    out: dict = {}
    if not isinstance(source, str) or not source.startswith("sdlc:"):
        return out
    head, *pairs = source[len("sdlc:"):].split(";")
    if head.strip() in KINDS:
        out["kind"] = head.strip()
    for pair in pairs:
        key, _, value = pair.partition("=")
        key, value = key.strip(), value.strip()
        if key == "round" and value.isdigit():
            out["round"] = int(value)
        elif key == "area" and value:
            out["area"] = value[:200]
    return out


def questions_of(tool_input: dict) -> list[dict]:
    out = []
    for q in tool_input.get("questions") or []:
        if not isinstance(q, dict):
            continue
        out.append({
            "header": q.get("header", ""),
            "question": q.get("question", ""),
            "multiSelect": bool(q.get("multiSelect")),
            "options": [
                {"label": o.get("label", ""), "description": o.get("description", "")}
                for o in q.get("options") or [] if isinstance(o, dict)
            ],
        })
    return out


def _as_obj(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def extract_answers(payload: dict) -> dict:
    """The answers of an AskUserQuestion call, from its PostToolUse payload.

    Looks for an `answers` mapping (question text -> answer) in tool_response, then
    in tool_input. If there is none, keeps the response text as `raw`, so nothing
    the user said is lost even if the payload's shape changes.
    """
    for src in (_as_obj(payload.get("tool_response")), payload.get("tool_input") or {}):
        if isinstance(src, dict) and isinstance(src.get("answers"), dict) and src["answers"]:
            notes = {}
            for question, ann in (src.get("annotations") or {}).items():
                if isinstance(ann, dict) and ann.get("notes"):
                    notes[question] = ann["notes"]
            return {"answers": {str(k): str(v) for k, v in src["answers"].items()}, "notes": notes}
    raw = payload.get("tool_response")
    if not isinstance(raw, str):
        raw = json.dumps(raw, ensure_ascii=False, default=str)
    return {"answers": {}, "raw": raw[:MAX_RAW]}


def entry_for(payload: dict, root: Path) -> dict | None:
    if payload.get("tool_name") != "AskUserQuestion":
        return None
    event = payload.get("hook_event_name", "")
    session = payload.get("session_id", "")
    tool_input = payload.get("tool_input") or {}
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "session": session,
        "tool_use_id": payload.get("tool_use_id", ""),
    }
    entry.update(phase_tags(root, session))
    if event == "PreToolUse":
        questions = questions_of(tool_input)
        meta = parse_source((tool_input.get("metadata") or {}).get("source", ""))
        if "kind" not in meta:
            meta["kind"] = "gate" if any(q["header"].strip().lower() == "approval" for q in questions) else "clarify"
        entry.update(event="asked", questions=questions, **meta)
    elif event == "PostToolUse":
        entry.update(event="answered", **extract_answers(payload))
    else:
        return None
    return entry


def project_root(payload: dict) -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        root = project_root(payload)
        entry = entry_for(payload, root)
        if entry:
            path = root / JOURNAL_REL
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # never get in the way of the question
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
