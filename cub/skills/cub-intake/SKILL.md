---
name: cub-intake
description: "Decomposes raw notes or a feature spec into ordered tasks, synthesizes acceptance checks, guards each check against the baseline, materializes jobs in the repo, and drives each job through the cub-orchestrator skill. Groups all jobs under a shared batch_id and halts dependent tasks on failure."
---

# CUB Intake

Turn unstructured notes or a feature spec into a set of ordered, fully-driven CUB jobs. Invoke this skill when you have raw input (meeting notes, a feature request, a spec file) and want to produce tracked work items with automated execution.

## Required inputs

- `db` — path to the CUB database
- `target` — path to the target repository root (absolute)
- `notes` — raw text or a path to a file containing the notes/spec to decompose
- `batch_id` — a short identifier grouping all jobs created in this intake run (e.g. `intake-2026-06-19`)

## Step 1 — Decompose notes into tasks (session reasoning)

Read the notes. Using session reasoning (no CLI call), break them into a flat list of discrete, implementable tasks. Each task must have:

- `task_id` — a short slug (e.g. `add-auth-middleware`)
- `goal` — one-sentence description of what must be implemented
- `acceptance_criteria` — bullet list of conditions the implementation must satisfy
- `depends_on` — list of `task_id` values that must pass before this task can run (may be empty)
- `files_hint` — list of repo-relative file paths likely to be touched (best-effort; used by `cub materialize`)

**Path discipline:** every path in every task must be repo-relative (e.g. `src/auth/middleware.py`). Absolute paths (e.g. `/Users/...`) are forbidden and will cause the worker to write outside the sandbox. Check every path before proceeding.

## Step 2 — Order tasks topologically

Serialize the task list to JSON and call:

```
cub order-tasks --tasks-json '<json>'
```

`cub order-tasks` returns a topologically-sorted list of `task_id` values. Use this order for all subsequent steps. Tasks that appear earlier in the sorted list have no unsatisfied dependencies.

## Step 3 — Per-task: synthesize check, guard, materialize, and run

For each task in topological order:

### 3a — Check if dependencies passed

If any `task_id` in `depends_on` is marked failed or skipped in this session, mark this task as **skipped** (halt dependents) and continue to the next task. Do not process it further.

### 3b — Synthesize an acceptance check (session reasoning)

Using session reasoning, write a shell command that, when run from the repo root, exits 0 if and only if the task's acceptance criteria are satisfied. The check must be deterministic, side-effect-free, and not require network access. Store it as `check_json`:

```json
{"check_command": "<shell command>", "test_files": {}}
```

**Check precedence for analytical/research/quantitative tasks:** if the task has no natural code-level check (no test suite, no build step), do NOT immediately omit `check_command`. First try to synthesize ≥1 evidence check using the patterns documented in the **cub-do** skill (recompute-and-compare, range/sanity invariants, source-presence). Each evidence check is expressed as a `check_command` and baseline-guarded the same way: it must fail on the current baseline before the artifact exists. Only if no meaningful evidence check can be synthesized (genuinely unverifiable prose) should `check_command` be omitted and the cub-reviewer govern alone.

**Deep-verification synthesis rule (research domain):** when a task is `task_type=research` (quant/analytical work), recompute-and-compare alone is NOT sufficient — synthesize ≥1 deep verification check — independent-model, sensitivity-sweep, or real-data-cross-check (see cub-do SKILL.md, Patterns 4–6). This requirement is keyed on the **research domain**, independent of `high_stakes`: a shallow recompute-and-compare first does NOT satisfy this rule. A recompute-and-compare alone is NOT sufficient for research because it cannot catch shared-method errors. The deep check must be baseline-guarded (must fail on baseline). The real-data-cross-check pattern may only be used when AVAILABLE SOURCES are listed in the brief (grounding is read-only).

**Bandit policy data — check_pattern logging:** After choosing the check pattern for each task, log the decision via `decision-log-add` so the bandit policy accrues data for this choice:

