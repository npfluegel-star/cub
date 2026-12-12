---
name: cub-research-framer
description: "Turns a FIELD or a high-level question into a concrete research PROGRAM: decomposes the field into 3–8 concrete sub-questions (a DAG of research tasks), seeds program_state via cub program-create and cub program-update, orders the sub-questions topologically, constructs a brief for each with task_type=research, and materializes all jobs under a shared program_id and batch_id. The framer FRAMES and materializes; it does NOT drive execution (that is cub-program-orchestrator's job)."
---

# CUB Research Framer

Turn a high-level FIELD or question into a fully materialized research PROGRAM: a program_id, a set of concrete sub-question jobs (each `task_type=research`), a topological dependency DAG, and seeded `open_questions` — ready for the program-orchestrator (PM5) to drive.

The framer **FRAMES + materializes**; it does NOT drive execution.

## Required inputs

- `db` — path to the CUB database
- `target` — path to the target repository root (absolute; the stable project key)
- `field_or_question` — the FIELD or high-level question to decompose (e.g. `"second-order effects of AI on credit underwriting"`)
- `program_id` — a short slug identifying this research program (e.g. `ai-credit-2026-06`)
- `batch_id` — a short identifier grouping all jobs created in this framing run (e.g. `frame-2026-06-23`)
- `depth` — (optional) `exploratory` or `deep`; default `exploratory`
- `available_sources` — (optional) list of connector names available for grounding (e.g. `["Affinity", "Harmonic"]`); default `[]`
- `budget_wall` — (optional) wall-clock budget in seconds; default 86400
- `budget_subquestions` — (optional) max sub-questions budget; default 20
- `budget_depth` — (optional) max dependency depth; default 4

## Step 1 — Decompose field into sub-questions (session reasoning)

Using session reasoning (no CLI call), read the `field_or_question` and decompose it into **3–8 concrete sub-questions**. Each sub-question is a discrete research task with:

