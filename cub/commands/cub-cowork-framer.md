---
description: Frame a knowledge-work OBJECTIVE into a concrete cowork PROGRAM (mixed-task_type plain-files task DAG + program_state) on a plain-files footing, materializing all jobs with task_type per task (research/writing/diligence) ready for the program-orchestrator to drive in plain mode
argument-hint: <knowledge-work-objective> [--target <folder>]
allowed-tools: Bash
---

# CUB Cowork Framer

Frame a knowledge-work OBJECTIVE into a concrete cowork PROGRAM by decomposing it into 3–8 tasks of **MIXED task_type** (research, writing, diligence), creating a program record on a **plain-files footing** (`--kind cowork` — NO `--program-branch`), seeding open_questions, ordering the tasks topologically, synthesizing an optional file-based evidence check for each task (**NO git baseline-guard** — plain mode has no git repo), constructing a brief with the task's own `task_type`, and materializing all jobs via `cub job-create --plain --program-id <id> --deps '<json>'` ready for the program-orchestrator to drive in plain mode.

## Inputs

Parse `$ARGUMENTS` as:

1. `objective` — the knowledge-work OBJECTIVE to decompose (quoted string or path to a file)
2. `--target <folder>` — (optional) path to the target plain folder of notes/docs; defaults to `$PWD`

Additional required inputs (prompt the user if not supplied):
- `db` — path to the CUB database (default: `cub.db` in the current directory)
- `program_id` — short slug for the program (default: `cowork-<YYYY-MM-DD>` using today's date)
- `batch_id` — short batch identifier (default: `cowork-frame-<YYYY-MM-DD>` using today's date)
- `depth` — `exploratory` or `deep` (default: `exploratory`)
- `available_sources` — comma-separated list of connector names available for grounding (default: none)

## Procedure

Invoke the **cub-cowork-framer** skill with the parsed inputs above.

Follow the cub-cowork-framer skill procedure exactly:

1. **Decompose** the objective into 3–8 concrete tasks of **MIXED task_type** (research / writing / diligence — at least two distinct types), each with a goal, task_type, expected_output (named file in the target folder), files_hint, and soft `depends_on` links. Capture expansion_criteria and open_questions.

2. **Create the program** via `cub program-create --kind cowork` (NO `--program-branch` — plain mode has no git branch) and seed `open_questions` via `cub program-update --add-open-question`.

3. **Order** the tasks topologically via `cub order-tasks`.

4. For each task in order: fetch project memory; synthesize an **optional file-based evidence check** (e.g. `test -s <target>/output.md`) — **do NOT call `cub baseline-guard`**, which requires a git repo; write the brief to a staging path (`<db_dir>/<batch_id>-<task_id>.brief.json`) with `task_type` set to the task's own type; then create the job via `cub job-create --plain --brief <staging_brief_path> --program-id <program_id> --batch-id <batch_id> --deps '<deps>'` (returns `plain=true`, no branch, no base_sha).

5. **Print** the framed program summary: `program_id`, `batch_id`, task table (with task_type column), seeded `open_questions`, and `expansion_criteria`.

**Plain-files invariants:**
- `cub program-create` uses `--kind cowork` and NO `--program-branch`.
- Every `cub job-create` uses `--plain` (no git worktree created).
- NO `cub baseline-guard` calls (requires git; not available in plain mode).
- Workers edit files directly in the target folder; `cub diff` uses plain file-diff; `cub commit` is a no-op.
- `advance-target` is NOT used (no git merges).
- Connector grounding is read-only — cowork produces FILE ARTIFACTS the human uses; it never writes to any connector.

**PB4 note — proactive briefing in Cowork:** Hooks (PostToolUse, Stop) are Claude-Code-only. Cowork users get the proactive briefing by invoking `/cub-briefing` as a standalone command — it works with no hook needed. Remind users to call `/cub-briefing` periodically to surface pending data-requests or open items.

The framer FRAMES and materializes only — it does NOT drive execution and does NOT call advance-target. Hand off the `program_id` to the program-orchestrator when ready to run. The program-orchestrator drives plain-files execution (no commit, no advance-target, no program branch).

Report: total tasks framed, program_id, batch_id, task_type breakdown, open_questions seeded.
