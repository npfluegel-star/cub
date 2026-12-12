# Phase 2 — Notes → Briefs Intake (Design)

## Context
Phase 0–1 gave C-U-B a durable, self-recovering loop you drive by hand-writing a brief YAML. Phase 2 removes the hand-writing: you drop in raw notes (or a goal description) plus a target repo, and CUB **decomposes** them into an ordered set of briefs, **self-verifies** each acceptance check, and runs them **unattended**. This is the step that turns CUB from "runs a brief you wrote" into "drop in notes → CUB builds it." Repo `C-U-B/` (repo root), package `overseer`; runs on the Claude subscription via `ClaudeBackend` (no API key); 110 offline tests; durability + dashboard shipped.

User decisions (2026-06-18/19): **fully auto-generate the acceptance check and run unattended** (no human approval gate), and **one notes blob → many briefs** (decompose). The safety the approval gate would have provided is moved *into the mechanism* — chiefly the **baseline guard** below.

## The core idea — the baseline guard
A self-authored acceptance check is only trustworthy if it actually discriminates. So for every synthesized check: **run it against the current, unbuilt repo; it MUST fail (non-zero exit).** A check that already passes before any work is vacuous or wrong. Rule: if the check passes on the baseline, regenerate once; if it still passes, mark the task `check_unverified` and **escalate it instead of running** (a worthless gate must never silently green-light work). "Must fail on the start state, then the worker makes it pass" is the invariant that makes unattended auto-checks honest.

## Flow
`overseer intake --notes <file|-> --target <repo> [--db] [--dry-run] [--max-iterations N]`
1. **Decompose** — `decompose_notes(notes, target_dir, backend) -> list[TaskSpec]`: one `backend.run_oneshot` call returns a JSON array of tasks, each `{id, title, goal, constraints[], depends_on[]}`. Parsed + schema-validated; degrade to a hard error (not a silent empty run) if unparseable.
2. **Order** — `order_tasks(tasks) -> list[TaskSpec]`: topological sort on `depends_on`; a cycle or unknown id → `ValueError` (hard fail, nothing runs).
3. **Synthesize + self-validate** — `synthesize_check(task, target_dir, backend) -> CheckPlan{check_command, test_files}`: a `run_oneshot` call proposes a `check_command` and optional acceptance-test file contents to write into the repo. Then the **baseline guard**: materialize any `test_files` into a throwaway checkout of `target_dir`, run `check_command`; require non-zero exit. Pass-on-baseline → regenerate once → still passing → `check_unverified`.
4. **Materialize + run in order** — for each ordered task: write its `test_files` into the target repo (committed as setup), build a `Brief` (goal, constraints, the validated `check_command`, `target_dir`, `max_iterations`), and call the existing `run_job`. Tasks run **sequentially in the same repo** so later tasks build on earlier commits. A task that escalates/fails **halts its dependents** (transitively); independent tasks continue. `check_unverified` tasks are recorded as escalated and skipped.

## Layered safety (replaces the opted-out human gate)
- **Baseline guard** (above) — the primary defense.
- **Existing objective gate + Reviewer Intelligence** — every iteration still passes the objective check and the RI evaluator's quality judgment.
- **Dependency halt** — a failed task stops everything that depends on it; no building on a broken foundation.
- **`--dry-run`** — emit the decomposed plan + synthesized checks + each check's baseline-guard result, WITHOUT running. An inspection point that stays available even though the default is unattended.

## Data model (migration v2 — this is the cloud-track-reserved slot, now used by intake)
- `jobs` += `batch_id TEXT` (nullable) — groups the jobs of one intake run; lets the dashboard show a batch later. Additive, defaulted NULL (backward-compatible).
- New `Store` methods: `list_jobs_by_batch(batch_id)`; reuse existing `create_job`/`add_iteration`/`update_job_status`. `create_job` gains an optional `batch_id=None` param (defaulted → existing callers unaffected).
- A batch id is a short generated id (e.g. `b_<hex10>`), printed at intake start.

## Interfaces (new module `overseer/intake.py`)
- `@dataclass TaskSpec(id, title, goal, constraints: list[str], depends_on: list[str])`
- `@dataclass CheckPlan(check_command: str, test_files: dict[str, str])`  (path → contents)
- `decompose_notes(notes: str, target_dir: str, backend) -> list[TaskSpec]`
- `order_tasks(tasks: list[TaskSpec]) -> list[TaskSpec]`  (raises `ValueError` on cycle/unknown dep)
- `synthesize_check(task, target_dir, backend) -> CheckPlan`
- `baseline_fails(check_plan, target_dir) -> bool`  (True = check correctly fails on the unbuilt repo)
- `run_intake(notes, target_dir, store, backend=None, dry_run=False, max_iterations=3) -> dict`
  returns `{batch_id, tasks:[{id,status}], dry_run}`.

## Error handling
- Unparseable decomposition / empty task list → raise (never a silent no-op run).
- Cycle or dangling `depends_on` → raise before any job starts.
- Baseline guard: regenerate-once then `check_unverified` → escalate that task + halt dependents.
- Target repo not a clean git repo → clear error at intake start.
- `run_oneshot` failures degrade per the existing backend contract (the loop already handles this).
- Subscription only; `assert_subscription_auth()` on the `intake` CLI branch (it makes model calls).

## Testing (all offline, fake backend)
- `decompose_notes`: fake backend returns canned JSON → correct `TaskSpec`s; malformed JSON → raises.
- `order_tasks`: linear deps → correct order; diamond → valid topo order; cycle → `ValueError`; unknown dep → `ValueError`.
- `baseline_fails`: a `check_command` that exits 0 on the bare repo → returns False (rejected); one that exits non-zero → True (accepted); test_files materialized into a temp checkout.
- `synthesize_check` + regenerate-once: fake backend first returns a passes-on-baseline check, then a failing one → second accepted; both passing → `check_unverified`.
- `run_intake` end-to-end with a fake backend + fake `run_job`: produces N jobs under one `batch_id` in dependency order; a failing task halts dependents; `dry_run=True` runs no jobs and returns the plan.
- `batch_id` migration v2 + `list_jobs_by_batch`; backward-compat: existing 110 tests stay green (all new columns/params defaulted).

## Out of scope (later)
Pulling notes directly from the meeting/CRM tools (Phase 2 takes text/file) · cross-*repo* tasks · parallel execution of independent tasks (sequential for now) · a dashboard batch view beyond storing `batch_id` · interactive refinement of the decomposition.