- `task_id` — a short slug (e.g. `credit-model-shifts`)
- `goal` — one crisp sentence stating the sub-question and what must be answered
- `expected_evidence` — what the deliverable looks like: a table, a quantified finding, a structured summary, etc.
- `depends_on` — list of `task_id` values that this sub-question builds on (soft deps — a sub-question may depend on another's findings); may be empty
- `task_type` — always `research` for all sub-questions in this program

Also capture at the program level:
- `open_questions` — questions that should be revisited as findings arrive (1–4 items; seed the program)
- `expansion_criteria` — what findings would warrant spawning new sub-questions (record in session; you will reference these when seeding open_questions)

**Decomposition rules:**

- Every sub-question must be answerable with publicly available data or the connectors in `available_sources`; no sub-question should require data that does not exist
- Sub-questions that depend on another's findings must list that `task_id` in `depends_on`
- `depends_on` must form a DAG (no cycles)
- Depth (longest dependency chain) must not exceed `budget_depth`
- Total sub-questions must not exceed `budget_subquestions`
- Scope each sub-question tightly: it should be completable in a single research pass

## Step 2 — Create the program and seed open_questions

### 2a — Create the program record

```
cub program-create --db <db> --program-id <program_id> \
  --question "<field_or_question>" \
  --field "<field_or_question>" \
  --budget-wall <budget_wall> \
  --budget-subquestions <budget_subquestions> \
  --budget-depth <budget_depth>
```

This registers the program in the database with `status=active`.

### 2b — Seed open_questions

For each open question captured in step 1, call:

```
cub program-update --db <db> --program-id <program_id> \
  --add-open-question "<open question text>"
```

Repeat for each open question. These seed the program's `open_questions` list and will be surfaced to the program-orchestrator as it drives execution.

## Step 3 — Order sub-questions topologically

Serialize the sub-question list to JSON (array of objects with `task_id` and `depends_on` fields) and call:

```
cub order-tasks --tasks-json '<json>'
```

`cub order-tasks` returns a topologically-sorted list of `task_id` values. Use this order for all subsequent steps.

## Step 4 — Per sub-question: construct brief and create job

For each sub-question in topological order:

### 4a — Fetch project memory

```
cub memory-list --project <target> --db <db> --query "<goal>" --limit 15
```

Capture the result as `project_memory`. Include it as a **PROJECT MEMORY** note in the brief so the research analyst benefits from prior recorded decisions and conventions for this repo. (If the list is empty, omit the project_memory field.)

### 4b — Construct the job_id

```
job_id = <batch_id>-<task_id>
```

Each dependency `dep_task_id` in `depends_on` maps to a dep `job_id` using the same scheme: `<batch_id>-<dep_task_id>`. Build a JSON array of those dep job_ids: `dep_job_ids_json`.

### 4c — Synthesize an acceptance check (session reasoning)

Using session reasoning, write a shell command that, when run from the repo root, exits 0 if and only if the sub-question's expected evidence has been produced. The check must be deterministic, side-effect-free, and not require network access.

**Deep-verification synthesis rule (research domain):** because all sub-questions are `task_type=research` (quant/analytical work), a shallow recompute-and-compare alone is NOT sufficient — synthesize ≥1 deep verification check (independent-model, sensitivity-sweep, or real-data-cross-check; see cub-do SKILL.md, Patterns 4–6). This requirement is keyed on the **research domain**, independent of `high_stakes`. A recompute-and-compare first does NOT satisfy this rule. The deep check must be baseline-guarded. The real-data-cross-check pattern may only be used when `available_sources` is non-empty.

Store the check as `check_json`:

```json
{"check_command": "<shell command>", "test_files": {}}
```

**If no meaningful evidence check can be synthesized** (genuinely unverifiable prose), set `check_json` to `{}` and the cub-reviewer will govern alone.

### 4d — Baseline-guard the check (if check_command present)

If `check_json` contains a `check_command`, run:

```
cub baseline-guard --target <target> --check-json '<check_json>'
```

The command must return `fails: true` before the job is created. If `fails: false`, regenerate the check once using session reasoning. If it still returns `fails: false`, omit the `check_command` from the brief.

### 4e — Create the job record

```
cub job-create --db <db> --job-id <job_id> --brief <brief_path> --batch-id <batch_id> --program-id <program_id> --deps '<dep_job_ids_json>' --status pending
```

Where `<dep_job_ids_json>` is a JSON array of dep job_ids (e.g. `["frame-2026-06-23-credit-model-shifts"]`), or `'[]'` if the sub-question has no dependencies.

`cub job-create` creates a git worktree branched from the current HEAD of `target`, registers the job in the database with its dependency edges and `program_id`, and returns:
- `worktree_path` — absolute path to the new worktree
- `base_sha` — the git commit SHA the worktree branched from
- `branch` — the worktree branch name

Capture `worktree_path`, `base_sha`, and `branch`.

### 4f — Write the brief

Write a brief file at `<worktree_path>/.cub-brief.json` with:

```json
{
  "job_id": "<job_id>",
  "batch_id": "<batch_id>",
  "program_id": "<program_id>",
  "goal": "<sub-question goal>",
  "acceptance_criteria": ["<expected_evidence>"],
  "check_command": "<check_json.check_command or empty string>",
  "constraints": [
    "repo-relative paths only — never absolute paths",
    "do not install new dependencies without explicit permission",
    "do not modify acceptance-check test files",
    "grounding is read-only — never write to any connector"
  ],
  "working_directory": "<worktree_path>",
  "project_memory": "<project_memory>",
  "available_sources": ["<available_sources list>"],
  "task_type": "research",
  "depth": "<depth>"
}
```

## Step 5 — Output the framed program

After all sub-questions have been processed, print a summary table:

| task_id | job_id | depends_on | status |
|---------|--------|------------|--------|
| ...     | ...    | ...        | pending |

Also print:
- `program_id` — the created program identifier
- `batch_id` — the shared batch identifier for all jobs
- `open_questions` — the seeded open questions
- `expansion_criteria` — the criteria captured in step 1 (for reference by the program-orchestrator)

The program is now **framed**: the program_id and all sub-question jobs are materialized in `db`, ordered by their dependency DAG, with `status=pending`. The **cub-program-orchestrator** (PM5) will pick them up and drive execution from here.

## Invariants

- Every job created in a single framing run shares the same `batch_id` and `program_id`.
- All sub-question jobs have `task_type=research`.
- `depends_on` forms a DAG (no cycles); cyclic deps are a decomposition error — halt and ask the user to revise.
- `cub job-create` must include `--deps '<dep_job_ids_json>'`, `--program-id <program_id>`, and `--status pending`; dep job_ids are derived from `depends_on` using the `<batch_id>-<task_id>` scheme.
- Deep-verification synthesis rule applies to ALL sub-questions (all are `task_type=research`): a recompute-and-compare alone is NOT sufficient.
- The framer FRAMES and materializes only; it does NOT run/drive any jobs — that is the program-orchestrator's responsibility.
- `available_sources` is surfaced in every brief so the research analyst knows which connectors are available for grounding (read-only).
- The stable `<target>` path is used as `--project` for `cub memory-list` (not the ephemeral `worktree_path`).
