# Boom 3 — Specialist Society (Depth: routing) — Design

## Problem
cub dispatches one generalist worker for everything — the orchestrator hardcodes "dispatch cub-worker". The
user's work spans coding, quant research, and writing (memos) — each wants a different expert.
Route tasks to domain specialists instead of one generalist.

## Mechanism
1. **S3.1 task-type classification (brief field, no store change):** add `task_type` ∈ {coding, research,
   writing, diligence, architecture} to the brief (default `coding`). cub-do and cub-intake classify the task
   from its goal and set `task_type`. (Brief-only — the orchestrator reads it at dispatch; persisting on the job
   is a later nice-to-have.)
2. **S3.2 specialist roster:** add the two highest-value-for-the-user specialists (keep cub-worker as the coding
   default/fallback):
   - **`cub-research-analyst`** — quant/analytical/research tasks. Inherits Boom 2 **read-only grounding**
     (ToolSearch + the strict read-only guard) so it grounds on real CRM / data-provider connector data (e.g. Affinity, Harmonic).
     Emphasis: rigorous methodology, show-the-work, sanity-check figures, cite sources, flag uncertainty.
   - **`cub-writer`** — memos/prose. Emphasis: clarity, structure, the user's voice, no fluff. Read/Write/Edit/Bash.
   Each follows the worker contract (worktree, repo-relative paths, PROJECT MEMORY, acceptance criteria, stop+report).
   Register in plugin.json (agents 3 → 5).
3. **S3.3 orchestrator routing:** replace the hardcoded "dispatch cub-worker" (step 2b) with **route by
   `task_type`**: research → cub-research-analyst; writing → cub-writer; coding/architecture/diligence/unknown →
   cub-worker (fallback). The reviewer + critic are UNCHANGED (they judge any specialist's diff the same way,
   with the same principles/memory/evidence axes). cub-do/cub-intake pass `task_type` to the orchestrator.

## Reuse
The agent-definition pattern (cub/agents/*.md + plugin.json); the cub-worker contract (the specialists are
worker-shaped); Boom 2's read-only grounding (cub-research-analyst inherits it); the orchestrator 2b dispatch
(now a routed dispatch); cub-do/cub-intake brief construction; project-memory injection (all specialists get it).

## Integrity / scoping
- Routing is by `task_type` with a safe default (cub-worker). An unknown/missing task_type → cub-worker (never
  breaks). Specialists are additive; the reviewer/critic gates apply identically regardless of which agent ran.
- cub-research-analyst's grounding is the SAME strict read-only capability from Boom 2 (no new write surface).

## Testing
- task_type: cub-do/intake classify + set it (default coding); the field appears in the brief.
- roster: cub-research-analyst + cub-writer exist (worker contract + JSON-less; research-analyst has the
  read-only grounding section + ToolSearch); plugin.json lists 5 agents.
- routing: the orchestrator dispatches by task_type (research→analyst, writing→writer, else→worker); fallback on
  unknown; reviewer/critic unchanged. Coherence guard green.
- Live: a research task routes to cub-research-analyst, a coding task to cub-worker (verify the routing logic +
  the agents exist + grounding inherited).

## Out of scope
diligence/architecture specialists (start with research + writer; add later). Persisting task_type on the job
(brief-only for now). A learned router (rule-based classification for now). Deep verification (Boom 4).
