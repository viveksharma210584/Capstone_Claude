#!/usr/bin/env python3
"""Show where a story is in the SDLC pipeline.

For each phase in .claude/sdlc-pipeline.json it reports whether the phase can run
(its agent exists in .claude/agents/), and the status and version of its document
from the front matter, and its tool-usage report if there is one. It also names
the next phase to run.

A phase whose document was built on an earlier version of another phase's document
(its `inputs` say "architecture.md v1.1" but architecture is now v1.2) is
**outdated**: it counts as not done, so it becomes the next phase again. A review
phase's `verdict` is shown next to its status.

A phase that was started but stopped before it was approved and committed is
**interrupted** (see scripts/phase_state.py): it shows what was saved (answered
question rounds, a draft, an approval not yet committed) and is the next phase, so
the orchestrator can offer to continue it rather than start it over.

Usage:
  python scripts/sdlc_status.py SHOP-151          # table for people
  python scripts/sdlc_status.py SHOP-151 --json   # for the /sdlc orchestrator
  python scripts/sdlc_status.py --list            # stories that have a folder
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdlc_lib import (  # noqa: E402
    REPO, PipelineConfigError, document_path, front_matter, front_matter_list, load_pipeline,
    parse_input, report_path,
)
from phase_state import JOURNAL_REL, describe, phase_progress, read_journal  # noqa: E402
from tool_usage import LOG_REL, read_log  # noqa: E402

STORY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def outdated_inputs(text: str, versions: dict[str, str]) -> list[str]:
    """Inputs recorded in a document whose source now has another version."""
    stale = []
    for item in front_matter_list(text, "inputs"):
        parsed = parse_input(item)
        if parsed and parsed[0] in versions and versions[parsed[0]] != parsed[1]:
            stale.append(f"{parsed[0]} v{parsed[1]} is now v{versions[parsed[0]] or '?'}")
    return stale


def story_status(story: str, root: Path = REPO) -> dict:
    config = load_pipeline(root)
    phases = []
    next_phase = None
    versions: dict[str, str] = {}  # "02-architecture/architecture.md" -> its current version
    tool_entries, journal = read_log(root / LOG_REL), read_journal(root / JOURNAL_REL)
    for p in config["phases"]:
        rel = document_path(config, story, p)
        path = root / rel
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        fm = front_matter(text)
        status = fm.get("status") or ("missing front matter" if path.is_file() else "not started")
        outdated = outdated_inputs(text, versions)
        if path.is_file():
            versions[f"{p['folder']}/{p['document']}"] = fm.get("version", "")
        entry = {
            "id": p["id"],
            "number": p["number"],
            "document": rel,
            "agent": p["agent"],
            "runnable": (root / ".claude" / "agents" / f"{p['agent']}.md").is_file(),
            "status": status,
            "version": fm.get("version", ""),
            "approved_by": fm.get("approved_by", ""),
            "approved_on": fm.get("approved_on", ""),
            "report": report_path(config, story, p) if (root / report_path(config, story, p)).is_file() else "",
            "verdict": fm.get("verdict", ""),
            "outdated": outdated,  # non-empty: built on an older version of an earlier phase
        }
        progress = phase_progress(root, story, p["id"], config=config,
                                  tool_entries=tool_entries, journal=journal)
        entry["progress"] = progress["state"]  # not-started | approved | interrupted:<where>
        entry["progress_detail"] = describe(progress) if progress["state"].startswith("interrupted") else ""
        phases.append(entry)
        interrupted = progress["state"].startswith("interrupted")
        if interrupted and not path.is_file():
            entry["status"] = "in progress (no document yet)"
        if next_phase is None and (status.lower() != "approved" or outdated or interrupted):
            next_phase = entry["id"]
    return {
        "story": story,
        "branch": f"{config['branch_prefix']}{story}",
        "phases": phases,
        "next_phase": next_phase,  # None when every phase is approved
    }


def list_stories(root: Path = REPO) -> list[str]:
    docs = root / load_pipeline(root)["docs_root"]
    return sorted(d.name for d in docs.iterdir() if d.is_dir()) if docs.is_dir() else []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("story", nargs="?", help="story ID, e.g. SHOP-151")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--list", action="store_true", help="list stories")
    args = parser.parse_args(argv)
    try:
        if args.list:
            stories = list_stories()
            print(json.dumps(stories) if args.json else "\n".join(stories) or "(no stories yet)")
            return 0
        if not args.story or not STORY_ID.match(args.story):
            parser.error("give a story ID such as SHOP-151 (letters, digits, . _ -)")
        result = story_status(args.story)
    except PipelineConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    print(f"Story {result['story']}  (branch {result['branch']})")
    for p in result["phases"]:
        runnable = "" if p["runnable"] else "  [agent not built yet]"
        version = f" v{p['version']}" if p["version"] else ""
        approved = f" by {p['approved_by']} on {p['approved_on']}" if p["status"].lower() == "approved" else ""
        verdict = f", verdict: {p['verdict']}" if p["verdict"] else ""
        report = f"  (tool usage: {p['report']})" if p["report"] else ""
        print(f"  {p['number']}. {p['id']:<20} {p['status']}{version}{approved}{verdict}{runnable}{report}")
        if p["progress_detail"]:
            print(f"     {'':<20} {p['progress_detail']}")
        for why in p["outdated"]:
            print(f"     {'':<20} OUTDATED: {why}; run this phase again")
    print(f"Next phase: {result['next_phase'] or 'none, all phases approved'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
