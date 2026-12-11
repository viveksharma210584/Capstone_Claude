"""Tests for scripts/phase_state.py: interrupted phases, resume briefs, start over and Q&A reports."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from phase_state import abandon, describe, make_qa_report, phase_progress, resume_brief  # noqa: E402
from sdlc_status import story_status  # noqa: E402

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
DOC = "docs/sdlc/SHOP-1/02-architecture/architecture.md"


def q(text, header="H"):
    return {"header": header, "question": text, "multiSelect": False,
            "options": [{"label": "Yes (Recommended)", "description": ""}, {"label": "No", "description": ""}]}


class PhaseStateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / ".claude" / "agents").mkdir(parents=True)
        shutil.copy(REPO / ".claude" / "sdlc-pipeline.json", self.root / ".claude")
        self.logs = self.root / ".claude" / "logs"
        self.logs.mkdir()
        self.minute = 0

    def tearDown(self):
        self._tmp.cleanup()

    # -- helpers --
    def ts(self):
        self.minute += 1
        return (T0 + timedelta(minutes=self.minute)).isoformat(timespec="seconds")

    def put(self, name, **entry):
        entry = {"ts": self.ts(), **entry}
        with (self.logs / name).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        return entry

    def call(self, tool="Agent", phase="architecture", run="r1"):
        return self.put("tool-usage.jsonl", session="s1", tool=tool, story="SHOP-1", phase=phase, run=run)

    def ask(self, questions, kind="clarify", tid=None, phase="architecture", run="r1", **meta):
        tid = tid or f"t{self.minute}"
        self.put("phase-journal.jsonl", event="asked", session="s1", tool_use_id=tid, story="SHOP-1",
                 phase=phase, run=run, kind=kind, questions=questions, **meta)
        return tid

    def answer(self, tid, answers, phase="architecture", run="r1"):
        self.put("phase-journal.jsonl", event="answered", session="s1", tool_use_id=tid, story="SHOP-1",
                 phase=phase, run=run, answers=answers)

    def write_doc(self, status="Draft", version="1.0", rel=DOC):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\nstatus: {status}\nversion: "{version}"\n---\nbody\n', encoding="utf-8")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def git_repo(self):
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        (self.root / ".gitignore").write_text(".claude/logs/\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "init")

    def progress(self, phase="architecture"):
        return phase_progress(self.root, "SHOP-1", phase, at=T0 + timedelta(hours=2))

    # -- states --
    def test_not_started(self):
        self.assertEqual(self.progress()["state"], "not-started")

    def test_started_with_nothing_saved(self):
        self.call()
        self.assertEqual(self.progress()["state"], "interrupted:started")

    def test_answered_rounds_are_kept_and_numbered(self):
        self.call()
        t1 = self.ask([q("Cache?"), q("Queue?")], round=1, area="Infra")
        self.answer(t1, {"Cache?": "Yes (Recommended)", "Queue?": "decide for me"})
        p = self.progress()
        self.assertEqual(p["state"], "interrupted:questions")
        self.assertEqual([x["id"] for x in p["answered"]], ["Q1", "Q2"])
        self.assertEqual(p["answered"][1]["result"], "decided for me")
        self.assertEqual((p["next_question"], p["next_round"]), ("Q3", 2))
        brief = resume_brief(p)
        self.assertIn('"answer": "Yes (Recommended)"', brief)
        self.assertIn("NEXT_QUESTION: Q3", brief)
        self.assertIn("DRAFT: none", brief)

    def test_unanswered_round_is_pending(self):
        self.call()
        t1 = self.ask([q("Cache?")])
        self.answer(t1, {"Cache?": "No"})
        self.ask([q("Queue?"), q("Retry?")], round=2, area="Errors")
        p = self.progress()
        self.assertEqual(p["state"], "interrupted:pending-round")
        self.assertEqual(p["pending_round"]["round"], 2)
        self.assertEqual([x["id"] for x in p["pending_round"]["questions"]], ["Q2", "Q3"])
        self.assertEqual(len(p["answered"]), 1)
        self.assertIn("round 2 not answered", describe(p))
        # Resumed: the round is asked again and answered; it keeps Q2-Q3.
        t3 = self.ask([q("Queue?"), q("Retry?")], round=2, area="Errors", run="r2")
        self.answer(t3, {"Queue?": "No", "Retry?": "Yes (Recommended)"}, run="r2")
        p = self.progress()
        self.assertEqual(p["state"], "interrupted:questions")
        self.assertEqual([x["id"] for x in p["answered"]], ["Q1", "Q2", "Q3"])
        self.assertEqual((p["next_question"], p["next_round"]), ("Q4", 3))

    def test_draft_then_change_request(self):
        self.call()
        self.write_doc("Draft", "1.0")
        self.assertEqual(self.progress()["state"], "interrupted:draft")
        g = self.ask([q("Approve?", "Approval")], kind="gate")
        self.answer(g, {"Approve?": "Request changes"})
        self.put("phase-journal.jsonl", event="note", kind="change-request", story="SHOP-1",
                 phase="architecture", text="Add a retry policy")
        p = self.progress()
        self.assertEqual(p["state"], "interrupted:changes")
        self.assertEqual(p["change_requests"], ["Add a retry policy"])
        self.assertIn("PENDING_CHANGES: - Add a retry policy", resume_brief(p))
        self.assertIn(f"DRAFT: {DOC} v1.0", resume_brief(p))
        # The revised draft goes back to the gate: the request is no longer pending.
        self.ask([q("Approve?", "Approval")], kind="gate")
        self.assertEqual(self.progress()["state"], "interrupted:draft")

    def test_change_request_in_the_same_second_as_the_gate_is_pending(self):
        self.call()
        self.write_doc("Draft", "1.0")
        g = self.ask([q("Approve?", "Approval")], kind="gate")
        self.answer(g, {"Approve?": "Request changes"})
        self.minute -= 2  # the note is logged in the gate question's second
        self.put("phase-journal.jsonl", event="note", kind="change-request", story="SHOP-1",
                 phase="architecture", text="Rename C-2")
        self.assertEqual(self.progress()["change_requests"], ["Rename C-2"])

    def test_approved_and_committed_is_done_but_uncommitted_approval_is_interrupted(self):
        self.git_repo()
        self.call()
        self.write_doc("Approved", "1.0")
        p = self.progress()
        self.assertEqual((p["state"], p["gate_step"]), ("interrupted:gate", "finish"))
        self.put("tool-usage.jsonl", event="approved", story="SHOP-1", phase="architecture", version="1.0")
        self.assertEqual(self.progress()["gate_step"], "commit")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "approve")
        self.assertEqual(self.progress()["state"], "approved")
        # A revision started after the approval, then interrupted:
        self.call(run="r2")
        self.assertEqual(self.progress()["state"], "interrupted:started")

    def test_other_phase_and_story_are_ignored(self):
        self.call(phase="requirements")
        self.put("tool-usage.jsonl", session="s1", tool="Bash", story="OTHER-9", phase="architecture", run="r9")
        self.assertEqual(self.progress()["state"], "not-started")

    def test_calls_before_the_story_id_was_known_count_through_their_run(self):
        self.put("phase-journal.jsonl", event="asked", session="s1", tool_use_id="a", phase="requirements",
                 run="rq", kind="clarify", questions=[q("Who?")])
        self.put("phase-journal.jsonl", event="answered", session="s1", tool_use_id="a", phase="requirements",
                 run="rq", answers={"Who?": "Admins"})
        self.call(phase="requirements", run="rq")  # tagged with the story once it was known
        p = self.progress("requirements")
        self.assertEqual(p["answered"][0]["answer"], "Admins")

    # -- start over --
    def test_abandon_sets_aside_the_attempt(self):
        self.git_repo()
        self.write_doc("Approved", "1.0")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "v1.0")
        # A revision: the document is edited and a new file is added, then interrupted.
        self.call()
        t1 = self.ask([q("Cache?")])
        self.answer(t1, {"Cache?": "Yes (Recommended)"})
        self.write_doc("Draft", "1.1")
        (self.root / DOC).with_name("diagram.md").write_text("new")
        (self.root / "shop").mkdir()
        (self.root / "shop" / "x.py").write_text("x")
        (self.logs / "active").mkdir()
        (self.logs / "active" / "s1.json").write_text(json.dumps({"phase": "architecture", "story": "SHOP-1"}))

        result = abandon(self.root, "SHOP-1", "architecture")
        self.assertEqual(result["removed"], ["docs/sdlc/SHOP-1/02-architecture/diagram.md"])
        self.assertEqual(result["restored"], [DOC])
        backup = self.root / result["backup"]
        self.assertEqual((backup / DOC).read_text(encoding="utf-8").count('version: "1.1"'), 1)
        self.assertTrue((backup / "docs/sdlc/SHOP-1/02-architecture/diagram.md").is_file())
        self.assertIn('version: "1.0"', (self.root / DOC).read_text(encoding="utf-8"))
        self.assertFalse((self.logs / "active" / "s1.json").exists())
        self.assertTrue((self.root / "shop" / "x.py").exists())  # not this phase's: untouched
        p = self.progress()
        self.assertEqual((p["state"], p["answered"], p["superseded_attempts"]), ("approved", [], 1))

    def test_abandon_include_extra(self):
        self.git_repo()
        (self.root / "shop").mkdir()
        (self.root / "shop" / "x.py").write_text("x")
        res = abandon(self.root, "SHOP-1", "implementation")
        self.assertEqual(res["extra_uncommitted"], ["shop/x.py"])
        self.assertTrue((self.root / "shop" / "x.py").exists())
        res = abandon(self.root, "SHOP-1", "implementation", include_extra=True)
        self.assertEqual(res["removed"], ["shop/x.py"])
        self.assertTrue((self.root / res["backup"] / "shop" / "x.py").is_file())

    # -- the Q&A report --
    def test_qa_report(self):
        self.call()
        t0 = self.ask([q("Old?")])
        self.answer(t0, {"Old?": "No"})
        self.put("phase-journal.jsonl", event="abandoned", story="SHOP-1", phase="architecture")
        t1 = self.ask([q("Cache?"), q("Queue?")], round=1, area="Infra")
        self.answer(t1, {"Cache?": "Yes (Recommended)", "Queue?": "skip"})
        g = self.ask([q("Approve architecture.md?", "Approval")], kind="gate")
        self.answer(g, {"Approve architecture.md?": "Approve and commit"})
        self.write_doc("Approved", "1.0")
        self.put("tool-usage.jsonl", event="approved", story="SHOP-1", phase="architecture", version="1.0",
                 approved_by="Pat", approved_on="2026-12-11")
        qa, overview = make_qa_report(self.root, "SHOP-1", "architecture")
        text = qa.read_text(encoding="utf-8")
        self.assertEqual(qa.name, "02-architecture-qa.md")
        self.assertIn("## Version 1.0: approved on 2026-12-11 by Pat", text)
        self.assertIn("#### Round 1: Infra", text)
        self.assertIn("**Q1. H.** Cache?", text)
        self.assertIn("- **Answer:** Yes (Recommended)", text)
        self.assertIn("- **Answer:** skip (skipped)", text)
        self.assertIn("→ Approve and commit", text)
        self.assertIn("Attempt 1, started over", text)
        self.assertIn("Old?", text)
        # A revision adds a section on top and keeps the old one.
        t2 = self.ask([q("Retry?")])
        self.answer(t2, {"Retry?": "Yes (Recommended)"})
        self.write_doc("Draft", "1.1")
        make_qa_report(self.root, "SHOP-1", "architecture")
        text = qa.read_text(encoding="utf-8")
        self.assertLess(text.index("## Version 1.1: Draft"), text.index("## Version 1.0"))
        self.assertEqual(text.count("Cache?"), 1)  # v1.0's questions aren't repeated in v1.1
        # The overview shows the Q&A column once the phase has a tool-usage report.
        self.assertTrue(overview.name == "README.md")

    # -- sdlc_status --
    def test_status_shows_an_interrupted_phase_as_next(self):
        (self.root / ".claude" / "agents" / "architect.md").write_text("x")
        self.write_doc("Approved", "1.0", "docs/sdlc/SHOP-1/01-requirements/requirements.md")
        self.call()
        t1 = self.ask([q("Cache?")])
        self.answer(t1, {"Cache?": "No"})
        result = story_status("SHOP-1", self.root)
        arch = result["phases"][1]
        self.assertEqual(result["next_phase"], "architecture")
        self.assertEqual(arch["progress"], "interrupted:questions")
        self.assertEqual(arch["status"], "in progress (no document yet)")
        self.assertIn("1 round(s) answered", arch["progress_detail"])
        self.assertEqual(result["phases"][2]["progress"], "not-started")


if __name__ == "__main__":
    unittest.main()
