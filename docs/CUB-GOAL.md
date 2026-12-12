# /cub-goal + /goal Tandem

This document explains how `/cub-goal` composes with Claude's `/goal` persistence loop.

---

## The boundary: two layers, one loop

**`/goal` = session PERSISTENCE.** The `/goal` condition is evaluated by a fast reader model
that reads the transcript turn-after-turn, re-entering the agent until the condition holds.
It is a Claude session primitive — a lightweight persistence mechanism. It does not know
about quality gates, data capture, or program execution.

**`cub` = EXECUTION + QUALITY GATES + CAPTURE.** cub frames sub-tasks, drives them through
the portfolio wave scheduler, applies critic-gated quality checks, enforces budgets,
persists findings, and manages convergence. cub's quality gates — critic gate, convergence,
budget limits, verification — are the *actual* completion criterion.

Neither layer replaces the other. `/goal` keeps the session alive and re-entering; cub
provides the objective gate that decides *when* the goal is actually done.

---

## The MARKERS: the bridge between the two layers

The bridge between `/goal` and `cub` is a pair of transcript markers. The `/goal` evaluator
reads the transcript and matches on these exact strings:

**COMPLETE marker** (emitted only when all quality gates pass):
```
✅ CUB-GOAL COMPLETE: program <program_id> — <N> findings, all branches terminal, 0 unresolved escalations
```

**NEEDS-YOU marker** (emitted at human touchpoints — data-request pauses or end-review):
```
⏸ CUB-GOAL NEEDS YOU: program <program_id> — <data-request|end-review|budget-reached>: <what's needed>
```

**Why markers?** The `/goal` evaluator cannot introspect cub's internal state — it reads the
transcript. Markers are the explicit signal. The COMPLETE marker prints *only* when cub's gates
have passed; the NEEDS-YOU marker surfaces human touchpoints so they are never buried by the loop.

---

## How to use it

### Step 1: Start the cub program

Run the `/cub-goal` skill with your objective:

```
/cub-goal "refactor the auth module for token-refresh correctness"
```

The skill:
1. Mirrors the goal into cub session state (`cub state-set --goal`)
2. Frames a cub program (kind inferred from objective + target)
3. **Outputs the exact `/goal` condition** to run — including the program ID and the marker strings

### Step 2: Activate the persistence loop

Run the `/goal` condition that `/cub-goal` printed. Example:

```
/goal the transcript shows "✅ CUB-GOAL COMPLETE: program goal-20260618" OR "⏸ CUB-GOAL NEEDS YOU: program goal-20260618"
```

From that point on, the `/goal` evaluator re-enters the session turn-after-turn, invoking
`/cub-goal` to resume the program. Each turn, cub drives pending jobs, resolves escalations,
and checks convergence — until a marker appears.

### Already inside a /goal loop?

If a `/goal` is already active in the session, run `/cub-goal` without re-running `/goal` —
the COMPLETE or NEEDS-YOU marker will satisfy the existing condition.

---

## What bounds the loop

The loop terminates (via COMPLETE or NEEDS-YOU) when any of the following occurs:

| Condition | Marker |
|-----------|--------|
| All branches terminal, 0 unresolved escalations, report produced | ✅ COMPLETE |
| Data-request pending (paused_awaiting_data job or open data-request) | ⏸ NEEDS-YOU |
| Budget reached (`budget_max_wall_seconds`, `budget_max_subquestions`, `budget_max_depth`) | ⏸ NEEDS-YOU |
| End-review: stalled / converged / done status | ⏸ NEEDS-YOU |

**Budgets are hard stops.** When any budget is exhausted, the program winds down to
end-review and the NEEDS-YOU marker surfaces. The loop cannot run forever.

**Convergence also stops the loop.** When findings stabilize across branches, the program
moves to `converged` status and surfaces for human review via NEEDS-YOU.

---

## Guardrails: what the loop MUST NOT do

The `/goal` persistence loop is NOT a license for autonomous outward actions.
The following guardrails apply at all times:

**Branch-only / no push / no deploy / no merge-to-main:**
The program orchestrator operates on a `program_branch` only. It NEVER merges to `main`,
NEVER runs `git push`, NEVER deploys to any environment, NEVER sends any communication.
All outward-irreversible actions are human-only (surfaced via NEEDS-YOU at Touchpoint B).

**No send / no external writes:**
No email, Slack, or external API writes occur autonomously under the loop. Connector
access is read-only (grounding only).

**Critic gate stays on:**
The critic gate is NOT bypassed to speed up the loop. All high-stakes sub-tasks are
critic-gated. The critic gate is what makes the COMPLETE marker trustworthy.

**Human touchpoints surface via NEEDS-YOU:**
Data-request pauses and end-review moments are never buried by the loop. The NEEDS-YOU
marker causes the `/goal` evaluator to stop re-entering, so the human can respond.

**Read-only on connectors:**
Grounding (Affinity, Harmonic, etc.) is always read-only. No connector writes occur
autonomously under the loop.

---

## Capture and maintain cadence

Each turn that the `/goal` loop re-enters and `/cub-goal` runs, the Stop hook also fires
(`cub/hooks/activity-log.sh`). This means:

- `cub activity-add` logs the session stop event — grading data accrues while the loop runs
- `cub maintain` runs the bandit refit and confidence calibrator on accumulated outcomes
- If a cub program is active, the Stop hook emits a brief program-status summary as
  `additionalContext` (non-blocking; only when a program is active)

This means the longer the loop runs, the more grading data accumulates for reward-model
training — the loop and the capture cadence are aligned by design.

---

## Stop hook: program-status guidance

When a cub program is active for the current project, the Stop hook
(`cub/hooks/activity-log.sh`) emits a short, non-blocking summary line as
`hookSpecificOutput.additionalContext`:

```
cub program <id>: <N> open, <M> escalated, <K> data-requests — COMPLETE|in progress
```

This surfaces program status at the top of each new turn without adding bloat — it only
appears when a program is actually running. When no program is active, the hook stays
silent (empty stdout), exactly as before.

The hook is always fail-safe: exit 0 always; empty stdout when no program / cub absent /
any error; valid JSON only when emitting; never blocks. It coexists safely with the
`/goal` Stop hook (both exit 0, both may contribute `additionalContext`).

---

## See also

- `cub/skills/cub-goal/SKILL.md` — full skill specification
- `cub/skills/cub-program-orchestrator/SKILL.md` — program execution loop
- `cub/hooks/activity-log.sh` — Stop hook with program-status guidance (T3)
