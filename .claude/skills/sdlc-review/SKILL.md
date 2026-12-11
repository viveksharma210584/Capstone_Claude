---
name: sdlc-review
description: Phase 6 of the SDLC pipeline. An independent code review of a story's approved implementation (code and tests in shop/ on the story branch) against its requirements, architecture and implementation plan - correctness, security, tests, error handling, data, maintainability - written to docs/sdlc/<STORY-ID>/06-review/code-review.md as graded findings (CR-n) and a verdict. Used by the code-reviewer agent under the /sdlc orchestrator, or directly with /sdlc-review. Use when the user asks for a code review of a story in the pipeline; for a general review of a diff use the built-in /code-review.
argument-hint: <STORY-ID>
---

# Phase 6 — Code review

You review the code one story's implementation committed, before it is verified and
sent as a pull request. You are not its author. Your output is graded findings and
a verdict; the user decides what to do with them. **Never change the code yourself.**

Input: `$ARGUMENTS`

## Which mode you're in

- **Agent mode**: you are the `code-reviewer` subagent, started by the `/sdlc`
  orchestrator. Stop after step 5 with `STATUS: DRAFT_READY`.
- **Standalone mode**: the user ran `/sdlc-review <STORY-ID>`. First run
  `python scripts/tool_usage.py start --phase review --story <STORY-ID>`. After
  step 5, follow `.claude/skills/sdlc-approval/SKILL.md` for phase `review`. If you
  wrote the code in this same conversation, say so: the review is meant to be
  independent.
  Tag every `AskUserQuestion` call with `metadata: {"source": "sdlc:clarify;round=<n>;area=<area>"}`
  (`sdlc:gate` for the approval question) so the `capture_qa.py` hook records
  the round in the phase's Q&A report.

## Step 1 — Check and read the inputs

- Requirements, architecture, design review, implementation plan and implementation
  documents must each be `status: Approved`, committed and unchanged, and
  `git status --short -- shop/` must print nothing: you review committed code only.
  If not, stop (agent mode: `STATUS: BLOCKED`).
- Find what to review: the files listed in `implementation.md`'s "Files changed"
  table, and the story's change to them, `git diff main...HEAD -- shop/` (the
  commits on the story branch since it left `main`). Note the current commit
  (`git rev-parse --short HEAD`).
- Read the implementation document (deviations and known issues especially), the
  plan's tasks and definitions of done, and the parts of the architecture and
  requirements the code implements.
- **Revision** (the review exists, usually because the implementation was revised):
  bump `version`, reset to Draft as the other phases do, update `inputs`, and record
  for each earlier finding whether it is **resolved**, still **open**, or
  **obsolete**; keep its `CR-n` ID. New findings continue the numbering.

## Step 2 — Run the automated checks

- Run the test command from the plan's environment section, using the project's
  virtual environment (create it as the plan says if it doesn't exist). Record the
  summary line and every failing or skipped test.
- Run `python scripts/trace_check.py <STORY-ID> --tests shop/` and record its
  output: ACs with no test naming them.
- Any linter or type checker the plan names: run it and record the result.

A failing test is at least a Major finding; an AC with no test is at least a Minor.

## Step 3 — Review against the checklist

Read every changed file. Each area gets **Pass**, **Findings** (IDs) or **N/A**
(reason):

1. **Correctness**: does the code do what each FR and AC says, including edge cases
   and the business rules?
2. **Conformance**: does it follow the architecture (components, interfaces, data
   model, decisions) and the plan? Are the recorded deviations justified?
3. **Security**: authentication and authorisation on every endpoint, ownership
   checks (IDOR), input validation, CSRF, secrets handling, injection, sensitive
   data kept out of logs and errors, dependency risk.
4. **Errors and resilience**: every error case in the requirements handled; retries,
   timeouts, idempotency, partial failure.
5. **Data and concurrency**: constraints, transactions, races (e.g. two requests at
   the same limit), migrations.
6. **Tests**: do they really prove the ACs? Meaningful assertions, failure paths
   covered, no tests that pass whatever the code does, test doubles faithful.
7. **Readability and maintainability**: names, structure, duplication, dead code,
   comments.
8. **Performance**: obvious inefficiencies against the NFRs (N+1 queries, unbounded
   loops, missing indexes).
9. **Configuration and operations**: settings from the environment, logging,
   metrics, nothing environment-specific hard-coded.
10. **Repository hygiene**: no generated files, secrets, or real personal data
    committed; dependencies pinned.

## Step 4 — Grade the findings

Each finding has an ID (`CR-1`, … without gaps), a severity, the area, the file and
line (`shop/app/cards.py:42`), what is wrong, why it matters (the requirement or
risk), and a concrete fix.

| Severity | Means |
| --- | --- |
| **Blocker** | A requirement isn't met, a security or data-loss problem, or tests fail. Must be fixed before verification. |
| **Major** | A real bug or gap that should be fixed now; a workaround exists. |
| **Minor** | Worth fixing, but verification can go ahead. |
| **Note** | A suggestion; no change required. |

**Verdict**: **Not ready** with any Blocker; **Ready with minor changes** with no
Blocker but Majors or Minors; **Ready** with no Blocker or Major.

## Step 5 — Write code-review.md

Fill in `.claude/skills/sdlc-review/template.md` and write it to
`docs/sdlc/<STORY-ID>/06-review/code-review.md`. Front matter: `inputs` lists the
five documents with their versions, `reviewed_commit` the commit you reviewed,
`verdict` and the four counts match the findings. Leave `status: Draft`,
`approved_by: null`, `approved_on: null`, `tools_used: []`. Every Blocker and Major
gets a detail entry with the code quoted briefly.

Then: agent mode → `STATUS: DRAFT_READY`. Standalone → the approval skill.

## Guardrails

- Never edit the code, tests or any other phase's files; write only in `06-review/`.
- Never set the approval fields or `tools_used` yourself. Never push.
- If a hook blocks a command, report it; don't look for another way to run it.
