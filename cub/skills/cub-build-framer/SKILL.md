---
name: cub-build-framer
description: "Turns a high-level coding OBJECTIVE into a concrete build PROGRAM: decomposes the objective into 3–8 concrete coding tasks (a DAG of tasks), creates a program on a branch-only footing via cub program-create --kind coding --program-branch, seeds open_questions via cub program-update --add-open-question, orders tasks topologically via cub order-tasks, synthesizes a baseline-guarded acceptance check per task, and materializes all jobs under a shared program_id and batch_id using cub job-create --program-id --deps. The framer FRAMES and materializes; it does NOT drive execution (that is cub-program-orchestrator's job). Sub-task worktrees will branch off the program branch when driven."
---

# CUB Build Framer

Turn a high-level coding OBJECTIVE into a fully materialized build PROGRAM: a program_id, a program branch (`cub-program/<program_id>`), a set of concrete coding-task jobs (each `task_type=coding`), a topological dependency DAG, and seeded `open_questions` — ready for the program-orchestrator to drive.

The framer **FRAMES + materializes**; it does NOT drive execution. Sub-task worktrees branch off the program branch (branch-only autonomy), not off main. The program-orchestrator merges passing tasks into the program branch (never main directly).

## Required inputs

- `db` — path to the CUB database
- `target` — path to the target repository root (absolute; the stable project key)
- `objective` — the high-level coding OBJECTIVE to decompose (e.g. `"add OAuth login + session management"`)
- `program_id` — a short slug identifying this build program (e.g. `oauth-2026-06`)
- `batch_id` — a short identifier grouping all jobs created in this framing run (e.g. `build-2026-06-23`)
- `depth` — (optional) `shallow` or `deep`; default `shallow`
- `budget_wall` — (optional) wall-clock budget in seconds; default 86400
- `budget_tasks` — (optional) max tasks budget; default 20
- `budget_depth` — (optional) max dependency depth; default 4

## Step 1 — Decompose objective into coding tasks (session reasoning)

Using session reasoning (no CLI call), read the `objective` and decompose it into **3–8 concrete coding tasks**. Each coding task is a discrete implementable unit with:

- `task_id` — a short slug (e.g. `add-session-middleware`)
- `goal` — one crisp sentence stating what must be implemented
- `acceptance_criteria` — bullet list of conditions the implementation must satisfy
- `depends_on` — list of `task_id` values that must pass before this task can run (soft deps; may be empty)
- `files_hint` — list of repo-relative file paths likely to be touched (best-effort; e.g. `src/auth/middleware.py`)
- `task_type` — always `coding` for all tasks in a build program

Also capture at the program level:
- `open_issues` — open questions or risks that should be revisited as tasks complete (1–4 items; seed the program)
- `expansion_criteria` — what outcomes would warrant spawning additional tasks (record in session; reference when seeding open_questions)

**Decomposition rules:**

- Every task must be implementable with the code in `target`; no task should require external data that does not exist
- Tasks that depend on another task's output must list that `task_id` in `depends_on`
- `depends_on` must form a DAG (no cycles)
- Depth (longest dependency chain) must not exceed `budget_depth`
- Total tasks must not exceed `budget_tasks`
- Scope each task tightly: it should be completable in a single coding pass
- All file paths in `files_hint` must be repo-relative (e.g. `src/auth/session.py`); absolute paths are forbidden

## Step 2 — Create the program on a program branch

### 2a — Compute the program branch

```
program_branch = cub-program/<program_id>
```

The program branch is created off the target's main branch. All sub-task worktrees will branch off this program branch when driven. The program-orchestrator merges passing sub-task branches into the program branch (not into main directly).

### 2b — Create the program record

```
cub program-create --db <db> --program-id <program_id> \
  --kind coding \
  --program-branch cub-program/<program_id> \
  --budget-wall <budget_wall> \
  --budget-subquestions <budget_tasks> \
  --budget-depth <budget_depth>
```

This registers the program in the database with `status=active`, `kind=coding`, and the program branch recorded for branch-only autonomy.

### 2c — Seed open_questions

For each open issue captured in step 1, call:

```
cub program-update --db <db> --program-id <program_id> \
  --add-open-question "<open issue text>"
```

Repeat for each open issue. These seed the program's `open_questions` list and will be surfaced to the program-orchestrator as it drives execution.

## Step 3 — Order coding tasks topologically

Serialize the task list to JSON (array of objects with `task_id` and `depends_on` fields) and call:

```
cub order-tasks --tasks-json '<json>'
```

`cub order-tasks` returns a topologically-sorted list of `task_id` values. Use this order for all subsequent steps.

## Step 4 — Per task: synthesize check, baseline-guard, and create job

For each coding task in topological order:

### 4a — Fetch project memory

```
cub memory-list --project <target> --db <db> --query "<goal>" --limit 15
```

Capture the result as `project_memory`. Include it as a **PROJECT MEMORY** note in the brief so the coding worker benefits from prior recorded decisions and conventions for this repo. (If the list is empty, omit the project_memory field.)

### 4b — Construct the job_id

```
job_id = <batch_id>-<task_id>
```

Each dependency `dep_task_id` in `depends_on` maps to a dep `job_id` using the same scheme: `<batch_id>-<dep_task_id>`. Build a JSON array of those dep job_ids: `dep_job_ids_json`.

### 4c — Synthesize an acceptance check (session reasoning)

Using session reasoning, write a shell command that, when run from the repo root, exits 0 if and only if the coding task's acceptance criteria are satisfied. The check must be deterministic, side-effect-free, and not require network access. For coding tasks, prefer a `pytest` or `test` invocation that exercises the new behavior.