```
cub decision-log-add --db <db> --id <job_id>-check_pattern \
  --decision-point check_pattern \
  --action <chosen_pattern_name> \
  --job-id <job_id> \
  --context '{"task_type":"<task_type>"}'
```

The outcome is backfilled when the job resolves (passed → reward 1.0; escalated → reward 0.0). The heuristic still chooses the pattern for now; the decision log accrues data so `cub policy-recommend --decision-point check_pattern` can advise in future runs.

### 3c — Baseline-guard the check

Run:

```
cub baseline-guard --target <target> --check-json '<check_json>'
```

`cub baseline-guard` runs the check against the current repo baseline (before any worker changes) and reports whether the check currently fails (i.e., the feature is not yet implemented). The command must return `fails: true` — meaning the check currently fails on the baseline — before the task is safe to run.

**If `fails: true`:** proceed to step 3d.

**If `fails: false` (check already passes on baseline):** regenerate the check once using session reasoning — tighten the acceptance criteria or add a stronger assertion. Re-run `cub baseline-guard` with the new check. If it still returns `fails: false`, mark the task as `check_unverified`, skip it, and mark all tasks that depend on it as skipped. Continue to the next task.

**If `cub baseline-guard` errors** (the check command itself errors, not just fails), treat it the same as `fails: false` and follow the regenerate-once logic above.

### 3d — Materialize the acceptance check into the target repo

```
cub materialize --target <target> --files-json '<files_json>'
```

Where `files_json` is a JSON object mapping repo-relative file paths to their contents (the acceptance check files from `check_json`). `cub materialize` writes those files into the target repo and commits them. It returns `{"ok": true}` — it does NOT create a worktree or return worktree_path, base_sha, or job_id.

Capture `files_json` from `check_json.test_files` (an empty `{}` means no oracle files). This value is passed to `cub job-create` in the next step to freeze the oracle.

### 3e — Create the job (worktree + DB record)

Construct the `job_id` as `<batch_id>-<task_id>`. Each dependency `task_id` in `depends_on` maps to a dep `job_id` using the same scheme: `<batch_id>-<dep_task_id>`. Build a JSON list of those dep job_ids and pass it as `--deps`. Then call:

```
cub job-create --db <db> --job-id <job_id> --brief <brief_path> --batch-id <batch_id> --deps '<dep_job_ids_json>' --status pending --oracle-files-json '<files_json>'
```

Where `<dep_job_ids_json>` is a JSON array of the dependency job_ids (e.g. `["intake-2026-06-19-add-auth-middleware"]`), or `'[]'` if the task has no dependencies. This mapping is explicit: for every `dep_task_id` in `depends_on`, the corresponding dep job_id is `<batch_id>-<dep_task_id>`.

`--oracle-files-json '<files_json>'` passes the same `test_files` dict that was materialized in 3d. `cub job-create` freezes the oracle at this point: it computes sha256 of each file's contents and stores them on the job so `cub oracle-verify` can detect tampering later. If `check_json.test_files` is empty (`{}`), pass `'{}'` — `job-create` will skip the freeze gracefully (no oracle). This is the canonical oracle freeze point for the real intake flow.

This creates a git worktree branched from the current HEAD of `target`, registers the job in the database with its dependency edges, and returns:
- `worktree_path` — absolute path to the new worktree
- `base_sha` — the git commit SHA the worktree branched from
- `branch` — the worktree branch name

Capture `worktree_path`, `base_sha`, and `branch`.

### 3f — Assemble the brief

Fetch project memory to surface in the brief context:

```
cub memory-list --project <target> --db <db> --query "<goal>" --limit 15
```

Capture the result as `project_memory`. Include it as a **PROJECT MEMORY** note in the brief so the worker benefits from prior recorded decisions, conventions, and solutions for this repo. (If the list is empty, omit the project_memory field.)

