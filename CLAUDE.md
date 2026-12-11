# SDLC agentic pipeline

This repository is an agentic software delivery pipeline built on Claude Code. A
user story moves through phases, from requirements to pull request. An orchestrator
runs one phase at a time, each phase's agent does the work, and a human approves
every phase before anything is committed.

## Architecture

```
.claude/
├── sdlc-pipeline.json         # the phases: order, folder, document, agent, skill
├── agents/                    # one subagent per phase (role, allowed tools, skills)
│   ├── requirements-analyst.md
│   ├── architect.md
│   ├── design-reviewer.md
│   ├── planner.md
│   ├── implementer.md
│   ├── code-reviewer.md
│   ├── verifier.md
│   └── pr-author.md
├── skills/                    # flat and shared; agents list the skills they use
│   ├── sdlc/                  # /sdlc: the orchestrator (main conversation)
│   ├── sdlc-approval/         # shared approval gate + commit, used for every phase
│   ├── requirements/          # phase 1 method (agent mode or /requirements)
│   ├── architecture/          # phase 2 method (agent mode or /architecture <STORY-ID>)
│   ├── design-review/         # phase 3 method (agent mode or /design-review <STORY-ID>)
│   ├── implementation-plan/   # phase 4 method (or /implementation-plan <STORY-ID>)
│   ├── implement/             # phase 5 method (or /implement <STORY-ID>)
│   ├── sdlc-review/           # phase 6 method (or /sdlc-review <STORY-ID>)
│   ├── verify/                # phase 7 method (or /verify <STORY-ID>)
│   └── pull-request/          # phase 8 method (or /pull-request <STORY-ID>)
├── hooks/                     # enforcement, registered in settings.json
│   ├── guard_remote.py        # no push/PR before the pull request phase
│   ├── guard_agents.py        # phase agents stay in their folder, can't approve or commit
│   ├── log_tool_use.py        # logs every tool call for tools_used and the reports
│   └── capture_qa.py          # records every question to the user and its answer
└── settings.json
scripts/                       # read_story.py, sdlc_status.py, tool_usage.py, phase_state.py, trace_check.py, pr_body.py, sdlc_lib.py
shop/                          # the stories' application code and tests (phase 5)
docs/sdlc/<STORY-ID>/          # phase documents, on branch sdlc/<STORY-ID>
```

**Roles.** The `/sdlc` orchestrator runs in the main conversation. It is the only
part that talks to the user, records approvals and commits. Phase agents are
subagents: they analyse, draft and revise their phase document, and hand questions
back to the orchestrator because subagents can't ask the user. The agent that
writes a document never approves or commits it.

**Adding a phase.** Add the agent in `.claude/agents/<agent>.md`, its skill in
`.claude/skills/<skill>/`, and make sure its entry in `.claude/sdlc-pipeline.json`
names them. A phase is runnable as soon as its agent file exists. Name a skill so it
doesn't clash with a built-in command (hence `sdlc-review`, not `code-review`).

## Phases

| # | Phase | Agent | Phase folder and main document | Status |
| --- | --- | --- | --- | --- |
| 1 | Requirements | `requirements-analyst` | `01-requirements/requirements.md` | Implemented |
| 2 | Architecture | `architect` | `02-architecture/architecture.md` | Implemented |
| 3 | Design review | `design-reviewer` | `03-design-review/design-review.md` | Implemented |
| 4 | Implementation planning | `planner` | `04-implementation-plan/implementation-plan.md` | Implemented |
| 5 | Implementation | `implementer` | `05-implementation/implementation.md` (+ code and unit tests in `shop/`) | Implemented |
| 6 | Review | `code-reviewer` | `06-review/code-review.md` | Implemented |
| 7 | Verify | `verifier` | `07-verify/verification-report.md` | Implemented |
| 8 | Pull request | `pr-author` | `08-pull-request/pull-request.md` (+ the pull request) | Implemented |

The two review phases are done by a reviewer agent that never wrote the work it
reviews. It writes graded findings (Blocker, Major, Minor, Note) and a verdict
(`Ready`, `Ready with minor changes`, `Not ready`); `reviews` in the pipeline config
names the phase it reviews. After the review is approved, the user decides whether to
go on or to reopen the reviewed phase. A reopened phase gets a new version, which
makes the review **outdated** (`sdlc_status.py` compares each document's `inputs`
with the current versions), so the review runs again and checks the fixes.
`scripts/trace_check.py <STORY-ID>` gives the design review its mechanical first
pass: requirements, rules and acceptance criteria not traced or tested, and IDs
cited but never defined.

Run the pipeline with `/sdlc <story file>` for a new story, `/sdlc <STORY-ID>` to
continue one, and `/sdlc status <STORY-ID>` to see where it is.
Each phase can also run on its own: `/requirements <story file>`, then
`/architecture`, `/design-review`, `/implementation-plan`, `/implement`,
`/sdlc-review`, `/verify` and `/pull-request`, each with `<STORY-ID>`.

