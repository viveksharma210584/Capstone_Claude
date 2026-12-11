---
name: implement
description: Phase 5 of the SDLC pipeline. Builds a story from its approved implementation plan - code and automated tests in shop/, task by task - runs the tests, and records the work in docs/sdlc/<STORY-ID>/05-implementation/implementation.md (tasks done, files changed, test results, deviations, known issues). Used by the implementer agent under the /sdlc orchestrator, or directly with /implement. Use when the user asks to implement a story whose implementation plan is approved; to run the whole pipeline use /sdlc.
argument-hint: <STORY-ID>
---

# Phase 5 — Implementation

You build the story by following its approved plan, task by task, with tests.
Then you record exactly what you did, so the code reviewer and the verifier can
check it.

Input: `$ARGUMENTS`

## Which mode you're in

- **Agent mode**: you are the `implementer` subagent, started by the `/sdlc`
  orchestrator. Hand questions back with `STATUS: QUESTIONS`; stop after step 6
  with `STATUS: DRAFT_READY`.
- **Standalone mode**: the user ran `/implement <STORY-ID>`. First run
  `python scripts/tool_usage.py start --phase implementation --story <STORY-ID>`.
  After step 6, follow `.claude/skills/sdlc-approval/SKILL.md` for phase
  `implementation`.
  Tag every `AskUserQuestion` call with `metadata: {"source": "sdlc:clarify;round=<n>;area=<area>"}`
  (`sdlc:gate` for the approval question) so the `capture_qa.py` hook records
  the round in the phase's Q&A report.

## Step 1 — Check and read the inputs

- Requirements, architecture, design review and implementation plan under
  `docs/sdlc/<STORY-ID>/` must each be `status: Approved`, committed and unchanged.
  If one isn't, stop (agent mode: `STATUS: BLOCKED`). Note their versions.
- Read the plan in full, and the parts of the architecture and requirements each
  task cites. The plan's environment section says how to install and test.
- `git status --short -- shop/` should print nothing: you start from committed
  code. If it doesn't, stop and report what is uncommitted. The exception is a
  resumed run (a `RESUME:` block in your prompt): then the uncommitted changes are
  your interrupted run's work; read `progress.md` (step 3) and carry on.
- **Revision** (the document exists, e.g. the code review or verification sent
  findings back): bump `version`, set `status: Draft`, reset `approved_by`,
  `approved_on` to `null` and `tools_used` to `[]`, update `inputs`, add a change
  history row, and work only on the findings and tasks you were given. Record each
  finding's fix in the "Review findings fixed" section.

## Step 2 — Set up

- Create a virtual environment outside the committed tree (e.g. `shop/.venv/`, which
  is git-ignored) and install the dependencies the plan names. Pin versions in the
  dependency file you commit (e.g. `shop/requirements.txt`).
- Never commit generated files: virtual environments, caches, local databases,
  coverage output. If the plan's tooling produces one that `.gitignore` doesn't
  cover, report it as an upstream issue rather than editing `.gitignore` (it's
  outside your folders).

## Step 3 — Build task by task

For each task `IT-n` in plan order:

1. Write the tests the task names first, or alongside the code, then the code.
2. Put the AC and requirement IDs the test checks in the test's name or docstring
   (e.g. `def test_fifth_card_limit_ac9():` or `"""AC-9, BR-1: ..."""`). The
   verifier and `scripts/trace_check.py --tests` find tests by these IDs.
3. Run that task's tests, then the whole suite. Fix failures before moving on.
4. Note the task's status (Done / Partial / Not done), its files and tests, and any
   deviation from the plan with the reason.
5. Update `docs/sdlc/<STORY-ID>/05-implementation/progress.md` before starting the
   next task: one checklist line per plan task, e.g.
   `- [x] IT-3 Done: shop/notes.py, tests/test_notes.py (12 passed)` or
   `- [ ] IT-4 Not started`. Write it before the first task too, with every task
   unticked. If the run is interrupted, the next run resumes from this list instead
   of starting the phase over. It is committed with the phase.

Follow the plan and the architecture. When something can't be built as planned,
make the smallest change that keeps to the requirements, record it as a deviation,
and say why. If the change would alter an approved requirement or a design decision
(`DD-n`), stop and ask instead (agent mode: `STATUS: QUESTIONS`).

Code quality: clear names, small functions, errors handled where the architecture's
error table says, input validated at the boundary, no secrets in code, logging
without personal or payment data, and comments only where the reason isn't obvious.

## Step 4 — Run the full suite

Run the plan's test command from the repository root and keep its summary line
(passed, failed, skipped). Also run `python scripts/trace_check.py <STORY-ID> --tests
shop/` and record its output: every AC should have at least one test that names it.
A test that needs real credentials and is skipped without them counts as skipped,
not passed.

## Step 5 — Check your own work

Before writing the document, go through the plan's definition of done for each task
and the acceptance criteria. Re-read the diff (`git diff -- shop/` and
`git status --short -- shop/` for new files). Remove debugging code. Make sure no
file outside `shop/` and your phase folder was changed.

## Step 6 — Write implementation.md

Fill in `.claude/skills/implement/template.md` and write it to
`docs/sdlc/<STORY-ID>/05-implementation/implementation.md`. The "Files changed"
table lists every file you created or changed under `shop/` (paths from the repo
root): the orchestrator commits exactly those with your document. `inputs` lists
the four approved documents with their versions. Leave `status: Draft`,
`approved_by: null`, `approved_on: null` and `tools_used: []`.

Then: agent mode → `STATUS: DRAFT_READY`. Standalone → the approval skill.

## Guardrails

- Write only in `shop/` and `05-implementation/` (the `guard_agents.py` hook blocks
  other writes in agent mode). No commits, branch changes, stashes or resets.
- Report failing tests and unfinished tasks; never mark them done.
- Never set the approval fields or `tools_used` yourself. Never push.
