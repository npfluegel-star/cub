# Autonomous Research Program Manager (the agent-of-agents) — Design

## Problem
cub runs stop at 5–45 min because **every hard spot escalates to the human.** Exploration mapped 11
stop/escalation points (stall, drift, "stuck", max_iterations budget, critic-fail-at-budget, check_unverified,
baseline-guard error, missing-data); 1–8 all route to the human. The user wants near-autonomous **multi-week
research programs**: give a complex question or a FIELD, release the agents, they "just go" — asking questions /
finding issues, but feeding those **back into the loop**, with an **agent driving the other agents**. Human in
the loop ONLY for (A) dataset/API-key access and (B) end-of-iteration review + expand.

## The seam
The existing escalation machinery (everything → `escalated`) is the interception point. Replace
"escalate to HUMAN" with "escalate to the MANAGER," which resolves in-loop and surfaces to the human only for
the two touchpoints. Reuses everything: portfolio scheduler, memory, read-only grounding, deep-verification,
specialists+routing, briefing, the orchestrator loop, durability/compaction.

## Architecture (the loop)
1. **FRAME** — `cub-research-framer` (top-down; intake today is bottom-up only): field/high-level question →
   research program = sub-questions DAG (soft deps) + expansion criteria + budgets → a `program_state` row + a
   `task_type=research` batch under a `program_id`.
2. **DRIVE** — `cub-program-orchestrator` (above cub-orchestrator): drive sub-questions in parallel via the
   portfolio scheduler; each runs the per-task orchestrator (research-analyst + read-only grounding +
   deep-verification + critic gate).
3. **RESOLVE-IN-LOOP** — a sub-task escalation (stall/drift/stuck/budget/ambiguity) goes to the MANAGER, not the
   human: re-frame the sub-question, try a different angle/method, decompose further, or mark a
   known-limitation / open-thread and continue. The per-task orchestrator still records the escalation; the
   manager consumes it.
4. **EXPAND** — `cub-iteration-agent` (new specialist): on convergence (state=done, low est_marginal_gain),
   decide done / expand (new sub-questions) / iterate-deeper / reconcile-contradiction → spawn new jobs
   mid-program (the program grows). Bounded by budgets + marginal-gain.
5. **PAUSE-FOR-DATA (touchpoint A)** — new branch-scoped status `paused_awaiting_data`: a sub-task missing a
   dataset/API key records a **data-request** and pauses ONLY that branch (siblings keep running); surfaced in
   the briefing; human provides data/key → resume.
6. **PERSIST** — `program_state` (program_id → question/field, open_questions, findings, threads,
   iteration_history, budgets, status) across sessions/weeks; `program_id` links batches; `memory_notes`
   (kind=research_thread) for findings/threads; compaction-survival + briefing carry it forward.
7. **SURFACE (touchpoint B)** — the briefing surfaces ONLY data-requests + review/expand decisions + program
   health. Auto-expand within budget; surface a review at program/budget/convergence boundaries.
8. **GUARDRAILS** — program budgets (wall-clock / breadth / depth / cost) + the critic + deep-verification per
   task + program-health/drift → bounded autonomy (the user's rule: don't let errors compound). The manager
   NEVER does an irreversible/outward action autonomously; data access + review stay human.

## Build (sequenced; each independently shippable)
- **PM1** program_state store + budgets + program_id on jobs + `cub program-*` CLI.
- **PM2** `cub-research-framer` skill+command (field → sub-questions DAG + program).
- **PM3** needs-data branch-scoped pause (data-request + `paused_awaiting_data` + portfolio/worker/briefing wiring + resume).
- **PM4** `cub-iteration-agent` (post-convergence expand/stop/iterate/reconcile) + wiring.
- **PM5** `cub-program-orchestrator` skill+command — the outer loop: frame→drive→resolve-in-loop→expand→persist→
  budgets→surface-2-touchpoints→loop→final report.
- **PM6** briefing + dashboard program view (health + the 2 touchpoints).
- **PM7** live verification.

## Scope-out: Team scale (DESIGN ONLY — not built now)
Multiple people's cub collaborating: a **shared program store** (program_state/memory/principles synced to a
shared db/service) with per-user vs shared scoping; **collaborative programs** (several people's agents driving
sub-questions of one program via the portfolio DAG); sharing findings/principles/memory across a team while
preserving the project-scoping + gold/agreement integrity invariants; access control + attribution (who graded/
adjudicated). Reuse: program_id, memory project-scoping, the gold-only-from-human integrity. Build later.

## Deferred: model routing
A per-step model-tier decision at the orchestrator/agent dispatch (cheap model for classification/easy steps,
opus for hard reasoning/review/critic), with a tier hint per task_type/step. Deferred (user on Max 20x now);
note the seam at PM5's dispatch; revisit when cost matters.

## Integrity / guardrails (load-bearing)
- The manager resolves in-loop but is BOUNDED by program budgets (wall-clock/breadth/depth/cost) — autonomy can
  never run unbounded.
- Per-task quality gates (critic + deep-verification) still apply to every sub-question — autonomy does not lower
  the quality bar.
- The only human touchpoints are data-access + review; the manager performs NO irreversible/outward action on
  its own (grounding stays read-only; no sends/writes to real systems).
- A genuinely-stuck core question the manager can't resolve becomes a recorded known-limitation/open-thread,
  surfaced at the end-review (not a mid-run human interrupt) — per the user's explicit "only data + end review".

## Testing
Offline per task: program_state round-trip + budgets; framer decomposition; needs-data branch-scoped pause +
resume (siblings unaffected); iteration-agent expand/stop contract; program-orchestrator escalation-resolution +
budget enforcement; briefing program view. Live (PM7): a field runs as an autonomous program — resolves a hard
spot in-loop, pauses one branch for data while another continues, expands on convergence, persists across the
session, surfaces ONLY the two touchpoints.

## Out of scope
Team scale (design note above) · model routing (deferred) · the fine-tune (gated on data) · any
irreversible/outward autonomous action.
