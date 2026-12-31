# Working with Astra and Opus 5.5

Read [the product roadmap](astra-roadmap.md) and [CLAUDE.md](../../CLAUDE.md). This is a manual handoff for a Claude Code session. No background job, model switch or implementation starts when this document is committed.

## Who does what

- **Astra** leads product strategy, research, ideas, prioritisation, UX direction, acceptance criteria and review of outcomes. Astra can be a separate conversation. Pass its written brief to Claude Code explicitly.
- **Benjamin** chooses the experiment, approves the file-level plan and decides merge and release. A roadmap entry alone is a proposal.
- **Claude Code** orchestrates in Plan Mode under the repository workflow. Translate the approved product brief into small technical steps. Review worker diffs, run final checks and return evidence to Astra.
- **Opus 5.5** is the intended implementation model for the `worker` subagent. It writes code and tests for one approved step, reports blockers and leaves changes for review. Keep independent tasks in separate files. Serialise work touching the same code.

## Start a session

1. Read these two documents from the docs branch or their merged location. For implementation, start a clean feature branch from current `origin/main`. If the docs are unmerged, read them with `git show origin/docs/astra-opus-roadmap:docs/plans/astra-roadmap.md` and the equivalent path for `astra-handoff.md`. Fetch that branch first if needed. Keep documentation and implementation changes separate.
2. Check the actual [worker definition](../../.claude/agents/worker.md). At the planning baseline it specifies `claude-sonnet-5-5`. Choosing Opus for the parent session alone may leave the worker on Sonnet. Confirm the exact Opus 5.5 identifier offered by the installed client and account. Do not infer an identifier from its display name.
3. If the installed Claude Code supports `--agents` overrides, the optional Bash example below supplies the same worker instructions for this session with the selected model. It requires Python 3. Check `claude --help` first. Review the effective worker in `/agents` before delegating. If the override is unsupported, the model is unavailable or the effective worker cannot be verified, return a plan only and report the setup gap. Never silently substitute another coder.
4. Give Astra the planning prompt. Paste the chosen brief and the execution prompt into Claude Code. Review the proposed steps before approving edits. The initial Q1 brief below can be used immediately for planning.

~~~bash
# Run from the repository root. Use the exact verified ID from your account.
read -r -p 'Opus 5.5 model ID: ' OPUS_ID
worker_json=$(python3 - "$OPUS_ID" <<'PY'
import json, pathlib, sys
model = sys.argv[1].strip()
if not model:
    raise SystemExit("Model ID required")
text = pathlib.Path(".claude/agents/worker.md").read_text()
_, metadata, instructions = text.split("---", 2)
description = next(line.split(":", 1)[1].strip() for line in metadata.splitlines()
                   if line.startswith("description:"))
print(json.dumps({"worker": {"description": description,
                             "prompt": instructions.strip(), "model": model}}))
PY
) && claude --permission-mode plan --agents "$worker_json"
~~~

This example carries over the worker description and prompt. Check effort and other settings in your client. It does not edit project configuration. The separate GitHub build bot has its own model settings. Avoid triggering it for a task already assigned locally. Follow [the factory workflow](../agents/factory.md) when using the issue pipeline and respect [ops ownership](../agents/issue-tracker.md).

## Prompt for Astra

> Act as Nexus Prime's lead planner and idea generator. Read the roadmap, current work, applicable design decisions and last review. Separate verified facts, assumptions and proposals. Find the most consequential user decision or repeated friction. Propose three distinct approaches, including one that simplifies the current product. Compare user benefit, evidence, privacy, interruption cost and effort. Recommend one and produce a single brief using the template below. Keep Today quiet. Name what should happen on an ordinary day. Include a synthetic example, failure case, stop condition and measurable acceptance checks. Do not implement. After delivery, judge the evidence and recommend accept, revise or abandon.

## Brief template

- ID, planning baseline, owner and decision requested
- User situation, evidence and desired outcome
- Alternatives, recommendation and trade-offs
- Scope, exclusions, dependencies and relevant files
- Example input, expected result, quiet case and failure case
- Data access, retention, consent and external effects
- Acceptance checks, metric, guardrails and rollback
- Open questions and next review

## Prompt for Claude Code

> Start in Plan Mode. Read CLAUDE.md, the Astra handoff, roadmap and the attached brief. Work on the named task only. Inspect current main, existing coverage, open work and applicable ADRs. Identify anything already solved. Verify the worker is configured for Opus 5.5 before implementation. Return a file-level plan, test commands, risks and any missing decisions. Wait for Benjamin's approval. Then delegate small independent steps to worker under CLAUDE.md. Review each diff against the brief, fix deviations and run final checks. Return the review record below. Do not commit, push, open a PR, merge, deploy, contact real users or change live data unless separately requested. Stop after this task.

## Q1 first assignment

**Q1a • Can a phone user return to the right place after checking their money?** Proposed for planning. No implementation approval recorded.

A user opens Library from Today, chooses Money, opens Cash flow and reopens Library. They should immediately see which area they are in. Closing the sheet should restore the same month and scroll position. Existing tests already cover the active Investment marker and cash-flow totals. Check combined behaviour before adding coverage.

- **Choice.** Prefer a focused interaction test over a broad snapshot suite or redesign. It can detect lost state without coupling layout to every pixel. If equivalent coverage exists, cite it and return the remaining gap to Astra.
- **Scope.** Tests only. Inspect `web/e2e/navigation.spec.ts`, `journeys.spec.ts`, `bottom-bar.spec.ts`, `past-month.spec.ts` and `fake-api.ts` in that directory. Propose one existing spec to edit. Use the existing fake API and real accessible controls. No real Telegram session, network provider, customer details, product changes or new dependencies.
- **Checks.** Run at 320 and 390 CSS pixels on mobile. Choose a nondefault month supported by the fixture and scroll a visible row into view. Reopen Library. Assert Money is uniquely marked current and distinguishable, dismiss using an existing supported control and assert unchanged month, route and visible row position after settling. Check no horizontal page overflow. Repeat opening and closing without creating a new alert or losing focus. If content cannot scroll, identify a suitable deterministic fixture before claiming coverage.
- **Failure.** If it fails, capture the smallest synthetic reproduction, expected versus actual result and relevant screen size. Keep the test meaningful. Propose the smallest production fix separately and return for approval. Do not weaken assertions or commit a failing baseline.
- **Evidence.** Report what the old tests covered, the new behaviour exercised, pass/fail/skip counts, any unverified device behaviour and how to reproduce. Removing the isolated test diff rolls back this task.

From `web/`, use the project toolchain, install locked dependencies with `npm ci` if needed and ensure Playwright Chromium is available. Playwright serves the built app. Rebuild after application changes.

~~~bash
npm run typecheck
npm test
npm run build
npm run e2e -- --project=mobile e2e/navigation.spec.ts e2e/journeys.spec.ts e2e/bottom-bar.spec.ts e2e/past-month.spec.ts
~~~

For later backend tasks, inspect CI and [operations](../OPERATIONS.md) for current prerequisites and commands. For Radar start with `uv run pytest tests/unit/test_radar.py tests/unit/test_day_radar.py` and add targeted provider, access and integration coverage. For agent changes follow [the evaluation guide](../EVALS.md). Browser simulation cannot verify real Telegram webview behaviour.

## Return to Astra after each task

Report task ID, base SHA, actual worker model, changed paths, checks and counts, synthetic evidence, deviations, outstanding risk, rollback and one recommended next decision. Mark simulated, device-tested, merged and deployed states separately. Astra compares outcomes with the brief and records the next recommendation. Benjamin chooses the next step. No automatic progression through the backlog.
