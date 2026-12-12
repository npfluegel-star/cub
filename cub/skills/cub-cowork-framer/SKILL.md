---
name: cub-cowork-framer
description: "Turns a knowledge-work OBJECTIVE into a concrete cowork PROGRAM on a plain-files footing: decomposes the objective into 3–8 PLAIN-FILES tasks of MIXED task_type (research, writing, diligence), creates a program via cub program-create --kind cowork (no program branch — plain mode has no git branch), seeds open items via cub program-update --add-open-question, orders tasks topologically via cub order-tasks, writes a brief per task (task_type declared per task; OPTIONAL file-based evidence checks — NO git baseline-guard), and materializes all jobs via cub job-create --plain --program-id --deps. The framer FRAMES and materializes; it does NOT drive execution (that is cub-program-orchestrator's job)."
---

# CUB Cowork Framer

Turn a knowledge-work OBJECTIVE (e.g. "evaluate the vertical-AI agent market for a thesis memo") into a fully materialized cowork PROGRAM on a **plain-files footing**: a program_id, a set of concrete tasks of MIXED task_type, a topological dependency DAG, and seeded open items — ready for the program-orchestrator to drive.

**Plain-files mode (cowork is ALWAYS plain):**
- No git repo required; the `target` is a plain FOLDER of notes/docs.
- `cub job-create --plain` is used for every job — no git worktree, no branch created.
- Workers edit files directly in the target folder and produce artifact files.
- `cub diff` → plain file-diff (snapshot-based); `cub commit` → no-op.
- NO `--program-branch` is passed to `cub program-create` (plain mode has no git branch).
- `advance-target` is NOT used (no git merges).
- NO git `baseline-guard` checks — cowork tasks produce file artifacts, not code that can be baseline-guarded against a git SHA.

The framer **FRAMES + materializes**; it does NOT drive execution.

**Cowork produces FILE ARTIFACTS the human uses.** All connector grounding is read-only — cowork programs never write to any connector (already enforced by the grounding guard on each dispatched specialist).

**PB4 note — proactive briefing in Cowork:** Because Claude Code hooks (PostToolUse, Stop) are available only inside Claude Code sessions, Cowork users get the proactive briefing by invoking `/cub-briefing` as a standalone command at any time. The `/cub-briefing` command works standalone — no hook needed. Cowork orchestration should remind users to call `/cub-briefing` periodically to surface any pending data-requests or open items.

## Required inputs

- `db` — path to the CUB database
- `target` — path to the target FOLDER of notes/docs (a plain folder — NOT necessarily a git repo; absolute path)
- `objective` — the knowledge-work OBJECTIVE to decompose (e.g. `"evaluate the vertical-AI agent market for a thesis memo"`)
- `program_id` — a short slug identifying this cowork program (e.g. `vert-ai-2026-06`)
- `batch_id` — a short identifier grouping all jobs created in this framing run (e.g. `cowork-2026-06-23`)
- `depth` — (optional) `exploratory` or `deep`; default `exploratory`
- `available_sources` — (optional) list of connector names available for grounding (e.g. `["Affinity", "Harmonic"]`); default `[]`
- `budget_wall` — (optional) wall-clock budget in seconds; default 86400
- `budget_tasks` — (optional) max tasks budget; default 20
- `budget_depth` — (optional) max dependency depth; default 4

## Step 1 — Decompose objective into PLAIN-FILES tasks (session reasoning)

Using session reasoning (no CLI call), read the `objective` and decompose it into **3–8 concrete tasks** of **MIXED task_type**. Cowork programs deliberately mix specialists: each task is one of `research`, `writing`, or `diligence` (the diligence type routes to cub-worker as the safe fallback). Each task is a discrete knowledge-work unit with:

