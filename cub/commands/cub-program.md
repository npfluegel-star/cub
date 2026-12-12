---
description: Run a multi-question research or coding PROGRAM autonomously — infers or accepts --kind to frame via the matching framer, drives sub-tasks via the portfolio wave scheduler, resolves escalations in-loop, expands on convergence, and surfaces only 2 touchpoints (data-requests + end-review) to the human. Supports --self-improve for scheduled self-improvement of the C-U-B repo itself.
argument-hint: <field-or-question> [--kind research|coding|cowork] [--target <repo>] [--self-improve]
allowed-tools: Bash
---

# CUB Program

Run a PROGRAM end-to-end: decompose a FIELD, objective, or question into sub-tasks (via the kind-matched framer), drive all sub-task jobs autonomously (via cub-portfolio wave scheduler), resolve escalations in-loop without stopping for the human, expand on convergence (via cub-iteration-agent), and produce a final program report. Surfaces only two touchpoints to the human: (A) open data-requests and (B) end-of-program review.

## Inputs

Parse `$ARGUMENTS` as:

1. `field_or_question` — the FIELD, high-level question, or coding objective (required, unless `--self-improve` is given)
2. `--kind research|coding|cowork` — (optional) program kind; see Kind routing below
3. `--target <repo>` — (optional) path to the target repository root; defaults to `$PWD`
4. `--self-improve` — (optional) standing self-improvement mode; see --self-improve below

