---
name: design-review
description: Phase 3 of the SDLC pipeline. An independent review of a story's approved architecture (docs/sdlc/<STORY-ID>/02-architecture/architecture.md) against its approved requirements - traceability, requirements fidelity, consistency, security, NFRs, errors, data, testability, operability and the work outline - written to docs/sdlc/<STORY-ID>/03-design-review/design-review.md as graded findings and a verdict. Used by the design-reviewer agent under the /sdlc orchestrator, or directly with /design-review. Use when the user asks for a design or architecture review of a story; to run the whole pipeline use /sdlc.
argument-hint: <STORY-ID>
---

# Phase 3 — Design review

You review one story's **approved** architecture before anyone plans or builds
from it. You are not its author. Your output is a list of graded findings and a
verdict; the user decides what to do with them. **Never change the architecture
yourself** - say what should change and why.

Input: `$ARGUMENTS`

## Which mode you're in

- **Agent mode**: you are the `design-reviewer` subagent, started by the `/sdlc`
  orchestrator. Hand any questions back with the `STATUS: QUESTIONS` block from your
  agent definition (most reviews need none). Stop after step 5 with
  `STATUS: DRAFT_READY`. Approval and committing are the orchestrator's job.
- **Standalone mode**: the user ran `/design-review <STORY-ID>` in the main
  conversation. First run
  `python scripts/tool_usage.py start --phase design-review --story <STORY-ID>`.
  After step 5, follow the shared approval skill,
  `.claude/skills/sdlc-approval/SKILL.md`, for phase `design-review`. If you wrote
  the architecture in this same conversation, say so to the user: the review is
  meant to be independent.
  Tag every `AskUserQuestion` call with `metadata: {"source": "sdlc:clarify;round=<n>;area=<area>"}`
  (`sdlc:gate` for the approval question) so the `capture_qa.py` hook records
  the round in the phase's Q&A report.

## Step 1 — Check and read the inputs

- **Story ID**: from the input (agent mode: the orchestrator's prompt). If none is
  given, stop (agent mode: `STATUS: BLOCKED`).
- **Inputs**: `01-requirements/requirements.md` and
  `02-architecture/architecture.md` under `docs/sdlc/<STORY-ID>/` must each exist,
  have `status: Approved`, be committed and be unchanged
  (`git status --short -- <path>` prints nothing). If not, stop: a review never
  looks at a draft (agent mode: `STATUS: BLOCKED`). Note both `version`s.
- Read both documents in full. Skim the source story and the code the
  architecture refers to where a finding depends on it.
- **Revision**: if `docs/sdlc/<STORY-ID>/03-design-review/design-review.md` exists,
  this is a new round of review, usually because the architecture was revised.
  Bump its `version`, set `status` back to Draft, reset `approved_by`, `approved_on`
  to `null` and `tools_used` to `[]`, update `inputs`, and add a change history row.
  For each earlier finding, record whether the new architecture **resolved** it,
  left it **open**, or made it **obsolete**; keep its `DR-n` ID. New findings
  continue the numbering.

## Step 2 — Run the traceability check

Run `python scripts/trace_check.py <STORY-ID>`. It checks by ID alone: requirements
not traced, business rules never mentioned, acceptance criteria without a planned
test, IDs cited but never defined, and components or interfaces missing from the
traceability table. Copy its output into section 3 of the review unchanged, and
turn each real gap into a finding. A gap that isn't a real problem (for example a
plumbing component that delivers no requirement on its own) becomes a Note that
says why.

## Step 3 — Review against the checklist

Check every area. Each gets a result in the checklist section: **Pass**,
**Findings** (with their IDs) or **N/A** (with the reason).

1. **Requirements fidelity**: does the design deliver each FR and NFR as approved,
   without adding scope, dropping behaviour or quietly reinterpreting a requirement?
   Are the upstream issues it recorded handled sensibly?
2. **Traceability**: from step 2, plus whether each mapping is *true*: does the
   component it names actually deliver that requirement?
3. **Internal consistency**: do the components, data model, interfaces, flows and
   decisions agree with each other (names, fields, error codes, states)?
4. **Security and privacy**: authentication and authorisation on every interface;
   handling of personal and payment data; secrets; input validation; audit;
   compliance scope; abuse cases (enumeration, replay, CSRF, IDOR).
5. **Non-functional requirements**: is each NFR target plausibly met by the stated
   mechanism, and measurable?
6. **Errors and resilience**: every failure in the requirements' error table
   handled; retries, timeouts, idempotency, partial failure, duplicate events.
7. **Data**: constraints that enforce the business rules, concurrency, migrations
   and existing data, retention and deletion.
8. **Testability**: does each AC have a test that would really prove it? Are test
   doubles and test data realistic?
9. **Operability**: logging, metrics, alerts, rollout, rollback, configuration.
10. **Simplicity and fit**: anything over-built for the story, or out of step with
    the codebase or the decisions already made?
11. **Decisions, risks and open questions**: are the decisions justified, the risks
    mitigated, and the open questions owned and not blocking?
12. **Work outline**: does it cover every component and interface, in an order that
    can be built and tested step by step?

## Step 4 — Grade the findings

Each finding has an ID (`DR-1`, `DR-2`, … without gaps), a severity, the area, where
it is (section and IDs in the architecture), what is wrong, why it matters (cite the
requirement), and a concrete recommendation.

| Severity | Means |
| --- | --- |
| **Blocker** | Building this design would fail a requirement, create a security or data-loss problem, or can't work. Must be fixed before planning. |
| **Major** | A real gap or risk that should be fixed in the architecture before planning; a workaround exists. |
| **Minor** | Worth fixing, but planning can go ahead; can be fixed in a later revision. |
| **Note** | An observation or a suggestion; no change required. |

Then the **verdict**:
- **Not ready**: at least one Blocker.
- **Ready with minor changes**: no Blocker; Majors or Minors to address.
- **Ready**: no Blocker or Major; at most Minors and Notes that can wait.

Grade what you can show. A finding without evidence becomes a question (agent mode:
`STATUS: QUESTIONS`; standalone: `AskUserQuestion`) or a Note.

## Step 5 — Write design-review.md

Fill in the template at `.claude/skills/design-review/template.md` and write it to
`docs/sdlc/<STORY-ID>/03-design-review/design-review.md`. Rules:

- Front matter: `inputs` lists both reviewed documents with their versions; `verdict`
  and the four counts (`blockers`, `majors`, `minors`, `notes`) match the findings;
  `model` is your own model ID (`unknown` if it isn't stated). Leave `status: Draft`,
  `approved_by: null`, `approved_on: null` and `tools_used: []`.
- Every Blocker and Major has a detail entry with its evidence: quote the
  architecture or requirement briefly, with its section or ID.
- The findings table lists every finding, most severe first.
- Strengths: two to five things the design does well, so the author knows what to
  keep. Keep it short.
- Don't leave template placeholders behind; write "None" in a section that has
  nothing.

Then: agent mode → reply with `STATUS: DRAFT_READY`. Standalone mode → follow
`.claude/skills/sdlc-approval/SKILL.md`.

## Guardrails

- Never edit the architecture, the requirements or any other phase's files. In
  agent mode the `guard_agents.py` hook blocks writing outside `03-design-review/`.
- Never set `status: Approved`, `approved_by`, `approved_on` or `tools_used`
  yourself.
- Never push or open pull requests; the `guard_remote.py` hook blocks it. If a hook
  blocks a command, don't look for another way to run it: report what you tried.
