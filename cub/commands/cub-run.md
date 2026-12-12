---
description: Run the cub-orchestrator skill on a brief — autonomous worker→reviewer loop until pass or escalate
argument-hint: <brief_path>
allowed-tools: Bash
---

# CUB Run

Run the **cub-orchestrator** skill on the brief at `$ARGUMENTS`.

## Inputs

Parse `$ARGUMENTS` as a single value: the path to the brief file.

If `$ARGUMENTS` is empty, ask the user for the brief path before proceeding.

## Procedure

Invoke the **cub-orchestrator** skill with:

- `brief_path` = `$ARGUMENTS`
- `db` = `cub.db` (in the current working directory, unless the brief specifies otherwise)
- `job_id` = derived from the brief filename (strip path and extension, e.g. `feat-auth-001`)
- `base_sha` = !`git rev-parse HEAD`
- `max_iterations` = 5 (default)

Read the brief file to extract `check_command` (the CHECK COMMAND field) before dispatching the orchestrator.

Follow the cub-orchestrator skill procedure exactly: create the job, run the iteration loop, dispatch cub-worker and cub-reviewer subagents, record iterations, and stop on pass or escalate.

Report the final status (passed / escalated), total iterations run, and the last reviewer verdict.
