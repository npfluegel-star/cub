---
description: Frame a high-level coding OBJECTIVE into a concrete build PROGRAM (coding-task DAG + program_state on a branch-only footing), materializing all jobs with task_type=coding ready for the program-orchestrator to drive
argument-hint: <coding-objective> [--target <repo>]
allowed-tools: Bash
---

# CUB Build Framer

Frame a high-level coding OBJECTIVE into a concrete build PROGRAM by decomposing it into 3–8 coding tasks, creating a program record on a branch-only footing (`--kind coding --program-branch cub-program/<id>`), seeding open_questions, ordering the tasks topologically, synthesizing a baseline-guarded acceptance check for each task (must fail on baseline; regenerate once if it passes; mark `check_unverified` + skip if still passes), constructing a brief with `task_type=coding`, and materializing all jobs via `cub job-create --program-id <id> --deps '<json>'` ready for the program-orchestrator.

## Inputs

Parse `$ARGUMENTS` as:

1. `objective` — the high-level coding OBJECTIVE to decompose (quoted string or path to a file)
2. `--target <repo>` — (optional) path to the target repository root; defaults to `$PWD`

Additional required inputs (prompt the user if not supplied):
- `db` — path to the CUB database (default: `cub.db` in the current directory)
- `program_id` — short slug for the program (default: `build-<YYYY-MM-DD>` using today's date)
- `batch_id` — short batch identifier (default: `frame-<YYYY-MM-DD>` using today's date)
- `depth` — `shallow` or `deep` (default: `shallow`)

## Procedure

Invoke the **cub-build-framer** skill with the parsed inputs above.

Follow the cub-build-framer skill procedure exactly:
1. Decompose the objective into 3–8 concrete coding tasks with `task_type=coding`, acceptance_criteria, files_hint, and soft `depends_on` links. Capture expansion_criteria and open_issues.
2. Compute `program_branch = cub-program/<program_id>`. Create the program via `cub program-create --kind coding --program-branch cub-program/<program_id>` and seed `open_questions` via `cub program-update --add-open-question`.
3. Order the coding tasks topologically via `cub order-tasks`.
4. For each coding task in order: fetch project memory; synthesize an acceptance `check_command` and baseline-guard it (`cub baseline-guard` must return `fails: true`; regenerate once if it passes; if still passes → mark `check_unverified` and use empty `check_command`); write the brief to a staging path (`<program_dir>/<batch_id>-<task_id>.brief.json` — NOT inside the not-yet-existent worktree) with `task_type=coding` and `program_branch`; then create the job via `cub job-create --brief <staging_brief_path> --program-id <program_id> --batch-id <batch_id> --deps '<deps>'` (job-create reads the brief from the staging path, creates the worktree, and returns `worktree_path`).
5. Print the framed program summary: `program_id`, `program_branch`, `batch_id`, coding-task table, seeded `open_questions`, and `expansion_criteria`.

The framer FRAMES and materializes only — it does NOT drive execution and does NOT call advance-target into main. Hand off the `program_id` to the program-orchestrator when ready to run. The program-orchestrator merges passing sub-task branches into the program branch via `cub advance-target --into cub-program/<program_id>`.

Report: total coding tasks framed, program_id, program_branch, batch_id, open_questions seeded.