Additional inputs (prompt the user if not supplied):
- `db` — path to the CUB database (default: `cub.db` in the current directory)
- `program_id` — short slug for the program (default: `<kind>-<YYYY-MM-DD>` using today's date)
- `batch_id` — batch identifier for the initial framing run (default: `frame-<YYYY-MM-DD>` using today's date)
- `budget_max_wall_seconds` — wall-clock budget in seconds (default: 86400)
- `budget_max_subquestions` — max total sub-questions (default: 20)
- `budget_max_depth` — max dependency depth (default: 4)
- `max_concurrency` — max concurrent jobs per wave (default: 3)
- `available_sources` — comma-separated list of grounding connectors (default: none)
- `depth` — `exploratory` or `deep` (default: `exploratory`)

## Kind routing

Parse `--kind` from `$ARGUMENTS`. If no `--kind` is given, **infer** the kind:

- If `--self-improve` is given → kind is always `coding` (self-improvement is a coding program targeting the C-U-B repo)
- Else if `--target <repo>` is given AND the objective/question is build-shaped (imperative verb, mentions code, tests, features, refactor, implement, fix, add, or build) → infer `coding`
- Else → infer `research`

| `--kind` value | Framer invoked | Notes |
|---|---|---|
| `research` (or inferred) | **cub-research-framer** | Decomposes into 3–8 research sub-questions with task_type=research |
| `coding` (or inferred) | **cub-build-framer** | Decomposes into 3–8 coding tasks with task_type=coding; branch-only autonomy (see below) |
| `cowork` | **cub-cowork-framer** | Decomposes into 3–8 plain-files tasks of MIXED task_type (research/writing/diligence); plain mode — no git branch, no advance-target; workers edit files in target folder |

Pass the resolved `kind` to **cub-program-orchestrator** as the `kind` input.

**For `kind=coding` — branch-only autonomy (load-bearing):** All coding sub-tasks run on a program branch `cub-program/<program_id>` created by the build-framer. The manager merges passing sub-tasks into the program branch via `cub advance-target --into <program_branch>`. The manager NEVER merges to `main` and NEVER pushes. At Touchpoint B (end-review), the human reviews the program branch and decides when to merge to `main`.

## Procedure

Invoke the **cub-program-orchestrator** skill with the parsed inputs above.

The cub-program-orchestrator skill drives the full program autonomously:

1. **Frame** — invoke the kind-matched framer to create the program and initial sub-task jobs (skipped if already framed):
   - `research` → cub-research-framer (creates the program record via `cub program-create --kind research`)
   - `coding` → cub-build-framer (creates the program record via `cub program-create --kind coding --program-branch cub-program/<program_id>`)
2. **Drive** — use the portfolio wave scheduler (`cub portfolio-next`) to run ready jobs in parallel waves (each via cub-orchestrator → task_type-matched specialist + grounding + deep-verification + critic)
3. **Resolve in-loop** — escalated jobs are diagnosed and resolved by the manager (re-frame / try different angle / decompose / mark known-limitation); the human is NEVER interrupted for an escalation
4. **Expand on convergence** — passed jobs trigger cub-iteration-agent; on expand/iterate_deeper/reconcile, new sub-task jobs are created; on done, findings/artifacts are recorded
5. **Persist + budget** — program state kept current via `cub program-update`; framing/expanding stops at budget boundaries
6. **Final report** — when all branches are terminal, produce findings + threads + known-limitations + data-requests report for human review (Touchpoint B)

The manager comes to the human ONLY for: (A) open data-requests (`cub data-request-list`) and (B) end-of-program review. Everything else stays in-loop.

Report: program_id, kind, findings/artifacts count, open threads/workstreams, known-limitations, data-requests pending, budget summary, program branch (for coding programs).

## --self-improve: standing self-improvement mode

Usage: `/cub-program --kind coding --self-improve [--target <cub-repo>]`

This mode turns `/cub-program` into a **one-shot self-improvement invocation**: it selects ONE improvement item to make to the C-U-B repo itself, frames it as a branch-only coding program, and produces a program branch for the human to review and merge.

**ONE improvement per invocation** — do not batch multiple improvements in a single run.

### Step S1 — Identify the improvement item

Check for improvement items in this priority order:

1. **From `cub briefing --json`** — run:
   ```
   cub briefing --db <db> --json
   ```
   Look at `needs_you` for actionable items: `program_review` entries (programs awaiting end-review), `escalated` jobs needing a decision, or `drift` alerts. If any `needs_you` items exist, pick the highest-priority one and frame it as a coding improvement.

2. **From backlog file** — if `docs/superpowers/self-improve-backlog.md` exists in the C-U-B repo, read the first unchecked item as the improvement task.

3. **From general heuristics** — if no briefing items or backlog entries exist, select a well-scoped improvement: tighten a skill/command doc, add a missing test, fix a coherence gap, or close a known-limitation thread.

Choose ONE item. State clearly which item was chosen and why.

### Step S2 — Frame as a coding program targeting the C-U-B repo

- Set `kind=coding`, `--target <cub-repo>` (default: `$PWD` if it is the C-U-B repo, else the `--target` argument)
- Frame the improvement as a one-task or few-task coding program (using cub-build-framer)
- The program-orchestrator will apply **self-build mode** automatically (since target is the C-U-B repo): `max_concurrency=1`, `cub classify-changes` gating before any merge, NEVER auto-push, NEVER hot-reload own running code

**Classify-changes gate outcome (load-bearing):** Run `cub classify-changes` on each passing sub-task's diff. If it returns **infra OR unknown** paths (`review_required=true`), do NOT auto-merge — surface that sub-task for **HUMAN review**. Only an all-**feature** changeset (`review_required=false`) auto-merges to the program branch (still branch-only, never main).

### Step S3 — Produce a review branch

Run the program normally via cub-program-orchestrator with `kind=coding`. The program branch (named `cub-program/<program_id>`) is the output. Present Touchpoint B to the human: the program branch containing the improvement, ready for review and merge.

### Cadence (GATED — read before enabling)

To run `--self-improve` on a schedule, use the harness cadence commands:

```
/loop 6h /cub-program --kind coding --self-improve
```

or

```
/schedule <cron-expr> /cub-program --kind coding --self-improve
```

**IMPORTANT — enable the cadence ONLY AFTER a manual safe-demo has been reviewed:**

> **GATE:** Do NOT auto-enable the cadence. The human MUST first:
> 1. Run one `--self-improve` program manually
> 2. Review the produced program branch
> 3. Merge the branch (or confirm it is safe to auto-merge at the review step)
> 4. Explicitly confirm the self-improvement loop is safe to run on a cadence
>
> Only after this safe-demo is reviewed and confirmed should the `/loop` or `/schedule` cadence be enabled. Enabling the cadence before a reviewed safe-demo is explicitly forbidden.

This gate is load-bearing: the user's decision is that cadence must NOT be auto-enabled.

## Research default behavior (unchanged)

When invoked without `--kind` or with `--kind research`, and without `--self-improve`, `/cub-program` behaves exactly as before:
- Decomposes the field/question via cub-research-framer (task_type=research sub-questions)
- Drives via the portfolio wave scheduler with the standard research pipeline
- No program branch; findings are recorded in program state
- Reports: program_id, findings count, open threads, known-limitations, data-requests pending, budget summary
