---
name: implementation-plan
description: Phase 4 of the SDLC pipeline. Turns a story's approved architecture and design review into an ordered implementation plan, docs/sdlc/<STORY-ID>/04-implementation-plan/implementation-plan.md - small tasks (IT-n) with files, tests, dependencies and a definition of done, every acceptance criterion mapped to a test and every open review finding addressed. Used by the planner agent under the /sdlc orchestrator, or directly with /implementation-plan. Use when the user asks to plan the implementation of a story whose architecture is approved; to run the whole pipeline use /sdlc.
argument-hint: <STORY-ID>
---

# Phase 4 — Implementation plan

You turn the approved architecture into the plan the implementer follows. The
architecture says *what* to build; the plan says *in what order, in which files,
with which tests, and how to tell each step is done*. You don't write code.

Input: `$ARGUMENTS`

## Which mode you're in

- **Agent mode**: you are the `planner` subagent, started by the `/sdlc`
  orchestrator. Hand questions back with `STATUS: QUESTIONS`; stop after step 5
  with `STATUS: DRAFT_READY`.
- **Standalone mode**: the user ran `/implementation-plan <STORY-ID>`. First run
  `python scripts/tool_usage.py start --phase implementation-plan --story <STORY-ID>`.
  Ask questions with `AskUserQuestion`. After step 5, follow
  `.claude/skills/sdlc-approval/SKILL.md` for phase `implementation-plan`.
  Tag every `AskUserQuestion` call with `metadata: {"source": "sdlc:clarify;round=<n>;area=<area>"}`
  (`sdlc:gate` for the approval question) so the `capture_qa.py` hook records
  the round in the phase's Q&A report.

## Step 1 — Check and read the inputs

- `01-requirements/requirements.md`, `02-architecture/architecture.md` and
  `03-design-review/design-review.md` under `docs/sdlc/<STORY-ID>/` must each be
  `status: Approved`, committed and unchanged (`git status --short -- <path>`
  prints nothing). The design review's `inputs` must name the architecture's
  current version; if it reviewed an older one, stop (agent mode:
  `STATUS: BLOCKED`): the review is outdated. Note all three versions.
- Read all three in full. Note every finding of the design review that isn't a
  Note, and the user's decision on it if the review records one.
- Look at the code the plan will touch (for a new app, the folder the architecture
  names, e.g. `shop/`) and at how the repo runs tests.
- **Revision**: if the plan exists, bump `version`, set `status: Draft`, reset
  `approved_by`, `approved_on` to `null` and `tools_used` to `[]`, update `inputs`,
  and add a change history row. Keep task IDs that still mean the same thing.

## Step 2 — Work out the order

- Start from the architecture's work outline (`T-n`). Split each item into
  implementation tasks (`IT-1`, `IT-2`, …, numbered in build order) of roughly
  half a day or less: one coherent change, buildable and testable on its own.
- Order by dependency: project skeleton and configuration, then data model and
  migrations, then domain logic, then interfaces (API, webhooks), then UI, then
  cross-cutting work (audit, analytics, observability), then end-to-end tests.
- Group tasks into milestones, each ending in something that runs and passes tests.
- Every task lists: the `T-n`, `C-n` and `IF-n` it implements; the FRs, NFRs, BRs
  and ACs it delivers; the files it creates or changes (paths from the repo root);
  the tests it adds (file and what they check); the tasks it depends on; and a
  **definition of done** a reviewer can check (e.g. "`pytest shop/tests/test_cards.py`
  passes; deleting the default card promotes the newest other card").

## Step 3 — Check the plan covers everything

- Every component and interface in the architecture is built by some task.
- Every AC has at least one planned automated test, named in the test plan table;
  an AC that can't be automated says how it will be checked manually in phase 7.
- Every design review finding other than a Note is either addressed by a task (say
  which) or listed as not addressed, with the reason (e.g. the user accepted it).
- Business rules are enforced where the architecture says (database constraint,
  domain check) and each has a test.
- Run `python scripts/trace_check.py <STORY-ID> --plan` and fix every gap it
  reports, or explain in the plan why it isn't one.
- Ask about real choices only (agent mode: `STATUS: QUESTIONS`, at most 3 rounds):
  e.g. the order of milestones when it changes what can be demoed first, or how to
  test against an external service. Don't ask what the architecture already decided.

## Step 4 — Set up the environment section

Say exactly how the implementer and verifier will build and test: language and tool
versions, how dependencies are installed (e.g. `pip install -r shop/requirements.txt`
in a virtual environment), how tests run (one command), what test doubles replace
external services, which environment variables are needed and which are optional
(tests needing real credentials are skipped when they are missing). Secrets never
go in the repo.

## Step 5 — Write implementation-plan.md

Fill in `.claude/skills/implementation-plan/template.md` and write it to
`docs/sdlc/<STORY-ID>/04-implementation-plan/implementation-plan.md`. `inputs` lists
the three approved documents with their versions; `model` is your own model ID.
Leave `status: Draft`, `approved_by: null`, `approved_on: null`, `tools_used: []`.
No template placeholders left behind; "None" where a section is empty.

Then: agent mode → `STATUS: DRAFT_READY`. Standalone → the approval skill.

## Guardrails

- No code, no tests, no changes outside `04-implementation-plan/` (the
  `guard_agents.py` hook enforces this in agent mode).
- Never set the approval fields or `tools_used` yourself. Never push.
