---
name: pull-request
description: Phase 8 of the SDLC pipeline. Writes the single pull request for a story from its seven approved phases - title, description, what changed, how it was verified, open items and a reviewer guide - in docs/sdlc/<STORY-ID>/08-pull-request/pull-request.md. After the user approves it, the approval gate pushes the story branch and opens the pull request into main. Used by the pr-author agent under the /sdlc orchestrator, or directly with /pull-request. Use when a story's phases 1-7 are approved and the user wants its pull request; to run the whole pipeline use /sdlc.
argument-hint: <STORY-ID>
---

# Phase 8 — Pull request

A story has one pull request, from `sdlc/<STORY-ID>` into `main`, carrying all of its
phases: documents, code, tests and tool-usage reports. You write its text. Pushing
the branch and opening the pull request happen **only after the user approves** that
text, at the approval gate.

Input: `$ARGUMENTS`

## Which mode you're in

- **Agent mode**: you are the `pr-author` subagent, started by the `/sdlc`
  orchestrator. Stop after step 4 with `STATUS: DRAFT_READY`. You never push.
- **Standalone mode**: the user ran `/pull-request <STORY-ID>`. First run
  `python scripts/tool_usage.py start --phase pull-request --story <STORY-ID>`. After
  step 4, follow `.claude/skills/sdlc-approval/SKILL.md` for phase `pull-request`,
  which pushes and opens the pull request once the user approves.
  Tag every `AskUserQuestion` call with `metadata: {"source": "sdlc:clarify;round=<n>;area=<area>"}`
  (`sdlc:gate` for the approval question) so the `capture_qa.py` hook records
  the round in the phase's Q&A report.

## Step 1 — Check the inputs

- You must be on `sdlc/<STORY-ID>` (`git branch --show-current`), with nothing
  uncommitted (`git status --short` prints nothing).
- Phases 1–7 must each be `status: Approved`, committed, and not outdated
  (`python scripts/sdlc_status.py <STORY-ID>` shows no `OUTDATED` line). If not, stop
  (agent mode: `STATUS: BLOCKED`) and say which phase.
- Note each phase's version, and for reviews and verification their verdicts.

## Step 2 — Gather what changed

- Commits: `git log --oneline main..HEAD`.
- Files: `git diff --stat main...HEAD`, split into documents (`docs/sdlc/<STORY-ID>/`)
  and code (`shop/` and anything else).
- From the documents: the story's goal (requirements summary), the main design
  decisions (architecture), the review verdicts and any open findings, the tasks
  done and deviations (implementation), and the verification verdict with any AC
  Not verified or Failed.

## Step 3 — Write the pull request

- **Title**: `<STORY-ID>: <story title>`, at most 72 characters.
- **Description** (GitHub Markdown; this exact text becomes the pull request body):
  1. *Summary*: 2–4 bullets, what the story delivers for the user.
  2. *What changed*: the main components and files, in a few bullets.
  3. *How it was verified*: test command and result, AC results, verification
     verdict.
  4. *Pipeline record*: a table of the eight phases with document path, version,
     approver and date, and the review and verification verdicts; phase 8 is
     "this pull request".
  5. *Open items*: open review findings, ACs or NFRs Not verified, open questions,
     known issues; "None" if there are none. Never leave one out.
  6. *Reviewer guide*: where to start reading, and what deserves the closest look.
  7. The last line: `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- Nothing in it that the documents and the code don't support. No secrets, no
  personal data.

## Step 4 — Write pull-request.md

Fill in `.claude/skills/pull-request/template.md` and write it to
`docs/sdlc/<STORY-ID>/08-pull-request/pull-request.md`. The pull request title goes
in the front matter's `pr_title`, and the description goes **between** the
`<!-- pr-body -->` and `<!-- /pr-body -->` markers: the gate copies exactly that text
into the pull request. `inputs` lists the seven approved documents with their
versions. Leave `status: Draft`, `approved_by: null`, `approved_on: null`,
`tools_used: []`.

Then: agent mode → `STATUS: DRAFT_READY`. Standalone → the approval skill.

## Guardrails

- Never push or open a pull request yourself; in agent mode the hooks block it, and
  the gate does it only after the user's approval.
- Write only in `08-pull-request/`. Never set the approval fields or `tools_used`.