- `task_id` — a short slug (e.g. `market-sizing`, `exec-memo`, `competitor-diligence`)
- `goal` — one crisp sentence stating what must be produced
- `task_type` — one of `research` | `writing` | `diligence` (MUST vary across tasks; do not set all tasks to the same type; a memo-writing task is `writing`, a market-sizing analysis is `research`, a due-diligence checklist is `diligence`)
- `expected_output` — what the deliverable looks like: a named file in the target folder (e.g. `market-sizing.md`, `thesis-memo.md`), a table, or a structured summary
- `depends_on` — list of `task_id` values this task builds on (soft deps); may be empty
- `files_hint` — list of FOLDER-RELATIVE file paths likely produced/consumed (e.g. `market-sizing.md`, `competitor-notes.md`)

Also capture at the program level:
- `open_questions` — questions that should be revisited as work arrives (1–4 items; seed the program)
- `expansion_criteria` — what findings would warrant spawning new tasks (record in session; reference when seeding open_questions)

**Decomposition rules:**

- Tasks must be MIXED in task_type: a valid cowork program has at least two distinct task_type values across its tasks.
- Every task must be completable by editing/producing files in `target`; no task should require data that does not exist.
- Tasks that depend on another task's output must list that `task_id` in `depends_on`.
- `depends_on` must form a DAG (no cycles); cyclic deps are a decomposition error — halt and ask the user to revise.
- Depth (longest dependency chain) must not exceed `budget_depth`.
- Total tasks must not exceed `budget_tasks`.
- Scope each task tightly: it should be completable in a single knowledge-work pass.
- All file paths in `files_hint` must be folder-relative (relative to `target`); absolute paths are forbidden.
- **NO git baseline-guard for any task** — cowork tasks produce plain-files artifacts; baseline-guard requires a git repo and is not used in plain mode.

## Step 2 — Create the program and seed open items

### 2a — Create the program record (NO --program-branch — plain mode)

```
cub program-create --db <db> --program-id <program_id> \
  --kind cowork \
  --budget-wall <budget_wall> \
  --budget-subquestions <budget_tasks> \
  --budget-depth <budget_depth>
```

This registers the program in the database with `status=active`, `kind=cowork`. Note: NO `--program-branch` flag is passed — cowork programs operate in plain mode with no git branch.

### 2b — Seed open_questions

For each open question captured in step 1, call:

```
cub program-update --db <db> --program-id <program_id> \
  --add-open-question "<open question text>"
```

Repeat for each open question. These seed the program's `open_questions` list and will be surfaced to the program-orchestrator as it drives execution.

## Step 3 — Order tasks topologically

Serialize the task list to JSON (array of objects with `task_id` and `depends_on` fields) and call:

```
cub order-tasks --tasks-json '<json>'
```

`cub order-tasks` returns a topologically-sorted list of `task_id` values. Use this order for all subsequent steps.

## Step 4 — Per task: construct brief and create plain job

For each task in topological order:

### 4a — Fetch project memory

```
cub memory-list --project <target> --db <db> --query "<goal>" --limit 15
```

Capture the result as `project_memory`. Include it as a **PROJECT MEMORY** note in the brief so the specialist benefits from prior recorded decisions for this project. (If the list is empty, omit the project_memory field.)

### 4b — Construct the job_id

```
job_id = <batch_id>-<task_id>
```

Each dependency `dep_task_id` in `depends_on` maps to a dep `job_id` using the same scheme: `<batch_id>-<dep_task_id>`. Build a JSON array of those dep job_ids: `dep_job_ids_json`.

### 4c — Synthesize an optional file-based evidence check (session reasoning)

Using session reasoning, write a shell command that, when run from the target folder root, exits 0 if and only if the task's expected output file exists and contains meaningful content. The check must be:
- Deterministic and side-effect-free
- File-based: check for the presence and non-emptiness of the expected output file(s) in `target`
- NOT a git baseline-guard — NO `cub baseline-guard` call; plain mode has no git repo to guard against

**OPTIONAL:** If a meaningful file-presence/content check can be synthesized (e.g. `test -s <target>/thesis-memo.md`), store it as `check_command`. If the task produces no deterministic file output (e.g. it updates multiple amorphous notes), set `check_command` to `""` and the cub-reviewer will govern alone.

Store the check as:

```json
{"check_command": "<shell command or empty string>"}
```

