---
name: cub-portfolio
description: "Wave scheduler that drives a dependency-aware batch of jobs with independent ones running concurrently. Decomposes a spec via cub-intake (or resumes an existing batch), then loops: compute the ready set via portfolio-next, dispatch up to max-concurrency job-runner subagents IN ONE MESSAGE (superpowers:dispatching-parallel-agents), recompute the ready set as the wave returns (blocking dependents of escalated jobs transitively), and repeat until no ready or running jobs remain."
---

# CUB Portfolio — Wave Scheduler

Run a dependency-aware portfolio of jobs where independent jobs execute **concurrently** in waves. The scheduler respects the dependency DAG: a job that escalates blocks its dependents transitively; independent branches are unaffected and keep running.

## Required inputs

- `db` — path to the CUB database
- `target` — path to the target repository root (absolute)
- `spec_or_notes` — raw notes/spec to decompose (used when `batch_id` is not provided)
- `batch_id` — existing batch to resume (optional; if provided, skip intake and go straight to the loop)
- `max_concurrency` — maximum number of concurrent job-runner subagents per wave (default: 3)
- `read_concurrency` — max concurrent READ jobs per wave (research/audit/analysis/non-mutating; default: 8). Reads only gather information — they can't make conflicting decisions, so fan them out wide.
- `write_concurrency` — max concurrent WRITE jobs that touch DISTINCT targets per wave (default: `max_concurrency`). Two writes to the SAME shared target (file / type / schema / public API) are NEVER co-dispatched — serialize them across waves. **WIP cap (Little's Law + Ashby):** verification — not generation — is now the binding constraint, so cap in-flight WRITE jobs at what the VERIFIER can actually check per wave. Widening the fan-out past verifier throughput just inflates the reviewer queue (and rots context); before raising it, confirm the verifier can keep pace (Ashby: RATCHET a check or ATTENUATE the fan-out — see the `requisite_variety` monitor).

## Step 1 — Obtain a batch_id

**If `--batch-id <bid>` was provided:** use that batch_id directly; skip to Step 2.

**Otherwise:** decompose the spec/notes using the **cub-intake** skill with the following inputs:
- `db` = `<db>`
- `target` = `<target>`
- `notes` = `<spec_or_notes>`
- `batch_id` = a short slug derived from the current date and spec title (e.g. `portfolio-2026-06-22`)

`cub-intake` returns after all jobs are created (with `--deps` wiring the DAG). Capture the `batch_id` it used.

> Note: when called from cub-portfolio, cub-intake should CREATE the jobs with their deps but NOT run the orchestrator — the wave scheduler drives execution. If the intake skill runs jobs automatically, use `--batch-id <bid>` with an existing pre-created batch instead.

## Step 2 — Wave scheduler loop

Repeat until termination:

### 2a — Compute the ready set

```
cub portfolio-next --db <db> --batch-id <batch_id>
```

This returns `{"ready": [<job_id>, ...]}` — the set of jobs whose dependencies have all passed and which are currently pending (not yet running or terminal).

### 2b — Termination check

Check the portfolio status:

```
cub portfolio-status --db <db> --batch-id <batch_id>
```

**Terminate the loop** when the status shows no `ready` and no `running` jobs (i.e., every job is terminal — `passed`, `escalated`, or `blocked` — or `waiting` with no unblocked path forward). Proceed to Step 3.

### 2c — Select jobs for this wave (asymmetric: reads wide, dependent writes single-threaded)

The DAG already encodes DECLARED dependencies. This step adds the read/write asymmetry that guards against IMPLICIT conflicts — two jobs the DAG calls independent that nonetheless both mutate a shared target would make conflicting decisions if run in parallel (the "don't parallelize dependent writes" law: every parallel handoff can only lose information, and merging conflicting writes is where it breaks).

Classify each ready job as **READ** (research, audit, inventory, analysis — does not mutate repo files or shared artifacts) or **WRITE** (mutates code/config/shared state), then select:

1. **Reads:** take up to **read_concurrency** READ jobs — fan them out wide (they only gather information; they cannot conflict).
2. **Writes:** take up to **write_concurrency** WRITE jobs, subject to the hard rule — **never co-dispatch two WRITE jobs that touch the same shared target** (same file, type, schema, or public API). If two ready writes overlap, dispatch one this wave and hold the other for the next. When in doubt about overlap, serialize.
3. A wave dispatches at most `read_concurrency` reads PLUS `write_concurrency` non-overlapping writes — reads and writes run together. Remaining ready jobs are picked up in the next wave.

Default when a job's read/write nature is unclear: treat it as a WRITE (the conservative, conflict-safe choice).

### 2d — Mark selected jobs running, THEN dispatch

**Before dispatching any subagent**, the SCHEDULER marks each selected job `running`:

```
cub job-set-status --db <db> --job-id <job_id> --status running
```

Do this for EVERY job_id selected in this wave. This closes the double-run window: a job is `running` the instant it is selected, so if a job-runner crashes before it can touch the DB, `portfolio-next` will not see that job as `pending` and will not re-queue it.

After marking all selected jobs running, **dispatch ALL job-runner subagents in a single message** — this is the key concurrency primitive (superpowers:dispatching-parallel-agents). Do NOT dispatch them one at a time; every job-runner subagent for this wave must be issued in a single compound message so they run in parallel.

Each job-runner subagent receives:

- **JOB_ID**: `<job_id>`
- **DB**: `<db>`
- **TARGET**: `<target>`

And executes the following procedure for ITS job_id:

1. **Read the brief:** Load the brief from the worktree at `<worktree_path>/.cub-brief.json` (use `cub job-status --db <db> --job-id <job_id>` to locate the worktree). (The job is already `running` — the scheduler set it above; do NOT mark it running again.)

2. **Run cub-orchestrator to convergence** with:
   - `db` = `<db>`
   - `job_id` = `<job_id>`
   - `brief_path` = `<worktree_path>/.cub-brief.json`
   - `check_command` = from the brief
   - `base_sha` = from the job record
   - `max_iterations` = 5
   - `high_stakes` = per the brief (default: `false` if a check command exists; `true` for reviewer-only tasks)

   The orchestrator runs the worker→check→reviewer loop to convergence, applying the critic gate when `high_stakes` is `true`. It sets the job status to `passed` or `escalated` when done.

3. **Report outcome:** Return the terminal status (`passed` or `escalated`) and the job_id to the scheduler.

Wait for ALL job-runner subagents in this wave to return before proceeding.

### 2e — Reconcile crashed runners after the wave

After all subagents have returned, for each job_id dispatched in this wave, check its current status:

```
cub job-status --db <db> --job-id <job_id>
```

If the status is still `running` (the job-runner returned without reaching a terminal status — i.e., it crashed or was killed), the SCHEDULER marks it `escalated`:

```
cub job-set-status --db <db> --job-id <job_id> --status escalated
```

This ensures:
- The loop's no-running termination condition can be reached (a stuck `running` job would otherwise hang the scheduler forever).
- Dependents of a crashed job are correctly blocked (just as if the job had explicitly escalated).

### 2f — Recompute after the wave

After the wave returns, some jobs that were blocked or waiting may now be unblocked:
- Jobs whose dependencies all `passed` → newly `ready` (will be picked up by the next `portfolio-next` call).
- Jobs whose some dependency `escalated` → newly `blocked` (transitive: any job that depends on a blocked job is also blocked).

The `cub portfolio-next` call in the next iteration of 2a computes this automatically — do NOT manually compute the ready set; rely on the CLI.

**Invariant:** A job that escalated causes its dependents to be `blocked` (computed by `cub portfolio-next` / `cub portfolio-status`). Blocked jobs are NEVER dispatched. Independent branches (jobs with no dependency on the failed job) remain unaffected and continue through subsequent waves.

### 2g — Continue the loop

Go back to step 2a.

## Step 3 — Final report

After the loop terminates, emit a combined report:

```
cub portfolio-status --db <db> --batch-id <batch_id> --json
```

Print the rollup counts (`passed`, `escalated`, `blocked`, `waiting`, `ready`, `running`) and a per-job table:

| job_id | status | state | notes |
|--------|--------|-------|-------|
| ...    | passed / escalated / blocked | ... | last revision_instructions or escalation reason |

Summarize:
- Total passed vs escalated vs blocked
- Which branches were halted and why (the escalated job_id that caused each blocked subtree)
- Independent branches that completed successfully

## Invariants

- Wave width is capped by the read/write split (step 2c): at most `read_concurrency` READ jobs plus `write_concurrency` non-overlapping WRITE jobs per wave, and never two WRITE jobs touching the same shared target. `max_concurrency` is the default for `write_concurrency` and the fallback cap when a job's read/write nature is unknown.
- All job-runner subagents in a wave are dispatched IN A SINGLE MESSAGE (concurrent dispatch via superpowers:dispatching-parallel-agents); sequential dispatch defeats the purpose.
- **Scheduler marks jobs `running` BEFORE dispatch.** The scheduler calls `cub job-set-status --db <db> --job-id <id> --status running` for every job in the wave before issuing any subagent. A job-runner that crashes before touching the DB cannot leave a job `pending`, so `portfolio-next` will not re-queue it → no double-run.
- **Crashed runners are reconciled after the wave.** After all subagents return, the scheduler checks each dispatched job_id with `cub job-status`; any job still `running` is immediately marked `escalated` by the scheduler. This prevents the scheduler from hanging (a stuck `running` job would otherwise block the no-running termination check) and ensures dependents are correctly blocked.
- Each job runs in its own worktree (created by `cub job-create`); parallel jobs never share a worktree and do not collide.
- A failed branch (any job that escalated) halts ONLY its transitive dependents (blocked); independent branches keep running to completion.
- The ready set is ALWAYS computed by `cub portfolio-next` — never guessed manually.
- After each wave, the scheduler MUST recompute the ready set (call `cub portfolio-next` again) before dispatching the next wave; newly-unblocked jobs may have become ready.
- The loop terminates only when `portfolio-status` shows no `ready` and no `running` jobs.
- Cite only real `cub` subcommands: `portfolio-next`, `portfolio-status`, `job-set-status`, `job-status`, `job-create`. No phantom flags.
- `--batch-id` is required for both `portfolio-next` and the `portfolio-status` final report.
- `portfolio-next --db <db> --batch-id <batch_id>` returns `{"ready": [...]}`.
- `portfolio-status --db <db> --batch-id <batch_id> [--json]` returns the full rollup.
