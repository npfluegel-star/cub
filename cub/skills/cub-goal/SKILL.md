---
name: cub-goal
description: "Sets up a cub PROGRAM toward an objective and bridges it to the /goal persistence loop via MARKERS. Calls cub state-set --goal, frames a program via cub-program-orchestrator's framing step, outputs the exact /goal condition, then resumes-drives the program. COMPLETE and NEEDS-YOU markers are the bridge — the /goal evaluator reads the transcript and looks for them."
---

# CUB Goal Skill

Bridge skill: frames a cub PROGRAM and connects it to the `/goal` persistence loop via transcript MARKERS.

## Required inputs

- `objective` — the high-level goal, question, or coding objective
- `db` — path to the CUB database (default: `cub.db` in `$PWD`)
- `target` — target repository path (default: `$PWD`)
- `kind` — `research` | `coding` | `cowork` (default: inferred from objective + target)
- `program_id` — short slug (default: `goal-<YYYYMMDD>`)
- `batch_id` — batch identifier (default: `frame-<YYYYMMDD>`)

## Boundary doc (load-bearing)

**`/goal` = session PERSISTENCE; cub = EXECUTION + QUALITY + CAPTURE.**

- `/goal <condition>` is a Claude session primitive that re-enters the agent turn-after-turn, evaluated by a fast reader model that reads the transcript, until the condition holds. `/cub-goal` outputs the `/goal` condition but does NOT itself invoke `/goal` — slash commands are user-invoked.
- cub is the EXECUTION layer: it frames sub-tasks, drives them via the portfolio wave scheduler, runs critic-gated sub-tasks, persists findings, and manages budgets. cub's quality gates (critic gate, convergence, budget, verification) are the goal's completion criterion — the COMPLETE marker prints ONLY when all gates pass.
- The MARKERS are the bridge: the `/goal` evaluator matches on `✅ CUB-GOAL COMPLETE` or `⏸ CUB-GOAL NEEDS YOU` in the transcript.

**Autonomy guardrails (the loop MUST NOT violate these):**

- **Branch-only / no push / no deploy / no send:** The program orchestrator operates on a `program_branch` only. It NEVER merges to `main`, NEVER runs `git push`, NEVER deploys to any environment, NEVER sends any communication. All outward-irreversible actions are human-only (Touchpoint B).
- **Human touchpoints SURFACE via NEEDS-YOU:** The NEEDS-YOU marker ensures data-request pauses and end-review moments SURFACE to the transcript — they are never buried by the loop. The `/goal` evaluator sees the NEEDS-YOU marker and stops re-entering, so the human can respond.
- **Critic gate stays on:** `high_stakes` is NOT set to `false` to bypass the critic. The critic gate remains active for all sub-tasks driven under this loop.
- **Budgets bound the loop:** `budget_max_wall_seconds`, `budget_max_subquestions`, `budget_max_depth` are hard stops. When any budget is hit, the program winds down to end-review (Touchpoint B) and the NEEDS-YOU marker surfaces.
- **Read-only on connectors:** Grounding (Affinity, Harmonic, etc.) is always read-only. No connector writes occur autonomously under the loop.
- **No autonomous outward actions:** The orchestrator dispatches subagents for research/coding/writing tasks only. No email, Slack, or external API writes occur.

---

## Step 1 — Resolve inputs

Parse `objective`, `kind`, `target`, `db`, `program_id`, `batch_id` from inputs.

**Kind inference (if `--kind` not given):**
- If `--target <repo>` is given AND the objective is build-shaped (imperative verb, mentions code/tests/features/refactor/implement/fix/add/build) → infer `coding`
- Else → infer `research`

**Set defaults:**
- `db` = `cub.db` in `$PWD` if not supplied
- `target` = `$PWD` if not supplied
- `program_id` = `goal-<YYYYMMDD>` (today's date)
- `batch_id` = `frame-<YYYYMMDD>` (today's date)

---

## Step 2 — Mirror the goal into cub session state

Run:

```
cub state-set --db <db> --project <target> --goal "<objective>"
```

This persists the goal in session_state (survives compaction; surfaced in briefing and SessionStart). If the user later runs `/cub-briefing` or `cub briefing`, the goal will appear in the state block.

---

## Step 3 — Output the /goal condition

Print the following to the transcript (substituting real values):

```
To activate the /goal persistence loop for this program, run:

/goal the transcript shows "✅ CUB-GOAL COMPLETE: program <program_id>" (cub program <program_id> finished its quality-gated run) OR "⏸ CUB-GOAL NEEDS YOU: program <program_id>"
```

Then explain:

- The `/goal` evaluator (a fast reader model) will re-enter this session turn-after-turn, reading the transcript for the COMPLETE or NEEDS-YOU marker.
- The COMPLETE marker prints only when cub's quality gates have passed: all branches terminal, final report produced, 0 unresolved escalations. **cub's gates are the goal's completion criterion.**
- The NEEDS-YOU marker prints when a human touchpoint is needed (data-request pending, or end-review/budget reached). The loop STOPS re-entering so you can respond.
- If a `/goal` is already active in this session, this program will run under it — the COMPLETE or NEEDS-YOU marker will satisfy the existing condition.
- Guardrails: branch-only / no push / no deploy / no send / critic on / budgets enforced / human touchpoints surface.

---

## Step 4 — Frame the program (if not already framed)

Check whether the program already exists:

```
cub program-get --db <db> --program-id <program_id>
```

If it does NOT exist, invoke the **cub-program-orchestrator** skill's framing step (Step 1 of that skill) with:
- `db` = `<db>`
- `field_or_question` = `<objective>`
- `target` = `<target>`
- `program_id` = `<program_id>`
- `batch_id` = `<batch_id>`
- `kind` = `<kind>`
- `depth` = `exploratory`
- `budget_max_wall_seconds` = 86400
- `budget_max_subquestions` = 20
- `budget_max_depth` = 4
- `max_concurrency` = 3

If it already exists, skip framing — proceed to Step 5 (resume-drive).

---

## Step 5 — Resume-drive the program

Invoke the **cub-program-orchestrator** skill at Step 2 (Read program state) and continue the full autonomous loop from there:

- Drive pending/ready jobs via portfolio wave scheduler (Step 3)
- Resolve escalations in-loop (Step 3g)
- Expand on convergence (Step 4)
- Persist state (Step 5)
- Produce final report (Step 6)
- Emit the appropriate MARKER (Step 7):
  - NEEDS-YOU at Touchpoint A (data-request) or Touchpoint B (end-review)
  - COMPLETE when all quality gates pass

The persistence loop (if `/goal` is active) will re-enter this skill on each turn, resuming via `cub program-get` and the portfolio state, until a marker prints.

---

## Marker reference (for the /goal evaluator)

COMPLETE format:
```
✅ CUB-GOAL COMPLETE: program <program_id> — <N> findings, all branches terminal, 0 unresolved escalations
```

NEEDS-YOU format:
```
⏸ CUB-GOAL NEEDS YOU: program <program_id> — <data-request|end-review|budget-reached>: <one-line what's needed>
```

The `/goal` condition SHOULD be:
```
/goal the transcript shows "✅ CUB-GOAL COMPLETE: program <program_id>" OR "⏸ CUB-GOAL NEEDS YOU: program <program_id>"
```