Set `available_sources` for each task: if the task involves research or diligence on real entities (e.g. company/person lookup, portfolio data, CRM enrichment), populate this with the relevant connector names (e.g. `["Affinity", "Harmonic"]`). For pure code tasks that need no real data grounding, default to `[]`.

**Classify `task_type`** for each task using the following rules (default `coding`):

- **`research`**: task involves quant/analysis/data/research — keywords: research, analysis, analyze, quantitative, quant, data, investigate, study, benchmark
- **`writing`**: task involves memo/prose/draft/writing — keywords: write, writing, memo, prose, draft, document, narrative, report (when non-code), blog
- **`architecture`**: task involves system design, architecture, technical design decisions — keywords: architecture, design, system design, schema, ADR
- **`diligence`**: task involves due diligence, vetting, or deep review — keywords: diligence, due diligence, vet, audit, review (when non-code)
- **`coding`** (default): implement, build, refactor, fix, add, code, test, feature, bug — or when in doubt

Write a brief file at `<worktree_path>/.cub-brief.json` (or a path accessible to the orchestrator) with:

```json
{
  "job_id": "<job_id>",
  "batch_id": "<batch_id>",
  "goal": "<goal>",
  "acceptance_criteria": ["..."],
  "check_command": "<check_json.command>",
  "constraints": [
    "repo-relative paths only — never absolute paths",
    "do not install new dependencies without explicit permission",
    "do not modify acceptance-check test files"
  ],
  "working_directory": "<worktree_path>",
  "project_memory": "<project_memory>",
  "available_sources": [],
  "task_type": "<task_type>"
}
```

### 3g — Run via the cub-orchestrator skill

Invoke the **cub-orchestrator** procedure with:
- `db` = `<db>`
- `job_id` = `<job_id>`
- `brief_path` = `<worktree_path>/.cub-brief.json`
- `check_command` = `<check_json.command>`
- `base_sha` = `<base_sha>`
- `max_iterations` = 5
- `task_type` = `<task_type>` (the classified task_type for this task, from step 3f — passes through so the orchestrator can route to the correct specialist)
- `high_stakes` = `true` if this task reached the reviewer-only fallback (no natural check and no evidence check could be synthesized), `false` otherwise. For analytical/research/quantitative tasks on the reviewer-only path the critic gate provides the second independent opinion the reviewer alone cannot supply.

Wait for the orchestrator to finish. It will set the job status to `passed` or `escalated`.

### 3h — On pass: advance the target branch

If the orchestrator reports `passed`:

```
cub advance-target --target <target> --branch <branch>
```

`cub advance-target` merges the worktree branch into the target's working branch and cleans up the worktree. Mark this task as **passed** in the session state.

### 3i — On escalation: halt dependents

If the orchestrator reports `escalated`, mark this task as **failed** in the session state. All tasks that list this `task_id` in their `depends_on` will be skipped in step 3a.

## Step 4 — Batch summary

After all tasks have been processed, print a summary table:

| task_id | status | job_id | notes |
|---------|--------|--------|-------|
| ...     | passed / failed / skipped / check_unverified | ... | ... |

Record the batch_id and the summary in the session. The human can use `cub iter-list --db <db>` to inspect individual iteration details.

## Invariants

- Every job created in a single intake run shares the same `batch_id`.
- Tasks are processed in topological order; a failed task always halts its dependents.
- `cub baseline-guard` must return `fails: true` before any job is materialized; this prevents the orchestrator from trivially passing on an already-satisfied check.
- All paths passed to the worker (via the brief's `working_directory` and `constraints`) are repo-relative inside the worktree; absolute paths are forbidden.
- A task marked `check_unverified` is never run — it is recorded and skipped, and its dependents are also skipped.
- Every `cub job-create` call must include `--deps '<dep_job_ids_json>'` and `--status pending`; the dep job_ids are derived from the task's `depends_on` list by applying the same `<batch_id>-<task_id>` scheme used for `--job-id`. An empty `depends_on` passes `'[]'`. Jobs must be created `pending` so the portfolio scheduler and sequential runner can pick them up.
