---
description: Decompose notes or a spec into ordered CUB jobs and drive each through the orchestrator
argument-hint: <notes_path_or_text> <target_repo_path>
allowed-tools: Bash
---

# CUB Intake

Run the **cub-intake** skill on the inputs from `$ARGUMENTS`.

## Inputs

Parse `$ARGUMENTS` as two space-separated values:

1. `notes` — path to a notes/spec file (or quoted raw text if no file path)
2. `target` — absolute path to the target repository root

If either value is missing, ask the user before proceeding.

Additional required inputs (prompt the user if not supplied):
- `db` — path to the CUB database (default: `cub.db` in the current directory)
- `batch_id` — short batch identifier (default: `intake-<YYYY-MM-DD>` using today's date)

## Procedure

Invoke the **cub-intake** skill with the parsed inputs above.

Follow the cub-intake skill procedure exactly: decompose the notes into discrete tasks, write brief files, guard each check against the baseline, materialize jobs in the database, and drive each job through the cub-orchestrator skill in dependency order. Halt dependent tasks when a blocking task fails.

Report the batch summary: total tasks created, tasks passed, tasks escalated or failed, and the batch_id.