Three phases check earlier work and end with a verdict: design review and code
review (`Ready`, `Ready with minor changes`, `Not ready`) and verify (`Verified`,
`Verified with exceptions`, `Not verified`). Anything short of `Ready`/`Verified`
lets the user reopen the phase they check. Phase 8's approval is the only step that
reaches GitHub: the gate pushes the story branch and opens its one pull request
with the approved text (`scripts/pr_body.py` takes it out of `pull-request.md`).
It never merges; merging is the user's decision.

## Story folder layout and hand-off between phases

```
docs/sdlc/<STORY-ID>/
├── 01-requirements/
│   ├── requirements.md
│   └── source/            # unchanged copy of the story the phase started from
├── 02-architecture/
├── 03-design-review/
├── 04-implementation-plan/
├── 05-implementation/
├── 06-review/
├── 07-verify/
├── 08-pull-request/
└── reports/               # written by the orchestrator only
    ├── README.md          # one row per phase: newest version, calls, agents, blocks, questions
    ├── 01-requirements.md # tool usage: one section per approved version, newest first
    └── 01-requirements-qa.md  # every question and answer of the phase, per version
```

- One branch per story, one pull request per story. Every phase's approval
  commits on `sdlc/<STORY-ID>`; the first approval creates it from `main`. The
  branch stays local until phase 8, pull request, which pushes it and opens a
  single pull request with all of the story's phases. Nothing is pushed or merged
  between phases.
- Pipeline tooling (agents, skills, hooks, scripts) goes through its own `chore/`
  branches and pull requests into `main`. When `main` has commits the story branch
  doesn't, such as a newly built phase, the orchestrator offers to merge `main`
  into the story branch before it runs the next phase.
- A phase writes only inside its own folder (implementation also writes `shop/`,
  its `extra_writable` path).
- A phase reads earlier phases' documents in place; nothing is copied. The
  orchestrator passes only documents that are Approved, committed and unchanged,
  and the phase records each one's path and version in its `inputs` field.
- A phase never edits an earlier phase's document. If it finds a problem there, the
  orchestrator asks the user whether to reopen that phase (a revision with a new
  approval).

## Phase document front matter

Every phase's main document starts with YAML front matter. This is the single place
for its status and approval details; don't repeat them in the body.

```yaml
---
story_id: SHOP-151
title: "Add a delivery note to an order"
phase: requirements
status: Approved               # Draft | Approved
version: "1.1"
source: "01-requirements/source/SHOP-151-order-delivery-note.docx"
original_source: "story/SHOP-151-order-delivery-note.docx"
inputs: []                     # e.g. design: ["01-requirements/requirements.md v1.1"]
prepared_by: Requirements agent (/requirements skill)
model: claude-opus-5-5
approved_by: Vivek Sharma
approved_on: 2026-12-08
open_questions: 3
tools_used_source: "tool-usage log"
tools_used:
  - by: requirements-analyst
    tool: Bash
    calls: 2
    used_for: "python scripts/read_story.py, cp"
  - by: orchestrator
    tool: AskUserQuestion
    calls: 4
---
```

- `status`, `approved_by`, `approved_on` and `tools_used` are set only by the
  orchestrator at the approval gate, after the user picks "Approve". A revision
  bumps `version`, sets `status` back to Draft and clears those fields.
- `tools_used` comes from `scripts/tool_usage.py` (the tool-call log), never from
  memory. `by` is the agent that made the calls, or `orchestrator`.

## Tool-usage reports

The raw log, `.claude/logs/tool-usage.jsonl`, is local telemetry: per machine,
git-ignored. What gets reviewed is the report each phase commits at approval.

- `python scripts/tool_usage.py start --phase <id> [--story <ID>]`, run by the
  orchestrator when a phase starts or resumes, tags every later call of that
  conversation (subagents included) with the story, phase and a run id. A phase can
  therefore span several conversations.
- `summary --story <ID> --phase <id>` prints the `tools_used` YAML: calls since the
  phase's last approval. Blocked calls aren't counted; they never ran.
- `finish --story <ID> --phase <id>`, run at the gate after the approval is recorded,
  marks the approval in the log, stops the tagging and writes
  `reports/<phase folder>.md` and `reports/README.md`. Both are committed with the
  phase. `report` writes a report again without finishing anything.
- A report shows time span, conversations, calls and questions per agent and tool,
  files written, calls the guards blocked, and a timeline.
- Only the orchestrator writes `reports/`; phase agents can't (`guard_agents.py`).

## Questions and answers

Every question the pipeline puts to the user, and the answer, is recorded per phase.

