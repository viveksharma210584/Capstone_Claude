"""Tests for the capture_qa.py hook (questions and answers into the phase journal)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / ".claude" / "hooks" / "capture_qa.py"
TOOL_USAGE = REPO / "scripts" / "tool_usage.py"
sys.path.insert(0, str(HOOK.parent))

from capture_qa import extract_answers, parse_source  # noqa: E402

QUESTIONS = [{"header": "Storage", "question": "Where are results kept?", "multiSelect": False,
              "options": [{"label": "SQLite (Recommended)", "description": "file based"},
                          {"label": "Memory", "description": "lost on restart"}]}]


class ParseTests(unittest.TestCase):
    def test_source(self):
        self.assertEqual(parse_source("sdlc:clarify;round=2;area=Persistence: storage"),
                         {"kind": "clarify", "round": 2, "area": "Persistence: storage"})
        self.assertEqual(parse_source("sdlc:gate"), {"kind": "gate"})
        self.assertEqual(parse_source("remember"), {})
        self.assertEqual(parse_source(None), {})

    def test_answers_from_response_input_or_raw(self):
        got = extract_answers({"tool_response": {"answers": {"Q?": "A"}, "annotations": {"Q?": {"notes": "n"}}}})
        self.assertEqual(got, {"answers": {"Q?": "A"}, "notes": {"Q?": "n"}})
        got = extract_answers({"tool_response": json.dumps({"answers": {"Q?": "A"}})})
        self.assertEqual(got["answers"], {"Q?": "A"})
        got = extract_answers({"tool_response": "", "tool_input": {"answers": {"Q?": "B"}}})
        self.assertEqual(got["answers"], {"Q?": "B"})
        got = extract_answers({"tool_response": 'User answered: "Q?"="C"'})
        self.assertEqual(got["answers"], {})
        self.assertIn('"C"', got["raw"])  # an unknown shape is kept, not lost


class HookTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / ".claude").mkdir()
        shutil.copy(REPO / ".claude" / "sdlc-pipeline.json", self.root / ".claude")
        self.journal = self.root / ".claude" / "logs" / "phase-journal.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def run_hook(self, payload):
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        res = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), text=True,
                             capture_output=True, env=env)
        self.assertEqual(res.returncode, 0)

    def lines(self):
        return [json.loads(x) for x in self.journal.read_text(encoding="utf-8").splitlines()]

    def test_asked_and_answered_are_tagged_with_the_phase(self):
        subprocess.run([sys.executable, str(TOOL_USAGE), "--root", str(self.root), "start",
                        "--phase", "architecture", "--story", "SHOP-1"], check=True, capture_output=True)
        base = {"session_id": "s1", "tool_name": "AskUserQuestion", "tool_use_id": "t1"}
        tool_input = {"questions": QUESTIONS, "metadata": {"source": "sdlc:clarify;round=1;area=Storage"}}
        self.run_hook({**base, "hook_event_name": "PreToolUse", "tool_input": tool_input})
        self.run_hook({**base, "hook_event_name": "PostToolUse", "tool_input": tool_input,
                       "tool_response": {"answers": {"Where are results kept?": "SQLite (Recommended)"}}})
        asked, answered = self.lines()
        self.assertEqual((asked["event"], asked["kind"], asked["round"], asked["area"]),
                         ("asked", "clarify", 1, "Storage"))
        self.assertEqual((asked["story"], asked["phase"]), ("SHOP-1", "architecture"))
        self.assertEqual(asked["questions"][0]["options"][0]["label"], "SQLite (Recommended)")
        self.assertEqual(answered["event"], "answered")
        self.assertEqual(answered["run"], asked["run"])
        self.assertEqual(answered["answers"], {"Where are results kept?": "SQLite (Recommended)"})

    def test_approval_header_means_gate_and_other_tools_are_ignored(self):
        q = [{"header": "Approval", "question": "Approve?", "options": []}]
        self.run_hook({"session_id": "s", "tool_name": "AskUserQuestion", "hook_event_name": "PreToolUse",
                       "tool_input": {"questions": q}})
        self.run_hook({"session_id": "s", "tool_name": "Bash", "hook_event_name": "PreToolUse",
                       "tool_input": {"command": "ls"}})
        self.run_hook({"garbage": True})
        (only,) = self.lines()
        self.assertEqual(only["kind"], "gate")


if __name__ == "__main__":
    unittest.main()