Store the check as `check_json`:

```json
{"check_command": "<shell command>", "test_files": {}}
```

**If no meaningful code check can be synthesized** (e.g. the task is purely structural), set `check_json` to `{}` and proceed; the cub-reviewer will govern alone.

### 4d — Baseline-guard the check (if check_command present)

If `check_json` contains a `check_command`, run:

```
cub baseline-guard --target <target> --check-json '<check_json>'
```

The command must return `fails: true` — meaning the check currently fails on the baseline before any worker changes. If `fails: false`, regenerate the check once using session reasoning (tighten the acceptance criteria or add a stronger assertion). Re-run `cub baseline-guard` with the new check. If it still returns `fails: false`, mark the task as `check_unverified`, set `check_command` to empty string in the brief, and continue.

### 4e — Write the brief to a staging path

Before calling `cub job-create`, write the brief to a staging path that does NOT depend on the worktree (which does not yet exist). Use:

```
staging_brief_path = <program_dir>/<batch_id>-<task_id>.brief.json
```

Where `<program_dir>` is a directory that already exists (e.g. the directory containing the CUB database, or a temp directory). Write the brief file at `staging_brief_path` with:

```json
{
  "job_id": "<job_id>",
  "batch_id": "<batch_id>",
  "program_id": "<program_id>",
  "program_branch": "cub-program/<program_id>",
  "goal": "<coding task goal>",
  "acceptance_criteria": ["<acceptance criteria bullets>"],
  "check_command": "<check_json.check_command or empty string>",
  "files_hint": ["<repo-relative file paths>"],
  "constraints": [
    "repo-relative paths only — never absolute paths",
    "do not install new dependencies without explicit permission",
    "do not modify acceptance-check test files",
    "branch-only: the program-orchestrator merges passing branches into cub-program/<program_id>, never into main directly"
  ],
  "working_directory": "<to be filled in after job-create>",
  "project_memory": "<project_memory>",
  "available_sources": [],
  "task_type": "coding"
}
```

### 4f — Create the job record

With the brief already written to `staging_brief_path`, call:

```
cub job-create --db <db> --job-id <job_id> --brief <staging_brief_path> \
  --batch-id <batch_id> --program-id <program_id> \
  --deps '<dep_job_ids_json>' --status pending \
  --oracle-files-json '<check_json_test_files>'
```

Where `<dep_job_ids_json>` is a JSON array of dep job_ids (e.g. `["build-2026-06-23-add-auth-middleware"]`), or `'[]'` if the task has no dependencies.

`--oracle-files-json '<check_json_test_files>'` passes the `test_files` dict from `check_json` (a `{path: contents}` JSON object). `cub job-create` freezes the oracle at this point: it computes sha256 of each file's contents and stores them on the job so `cub oracle-verify` can detect tampering later. If `check_json.test_files` is empty (`{}`), pass `'{}'` — `job-create` will skip the freeze gracefully (no oracle, reviewer governs alone for that task).

`cub job-create` reads the brief from `staging_brief_path`, creates a git worktree branched from the current HEAD of `target` (which is the program branch), registers the job in the database with its dependency edges and `program_id`, and returns:
- `worktree_path` — absolute path to the new worktree
- `base_sha` — the git commit SHA the worktree branched from
- `branch` — the worktree branch name

Capture `worktree_path`, `base_sha`, and `branch`. Optionally update the brief's `working_directory` field with `worktree_path` for the worker's benefit.

## Step 5 — Output the framed build program

After all coding tasks have been processed, print a summary table:

| task_id | job_id | depends_on | check_status | status |
|---------|--------|------------|--------------|--------|
| ...     | ...    | ...        | verified / check_unverified | pending |

Also print:
- `program_id` — the created program identifier
- `program_branch` — `cub-program/<program_id>`
- `batch_id` — the shared batch identifier for all jobs
- `open_questions` — the seeded open issues
- `expansion_criteria` — the criteria captured in step 1 (for reference by the program-orchestrator)

The program is now **framed**: the program_id and all coding-task jobs are materialized in `db`, ordered by their dependency DAG, with `status=pending`. The **cub-program-orchestrator** will pick them up and drive execution from here. When a task passes, the program-orchestrator calls `cub advance-target --target <target> --branch <branch> --into cub-program/<program_id>` to merge into the program branch (never directly into main).

## Invariants

- Every job created in a single framing run shares the same `batch_id` and `program_id`.
- All coding-task jobs have `task_type=coding`.
- `depends_on` forms a DAG (no cycles); cyclic deps are a decomposition error — halt and ask the user to revise.
- `cub program-create` must include `--kind coding` and `--program-branch cub-program/<program_id>`.
- `cub job-create` must include `--deps '<dep_job_ids_json>'`, `--program-id <program_id>`, `--batch-id <batch_id>`, and `--status pending`; dep job_ids are derived from `depends_on` using the `<batch_id>-<task_id>` scheme.
- `cub baseline-guard` must return `fails: true` before any job is created with a `check_command`; this prevents trivially passing checks.
- A task marked `check_unverified` is created with an empty `check_command`; the reviewer governs alone for that task.
- The framer FRAMES and materializes only; it does NOT run/drive any jobs, does NOT call any orchestrator loop, and does NOT call `advance-target` into main — that is the program-orchestrator's responsibility.
- The stable `<target>` path is used as `--project` for `cub memory-list` (not the ephemeral `worktree_path`).
- All `files_hint` paths must be repo-relative; absolute paths are forbidden.
