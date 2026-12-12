# Parallel / Portfolio Runs — DAG-Aware Scheduler (Design)

## Context
CUB runs one job at a time. The next scale level: drive a SET of jobs as a portfolio where the **dependency
DAG is respected** and independent jobs run **concurrently**, tracked with a combined view. `intake.order_tasks`
already topologically orders tasks from `TaskSpec.depends_on`, but deps are NOT persisted on jobs and execution
is sequential. This adds: per-job dependency persistence, a deterministic ready/blocked computation, portfolio
status CLI, and a wave-based parallel scheduler skill. Built BY cub (worker→reviewer→critic).

## Layers

### Deterministic (cub CLI / store) — the schedulable primitives
- **Persist deps.** Migration v12: `jobs.deps TEXT` (JSON list of job_ids this job depends on, default `[]`).
  `create_job(..., deps=None)` stores `json.dumps(deps or [])`; `get_job`/`list_jobs` return `deps` parsed.
  `cub job-create` gains `--deps '<json list>'`; `cub-intake` passes each task's `depends_on` when materializing.
- **Ready / blocked computation** (over a batch's status+deps graph):
  - **done** = status in {passed, escalated} (terminal). **running** = status running.
  - **ready** = status pending AND every dep is `passed`.
  - **blocked** = status pending AND some dep is `escalated` OR some dep is itself blocked (transitive — a
    failed branch halts everything downstream).
  - **waiting** = status pending, not ready, not blocked (deps still in progress).
  `store` exposes a `portfolio(batch_id) -> {jobs:[{id,status,deps,state}], counts:{...}}` rollup + a
  ready-set helper. Pure-local, deterministic.
- **CLI:** `cub portfolio-status --db [--batch-id]` (the rollup: counts {pending/ready/waiting/running/passed/
  escalated/blocked} + per-job {id, status, deps, state}; all batches if no --batch-id); `cub portfolio-next
  --db --batch-id` (the ready-set job_ids — what to launch now).

### Execution (skill) — the wave scheduler
- **`/cub-portfolio <notes-or-spec> [--target <repo>] [--max-concurrency N]`**: decompose via cub-intake into a
  batch with deps (or take an existing `--batch-id`), then loop:
  1. `cub portfolio-next` → the ready set.
  2. Dispatch up to **max-concurrency** ready jobs CONCURRENTLY (superpowers:dispatching-parallel-agents — N
     job-runner subagents in ONE message). Each job-runner runs that job's full **cub-orchestrator loop to
     convergence** (worker→check→reviewer→**critic gate** when high_stakes), marking the job running then
     terminal. Independent jobs thus run in parallel.
  3. As the wave returns, recompute the ready set (newly-unblocked jobs become ready; a job that escalated marks
     its dependents **blocked** transitively — they're skipped, not run).
  4. Repeat until no ready and no running jobs remain.
  - **Combined report:** per-job passed/escalated/blocked + the portfolio-status rollup. A failed branch halts
    only its dependents; independent branches complete.
- Register `/cub-portfolio` (12th command).

## Concurrency model
In the "cub as Claude Code" model the main session is the scheduler; parallelism = dispatching multiple
job-runner subagents in a single message (dispatching-parallel-agents). max-concurrency caps the wave width
(default e.g. 3) to bound cost/contention. Each job runs in its OWN worktree (cub-orchestrator already creates
one per job via job-create), so parallel jobs don't collide. (Self-modifying cub tasks still use direct-edit,
but portfolio targets are normal repos → worktrees are correct here.)

## Reuse
`intake.order_tasks`/`depends_on` (DAG already understood at decompose time); `_MIGRATIONS`; `list_jobs` +
`batch_id`; the cub-orchestrator loop (run per job by a job-runner); cub-intake decomposition; the critic gate;
`_p(json)` + CLI patterns; dispatching-parallel-agents.

## Error handling / integrity
- Pure-local deterministic scheduling primitives; the ready/blocked graph is computed, never guessed.
- Transitive blocking: a failed dep halts the whole downstream branch; independent branches are unaffected.
- Cycle guard: reuse order_tasks' unknown-dep / cycle detection; a cyclic batch errors at intake, not at run.
- max-concurrency bounds parallelism; a job-runner failure = that job escalated (its branch blocks), portfolio continues.

## Testing
- Migration v12 + deps round-trip on create_job/get_job; `job-create --deps`.
- ready/blocked/waiting computation on a DAG (A→{B,C}→D): A ready first; after A passed, B&C ready; after both
  passed, D ready; if C escalated, D (and any C-dependents) blocked, B-branch unaffected.
- `portfolio-status` counts + per-job state; `portfolio-next` returns exactly the ready set; empty/no-batch safe.
- cub-intake persists deps (a decomposed spec's jobs carry depends_on).
- skill structural + coherence: `/cub-portfolio` dispatches the ready set in parallel (max-concurrency),
  recomputes, blocks failed branches, reports; real flags only.
- Live: seed the A→{B,C}→D DAG; verify portfolio-next/status progress through the waves + a failure blocks the branch.

## Out of scope
Cross-machine / true OS-process parallelism (it's subagent-wave concurrency). Dynamic re-planning of the DAG
mid-run. Priity scheduling beyond ready-set + max-concurrency. The fine-tune milestone.
