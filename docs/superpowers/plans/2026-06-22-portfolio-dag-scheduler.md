# Portfolio DAG Scheduler — Implementation Plan (built BY cub)

> Each task: cub-worker implements (direct-edit main checkout), cub-reviewer judges, cub-critic gates.
> Spec: docs/superpowers/specs/2026-06-22-portfolio-dag-scheduler-design.md.

**Goal:** Drive a set of jobs as a dependency-aware portfolio — independent jobs run concurrently, the DAG is
respected, a failed branch halts only its dependents, all tracked with a combined view.

## Global constraints
- Pure-local deterministic scheduling primitives; ready/blocked computed from the status+deps graph, never guessed.
- Owns migration v12. Additive/backward-compat; existing 317 tests stay green. No phantom flags (coherence guard).
  Commit + push per task. Reuse: intake.order_tasks/depends_on, _MIGRATIONS, list_jobs+batch_id, cub-orchestrator
  loop, cub-intake, the critic gate, dispatching-parallel-agents.

---

### P1 — Deps persistence + ready/blocked computation  [overseer/store.py, overseer/cli.py; tests/test_cli_portfolio.py]
- Migration v12: `ALTER TABLE jobs ADD COLUMN deps TEXT` (JSON list, default effectively `[]`).
- `create_job(..., deps=None)` stores `json.dumps(deps or [])`; `get_job` and `list_jobs` return `deps` as a parsed list.
- `cub job-create` gains `--deps '<json list>'` (default `[]`); passes to create_job.
- `store.portfolio(batch_id) -> dict`: for each job in the batch compute `state` ∈ {ready, waiting, running,
  passed, escalated, blocked}: done=passed/escalated; running=status running; ready=pending & all deps passed;
  blocked=pending & (any dep escalated OR any dep blocked — transitive); waiting=pending & not ready & not blocked.
  Return `{jobs:[{id,status,deps,state}], counts:{<state>:n}}`. Add `store.ready_jobs(batch_id) -> [job_id]`.
- Tests (`tests/test_cli_portfolio.py`): v12 deps column + round-trip via create_job/get_job; job-create --deps;
  ready/blocked/waiting on DAG A→{B,C}→D (A ready; A passed → B,C ready; B,C passed → D ready; C escalated → D blocked, B unaffected); transitive block (A→B→C, A escalated → B,C blocked).

### P2 — Portfolio CLI  [overseer/cli.py; tests/test_cli_portfolio.py]
- `cub portfolio-status --db [--batch-id]` → `_p(store.portfolio(batch_id))` (all batches if no --batch-id —
  aggregate or per-batch; pick one and test it); also a readable text mode (counts + per-job id/state lines).
- `cub portfolio-next --db --batch-id` → `_p({"ready": store.ready_jobs(batch_id)})`.
- Tests: status counts + per-job state on a seeded DAG; next returns exactly the ready set; empty batch safe.

### P3 — cub-intake persists deps  [cub/skills/cub-intake/SKILL.md; tests/test_plugin_structure.py]
- The cub-intake decomposition→materialize step: when creating each job via `cub job-create`, pass
  `--deps '<json of that task's depends_on as job_ids>'` so the materialized batch carries the DAG.
- Structural test: the intake skill's job-create step includes `--deps`. Coherence guard.

### P4 — /cub-portfolio wave scheduler  [cub/skills/cub-portfolio/SKILL.md, cub/commands/cub-portfolio.md, plugin.json; tests/test_plugin_structure.py]
- New skill + command `/cub-portfolio <notes-or-spec> [--target <repo>] [--max-concurrency N]` (default N=3):
  decompose via cub-intake (or take `--batch-id`), then LOOP: `cub portfolio-next` → dispatch up to
  max-concurrency ready jobs CONCURRENTLY (superpowers:dispatching-parallel-agents — N job-runner subagents in
  ONE message; each runs the cub-orchestrator loop to convergence for its job, with the critic gate when
  high_stakes), mark each running then terminal; recompute the ready set as the wave returns (a job that
  escalated → its dependents become blocked transitively, skipped); repeat until no ready and no running jobs.
  Final combined report = `cub portfolio-status` rollup + per-job outcome.
- Register `./commands/cub-portfolio.md` in plugin.json (12 commands; bump pinned count tests strictly).
- Ground all `cub` flags vs cli.py. Structural + coherence tests: skill dispatches the ready set in parallel,
  honors max-concurrency, recomputes ready set, blocks failed branches, reports; command file + manifest count 12.

### P5 — Live verification  [append cub/VERIFICATION.md]
- Seed the A→{B,C}→D DAG (create_job with --deps); walk it deterministically: portfolio-next = [A]; mark A passed
  → next = [B,C]; mark B,C passed → next = [D]; reset + mark C escalated → portfolio-status shows D blocked, B
  branch unaffected. Record (the deterministic scheduling primitives proven; the skill's parallel dispatch is
  structural).

---

## Verification
Offline: pytest green — v12 deps round-trip, ready/blocked/waiting + transitive block, portfolio-status/next,
intake deps, scheduler skill structure + coherence, manifest 12. Live: P5 — the DAG schedules correctly through
its waves and a failure blocks exactly the downstream branch. NET: cub can drive a dependency-aware portfolio
with independent jobs running concurrently — the scale level.