**Note:** Do NOT call `cub baseline-guard` — that command requires a git repo. In plain mode, the file-presence check serves as the acceptance signal.

### 4d — Write the brief to a staging path

Write the brief to a staging path in the `db` directory (which already exists):

```
staging_brief_path = <db_dir>/<batch_id>-<task_id>.brief.json
```

Where `<db_dir>` is the directory containing the CUB database. Write the brief file at `staging_brief_path` with:

```json
{
  "job_id": "<job_id>",
  "batch_id": "<batch_id>",
  "program_id": "<program_id>",
  "goal": "<task goal>",
  "acceptance_criteria": ["<expected_output description>"],
  "check_command": "<check_command or empty string>",
  "files_hint": ["<folder-relative file paths>"],
  "constraints": [
    "folder-relative paths only — never absolute paths",
    "produce file artifacts in the target folder; do not write outside it",
    "grounding is read-only — never write to any connector",
    "plain mode: no git commits, no worktree branches; edit files directly in target"
  ],
  "working_directory": "<target>",
  "project_memory": "<project_memory>",
  "available_sources": ["<available_sources list>"],
  "task_type": "<research|writing|diligence>"
}
```

### 4e — Create the plain job record

With the brief already written to `staging_brief_path`, call:

```
cub job-create --db <db> --job-id <job_id> --brief <staging_brief_path> \
  --batch-id <batch_id> --program-id <program_id> \
  --plain \
  --deps '<dep_job_ids_json>' --status pending
```

Where `<dep_job_ids_json>` is a JSON array of dep job_ids (e.g. `["cowork-2026-06-23-market-sizing"]`), or `'[]'` if the task has no dependencies.

The `--plain` flag signals plain mode: no git worktree is created, no branch is issued. The job's `working_directory` is the `target` folder itself. `cub job-create --plain` returns:
- `job_id`
- `plain: true`
- `worktree_path` = `<target>` (the folder itself)
- `branch: null`
- `base_sha: null`

## Step 5 — Output the framed cowork program

After all tasks have been processed, print a summary table:

| task_id | job_id | task_type | depends_on | status |
|---------|--------|-----------|------------|--------|
| ...     | ...    | research/writing/diligence | ... | pending |

Also print:
- `program_id` — the created program identifier
- `batch_id` — the shared batch identifier for all jobs
- `open_questions` — the seeded open questions
- `expansion_criteria` — the criteria captured in step 1 (for reference by the program-orchestrator)
- `target` — the plain folder path

The program is now **framed**: the program_id and all task jobs are materialized in `db`, ordered by their dependency DAG, with `status=pending` and `plain=true`. The **cub-program-orchestrator** will pick them up and drive execution in plain mode (no git commits, no advance-target, no program branch).

## Invariants

- Every job created in a single framing run shares the same `batch_id` and `program_id`.
- Tasks are MIXED in task_type: at least two distinct task_type values (research, writing, diligence) must appear across the task set.
- Each task declares its own `task_type`; the program-orchestrator routes each job to the right specialist (research→cub-research-analyst, writing→cub-writer, diligence→cub-worker).
- `depends_on` forms a DAG (no cycles); cyclic deps are a decomposition error — halt and ask the user to revise.
- `cub program-create` must include `--kind cowork` and must NOT include `--program-branch` (plain mode has no git branch).
- `cub job-create` must include `--plain`, `--deps '<dep_job_ids_json>'`, `--program-id <program_id>`, `--batch-id <batch_id>`, and `--status pending`; dep job_ids are derived from `depends_on` using the `<batch_id>-<task_id>` scheme.
- NO `cub baseline-guard` call — plain mode has no git repo; file-presence checks replace baseline-guard.
- The framer FRAMES and materializes only; it does NOT run/drive any jobs, does NOT call any orchestrator loop, does NOT call `advance-target` — that is the program-orchestrator's responsibility.
- The stable `<target>` path is used as `--project` for `cub memory-list` (not any ephemeral path).
- All `files_hint` paths must be folder-relative; absolute paths are forbidden.
- Connector grounding is read-only — never write to any connector.