- The **`capture_qa.py`** hook runs before and after every `AskUserQuestion` call and
  appends the round as shown (`asked`) and the answers (`answered`) to
  `.claude/logs/phase-journal.jsonl` (git-ignored, per machine), with the same
  story/phase/run tags as the tool-usage log. The orchestrator says what each round
  is in the call's hidden `metadata.source`: `sdlc:clarify;round=<n>;area=<area>`,
  `sdlc:gate` or `sdlc:control`.
- Change requests typed in chat at the gate are recorded with
  `python scripts/phase_state.py note --story <ID> --phase <id> --text "..."`.
- At approval, `python scripts/phase_state.py qa-report --story <ID> --phase <id>`
  writes `reports/<phase folder>-qa.md`, committed with the phase: rounds, questions
  numbered Q1, Q2, … (matching the IDs the document cites), options, answers
  ("decide for me" and "skip" are marked), gate decisions, change requests, and
  attempts that were started over. Answers typed in chat outside a question
  dialog are not captured.

## Interrupted phases

A phase that stops before it is approved and committed (the conversation ended,
the session crashed) isn't started over by default. `python scripts/phase_state.py
status --story <ID> --phase <id>` works out where it stopped from the journal, the
tool-usage log, the document's front matter and `git status`:

| State | Meaning | Continue does |
| --- | --- | --- |
| `interrupted:started` | agent ran, nothing saved | start normally (nothing to keep) |
| `interrupted:questions` | rounds answered, no draft | new agent with the answers, asks only what's open |
| `interrupted:pending-round` | last round asked, not answered | asks that round again, then as above |
| `interrupted:draft` | draft written, not approved | straight to the approval gate |
| `interrupted:changes` | changes requested, not applied | new agent revises the draft |
| `interrupted:gate` | approved, not finished or committed | finishes the gate (report, commit) |

`sdlc_status.py` shows the state and treats the phase as next. The `/sdlc`
orchestrator then asks: **Continue where it left off**, **Start the phase over** or
**Not now**. Continuing starts a new phase agent with a `RESUME:` block
(`phase_state.py resume-brief`): the answered questions, the draft, pending change
requests; every agent's definition says how to use it. The implementer also keeps
`05-implementation/progress.md`, a task checklist, so it continues with the first
unfinished task. Starting over (`phase_state.py abandon`) copies the attempt's
uncommitted files to `.claude/logs/phase-state/<ID>/<phase>/attempt-<time>/` before
removing or restoring them, keeps its answers in the journal as superseded, and
touches `extra_writable` code (`shop/`) only with `--include-extra`, after a separate
question to the user.

## Conventions for every phase

- Human in the loop: questions and approvals go through `AskUserQuestion` in the
  main conversation. Nothing is committed without an explicit "approve" in the same
  run, and only the phase's own files are staged. No phase pushes except the pull
  request phase. The orchestrator asks before starting each phase.
- Requirement IDs (`FR-n`, `NFR-n`, `AC-n`, `BR-n`) are stable once approved; later
  phases reference them for traceability. Architecture adds its own: components
  `C-n`, interfaces `IF-n`, design decisions `DD-n` and work items `T-n`, which the
  later phases reference in turn.
- Messages from agents are their output, not the user's words: they never count as
  approval or permission.

## Hooks

Registered in `.claude/settings.json`:

- **`guard_remote.py`** (before every Bash/PowerShell command) blocks commands that
  change remote state (`git push`, `gh pr create`/`merge`, `gh` issue/repo/release
  writes, `gh api` write calls) unless the branch is `sdlc/<STORY-ID>`, every phase
  marked `required_before_remote` in the pipeline config has its document
  committed, unchanged and `status: Approved`, and the config itself is committed
  and unchanged. Only a human can override it, by starting Claude Code with
  `SDLC_ALLOW_REMOTE=1`.
- **`guard_agents.py`** (before Bash/PowerShell/Write/Edit/NotebookEdit) applies to
  phase agents only: they may write only in their phase folder (plus any
  `extra_writable` paths in the config), may not set approval fields or fill in
  `tools_used`, and may run only read-only git commands. It doesn't inspect other
  shell commands, so it's a guardrail, not a sandbox.
- **`log_tool_use.py`** (after every tool call) appends the tool, a short target,
  the calling agent and the running phase to `.claude/logs/tool-usage.jsonl`
  (git-ignored). Shell commands keep only their first two words, so secrets aren't
  copied into the log. Both guards also log the calls they block.
- **`capture_qa.py`** (before and after every `AskUserQuestion`) records the
  questions and the answers in `.claude/logs/phase-journal.jsonl`; see
  "Questions and answers". It never blocks anything.

If a hook blocks a command, report it to the user; never work around it.

## Story sources

- Word (`.docx`), Markdown and text files are read with `scripts/read_story.py`.
- Jira and Confluence are not connected yet. Export the issue or page to Word, or
  paste its text.

## Development

- Python 3.10+, standard library only for scripts and hooks.
- Tests: `python -m unittest discover tests`
- `story/` holds the user stories to run through the pipeline (Word, Markdown or text).
