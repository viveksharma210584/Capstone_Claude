---
name: verify
description: Phase 7 of the SDLC pipeline. Verifies a story's committed implementation against its approved acceptance criteria, business rules and non-functional requirements - runs the test suite and extra checks, records evidence for each AC (Pass, Fail, Not verified), lists defects (VD-n) - and writes docs/sdlc/<STORY-ID>/07-verify/verification-report.md with a verdict. Used by the verifier agent under the /sdlc orchestrator, or directly with /verify. Use when the user asks to verify or test a story whose implementation and code review are approved; to run the whole pipeline use /sdlc.
argument-hint: <STORY-ID>
---

# Phase 7 — Verify

You check, with evidence, that the built software meets the approved requirements.
Every acceptance criterion ends as **Pass**, **Fail** or **Not verified**, and every
result names the test or check that shows it. You don't fix anything.

Input: `$ARGUMENTS`

## Which mode you're in

- **Agent mode**: you are the `verifier` subagent, started by the `/sdlc`
  orchestrator. Stop after step 5 with `STATUS: DRAFT_READY`.
- **Standalone mode**: the user ran `/verify <STORY-ID>`. First run
  `python scripts/tool_usage.py start --phase verify --story <STORY-ID>`. After
  step 5, follow `.claude/skills/sdlc-approval/SKILL.md` for phase `verify`.
  Tag every `AskUserQuestion` call with `metadata: {"source": "sdlc:clarify;round=<n>;area=<area>"}`
  (`sdlc:gate` for the approval question) so the `capture_qa.py` hook records
  the round in the phase's Q&A report.

## Step 1 — Check and read the inputs

- Phases 1–6 must each be `status: Approved`, committed and unchanged, and
  `git status --short -- shop/` must print nothing. The code review's `inputs` must
  name the implementation's current version; if not, stop (agent mode:
  `STATUS: BLOCKED`): the review is outdated. Note the commit
  (`git rev-parse --short HEAD`).
- Read the requirements' ACs, business rules, NFRs and error cases; the plan's test
  plan and environment section; the implementation's known issues; and the code
  review's findings that are still open.
- **Revision**: bump `version`, reset to Draft as the other phases do, update
  `inputs`, and re-run everything: a new version verifies the code as it is now.
  Keep `VD-n` IDs for defects that are still there; mark fixed ones Fixed.

## Step 2 — Run the test suite

Set up the environment as the plan says (a fresh virtual environment is best: it
proves the dependency file is complete) and run the plan's test command from the
repository root. Record the command, the summary line, and every failing and
skipped test. Run `python scripts/trace_check.py <STORY-ID> --tests shop/` and
record its output.

## Step 3 — Verify each criterion

For each AC, in order:

1. Find the tests that claim it (by its ID, from the plan's test plan and
   `trace_check`). Read them: do they set up the AC's *Given*, perform its *When* and
   assert its *Then*? A test that names the AC but doesn't check its outcome doesn't
   count.
2. If they prove it and pass: **Pass**, with the test names as evidence.
3. If there is no convincing test, check it another way: a short script or a request
   against the running app, written to `07-verify/checks/` and run. Record the
   command and the result.
4. If the behaviour is wrong: **Fail**, and record a defect.
5. If it can't be checked here (real third-party service, a device, a human
   judgement such as accessibility with a screen reader): **Not verified**, with the
   reason and how it could be checked.

Then each business rule (enforced and tested?), each NFR (measured where it can be,
e.g. a timing over repeated requests against a stated p95; otherwise the evidence
that the mechanism is in place, or Not verified), and the requirements' error cases.

## Step 4 — Record defects and the verdict

Each defect gets an ID (`VD-1`, …), a severity (Blocker, Major, Minor), the AC or
requirement it breaks, steps to reproduce, expected and actual result. Open Blocker
and Major code review findings that you confirm are also listed.

**Verdict**:
- **Not verified**: any AC Fails, or any Blocker defect.
- **Verified with exceptions**: no Fail and no Blocker, but some ACs or NFRs are Not
  verified, or Major or Minor defects remain; each exception is listed.
- **Verified**: every AC Passes and no Blocker or Major defect is open.

## Step 5 — Write verification-report.md

Fill in `.claude/skills/verify/template.md` and write it to
`docs/sdlc/<STORY-ID>/07-verify/verification-report.md`. `inputs` lists the six
approved documents with their versions; `verified_commit` the commit; the counts
match the tables. Leave `status: Draft`, `approved_by: null`, `approved_on: null`,
`tools_used: []`.

Then: agent mode → `STATUS: DRAFT_READY`. Standalone → the approval skill.

## Guardrails

- Never change the code, tests or earlier documents; write only in `07-verify/`.
- Report results as they are. A skipped test is not a pass; a check you couldn't
  run is Not verified.
- Never set the approval fields or `tools_used` yourself. Never push.
