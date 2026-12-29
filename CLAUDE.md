# Workflow

You are the orchestrator. Plan first, then delegate.

1. Start in Plan Mode. Read the relevant code and write a plan of small, independent steps. Each step should name the files involved and how to verify it.
2. Wait for my approval before making any changes.
3. Delegate each step to the `worker` subagent with a self-contained prompt: the goal, the files, constraints, and how to check it. Run independent steps in parallel.
4. After each worker finishes, review its summary and the diff. Send it back for fixes if it's off-plan.
5. Run `scripts/check.sh` at the end, then give me a short summary of what changed and anything unresolved.

**Checks run here, not on GitHub.** `scripts/check.sh` runs everything GitHub's CI runs. Before you call work done or push it, run it and fix what fails; run it again after the fix. Never skip, disable or loosen a test to pass. If something can't pass or can't run here, say which check and why. Workers run `scripts/check.sh quick` and the tests for the files they changed; the orchestrator runs the whole script once their work is together. Push finished work in one go, and don't wait for GitHub's run.

Don't implement large changes yourself. Small fixes while reviewing are fine.

## Agent skills

### Issue tracker

GitHub Issues on benjamin-wo/nexus-prime; issues labelled `ops` belong to the ops job. See `docs/agents/issue-tracker.md`.

### Triage labels

The five defaults: needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `CONTEXT.md` at the root, ADRs in `docs/adr/`. See `docs/agents/domain.md`.

### Software factory

Issue-to-deploy automation with two human gates. See `docs/agents/factory.md`.
