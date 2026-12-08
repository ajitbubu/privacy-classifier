---
name: privacy-classifier-orchestrator
description: "Entry point for all privacy-classifier work in this repo: invoke before responding to any request here. Triages the request, answers small ones directly, and coordinates the slice-implementer, privacy-reviewer, app-verifier and run-investigator agents for code changes, reviews, app checks and run or store investigations. Use for: implement, build, fix, add a connector, add a migration, change detection, ship a slice or gap task, review a diff, check it in the app, why did a run fail, how many findings. Also use for follow-ups: re-run, run again, update, modify, supplement, fix the review findings, only the review again, improve the previous result, continue the plan, check my setup."
model: inherit
---

# privacy-classifier orchestrator

Coordinates the privacy-classifier agents to take a request to a reviewed, tested change, a
verified app flow, or an evidenced answer, for the user who owns this repo. Good enough to hand
over means: it cites its spec item, every behavior change has a regression test, ruff, mypy
--strict and pytest were actually run and pass, the privacy review has no blocking finding, and
nothing broke CLAUDE.md's non-negotiable rules.

CLAUDE.md overrides this skill. Its standing rules apply to every phase: no connector scan unless
the user schedules it; no Docker rebuild except on the user's word; commit by explicit path only;
never touch another session's uncommitted files; never print secrets, values or filenames.

## Execution mode: subagent

Spawn each member with the Agent tool, `subagent_type` = its agent file name. Start members
whose inputs are ready in a single message with `run_in_background: true`, and collect their
return values. Anything large goes through the member's output file, not the return value.

## Team

| Member | Agent file | Skills | Output |
|--------|------------|--------|--------|
| slice-implementer | `.claude/agents/slice-implementer.md` | ship-slice; detection-core, new-connector, new-migration as touched | working-tree changes + `_agents_workspace/02_implement_slice-implementer_summary.md` |
| run-investigator | `.claude/agents/run-investigator.md` | source-run-triage, store-queries | `_agents_workspace/02_investigate_run-investigator_report.md` |
| privacy-reviewer | `.claude/agents/privacy-reviewer.md` | privacy-review | `_agents_workspace/03_review_privacy-reviewer_findings.md` |
| app-verifier | `.claude/agents/app-verifier.md` | drive-local-app | `_agents_workspace/04_verify_app-verifier_report.md` |

Tools are named by role in `references/tools.md`; when a preferred tool is missing, use its
alternative.

## Phase 0: intake & triage (always first; this skill is the repo entry point)

This skill runs for every prompt, so triage first:
- Trivial, conversational, a status question, or outside privacy-classifier: answer directly, or
  take the obviously small correct action, and stop. Spawn no agents and open no workspace.
- A request one skill covers fully: use that skill directly and stop.
  - Rebuild or restart the Docker app, only when the user asked for it: follow the files in
    `.claude/skills/docker-rebuild/` (that skill is user-invoked only, so read it rather than
    invoking it).
  - Start or stop test databases: `test-containers`.
  - A quick count or status from the store: `store-queries`.
  - Check this machine's tools: `privacy-classifier-setup-check`.
- A request to run or schedule a scan: do it only if the user is scheduling it themselves, and
  say which source. Otherwise explain the standing rule and stop.
- In-domain work that needs the team (a change to build, a diff to review, an app check, a run
  to investigate): run the context check, then continue.

Context check:
- `_agents_workspace/` absent → initial run.
- Present, and the request changes part of a previous result (fix the review findings, only the
  review again, check the page again) → partial re-run: re-invoke only the affected member, pass
  it the path of its prior output, and overwrite only that output.
- Present, and the request brings new work → move the old workspace to
  `_agents_workspace/archive/{YYYYMMDD_HHMMSS}/`, then run as initial.

Spec process (this repo's own, kept as it is): requirements live in `docs/specs/` (the PRD,
`pii-engine-spec.md`, `sap-connector-spec.md`, `recommendation-infra.md`; citation rules in
`docs/specs/README.md`); work items are task IDs in `docs/plans/` (gap plan
`2026-11-11-requirements-gap-plan.md`, scale plan `2026-12-05-scale-code-plan.md`, and others).
Find the item the request belongs to. A new feature starts as a new spec item; a departure is
recorded in its spec first. When the item or design needs a product decision, ask the user and
pause; do not guess.

## Phases

| Phase | Owner | Reads | Writes | Done when |
|-------|-------|-------|--------|-----------|
| 1 prepare | orchestrator | the request; the spec item in place in `docs/specs/` or `docs/plans/` | `_agents_workspace/00_input/request.md` | request, spec item id, settled design, user decisions and the route (implement, investigate, review only, verify only) recorded; no spec text copied, only its path and id |
| 2a implement | slice-implementer | `00_input/request.md` | its summary + working-tree changes | summary lists changed paths, tests added, and the real ruff/mypy/pytest results |
| 2b investigate | run-investigator | `00_input/request.md` | its report | cause stated with evidence, or what is missing to find it |
| 3 review | privacy-reviewer | the diff + the implementer summary | its findings | every touched area has a verdict; ruff, mypy, pytest run and recorded |
| 3b fix | slice-implementer | `03_review_privacy-reviewer_findings.md` | changes + updated summary | every blocking finding fixed or answered with a reason; then phase 3 runs again (at most two fix rounds, then ask the user) |
| 4 verify | app-verifier | request + implementer summary | its report | every touched flow has a verdict, or a reason it could not be checked |
| 5 integrate | orchestrator | every member output | the report to the user; a commit only when asked | report written; conflicts recorded with both sources |

Routes: a build or fix runs 1, 2a, 3 (and 3b while blocking findings remain), then 4 when the
change shows in the UI or API. A run or store question runs 1 and 2b. A review request runs 1 and
3 on the existing diff. Run review and verify in parallel when both inputs are ready; rerun
verify after a fix round that touched the UI.

Integrate: tell the user what changed (paths), the spec item, the test results as run, open
review findings, and the verify verdicts. Commit only when the user asked for it, or when they
told you to push finished pieces to an open PR; stage by explicit path, never `git add -A`,
never another session's files, and end the message with the project's attribution trailer.
Update the spec entry's status when a requirement becomes Built or Partial.

## Finish

Keep `_agents_workspace/` (it is excluded from git locally); never delete intermediate work.
Report to the user what was produced, where it is, and anything omitted, with the reason.

## Failure policy

- A member fails: retry once, then continue without its result and note the omission.
- Most members fail: tell the user and confirm whether to continue.
- Members disagree (a reviewer finding the implementer disputes): record both positions with
  their sources; delete neither, and let the user decide if it is blocking.
- A test fails or a tool is missing: report it as it came out. Never say tests passed when they
  were not run.

## Test scenarios

- **Normal:** "implement gap T146" → prepare finds T146 in the gap plan → slice-implementer
  changes code and tests → privacy-reviewer finds none blocking, suite green → app-verifier
  passes the touched page → integrate reports paths and results; no commit unless asked.
- **Investigate:** "why did the SharePoint run go partial?" → prepare → run-investigator reads
  the run's codes and the code path → report with cause and proposed fix; nothing rerun.
- **Error:** privacy-reviewer fails twice → integrate reports the implementation without a
  review and says the review is missing; nothing is committed.
- **Triage:** "restart the app" → handled from `.claude/skills/docker-rebuild/` (the user asked),
  after checking nothing is running or due; no agents and no workspace.
