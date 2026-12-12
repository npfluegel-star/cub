---
description: Run a dependency-aware portfolio of jobs as concurrent waves — independent jobs execute in parallel, failed branches block only their dependents
argument-hint: <spec-or-notes> [--target <repo>] [--max-concurrency N]
allowed-tools: Bash
---

# CUB Portfolio

Drive a dependency-aware batch of jobs with independent ones running **concurrently** via a wave scheduler. Decomposes a spec or notes into jobs (via cub-intake), then dispatches independent jobs as parallel subagents in waves, respecting the dependency DAG.

## Inputs

Parse `$ARGUMENTS` as:

- The spec or notes describing the work to decompose (required, unless `--batch-id` is provided)
- `--target <repo>` (optional) — path to the target repository; defaults to `$PWD` if not provided
- `--max-concurrency N` (optional) — maximum number of concurrent job-runner subagents per wave; defaults to 3
- `--batch-id <bid>` (optional) — resume an existing batch instead of decomposing new notes

If `$ARGUMENTS` is empty and no `--batch-id` is provided, ask the user: "Please provide a spec or notes for the portfolio, or pass --batch-id to resume an existing batch." before proceeding.

## Procedure

Invoke the **cub-portfolio** skill with the parsed inputs:

```
/cub-portfolio $ARGUMENTS
```

The cub-portfolio skill handles:

1. Decomposing the spec/notes via **cub-intake** into a batch with dependency edges (or resuming an existing batch via `--batch-id`)
2. Looping: `cub portfolio-next` → dispatch up to `max-concurrency` ready jobs CONCURRENTLY (all in one message, per superpowers:dispatching-parallel-agents) → each job-runner runs the **cub-orchestrator** loop to convergence → recompute the ready set as the wave returns
3. Blocking dependents of any escalated job (failed branch halts only its downstream; independent branches keep going)
4. Repeating until no ready or running jobs remain
5. Reporting: `cub portfolio-status` rollup + per-job outcome (passed/escalated/blocked)

Pass the full `$ARGUMENTS` string to the skill so it can extract all flags.
