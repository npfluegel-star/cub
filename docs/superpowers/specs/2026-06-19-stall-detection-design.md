# Stall Detection (Design)

## Context
CUB's stability layer handles *dead* runs (heartbeat → `recover` → resume) and *hung* steps (per-iteration
wall-clock timeout → escalate). The remaining gap for long **unattended** runs: a run that is **alive and
looping but not actually progressing** — the worker keeps producing an identical (or empty) diff while the
convergence reviewer returns `improving`, quietly burning the whole iteration/time budget. The convergence
reviewer's `stuck` is an LLM *judgment* and can miss this; we add a **deterministic ground-truth backstop**.
Part of the working-stability focus (ops out).

## Mechanism
1. **`cub stall-check` (deterministic, pure-local).** `cub stall-check --db --job-id [--window N]` inspects
   the job's last N iterations (diffs + commit_shas already recorded by `iter-add`) and returns
   `{"stalled": bool, "reason": str}`:
   - **stalled = true** when the last `N` (default 2) iterations have **identical diffs** (`reason="no diff
     change across last N"`), OR the **latest diff is empty** (`reason="empty diff (worker made no changes)"`).
   - **stalled = false** otherwise (fewer than N iterations → false; the run is still young).
   No Claude/network — pure comparison over stored iteration rows.
2. **`cub-orchestrator` wiring.** After recording each iteration (`cub iter-add`), call
   `cub stall-check --db <db> --job-id <id>`. If `stalled` → `cub job-set-status escalated` + STOP, recording
   the stall reason — **even if the reviewer returned `improving`** (the deterministic check overrides a
   not-actually-improving judgment). This replaces the current ad-hoc "identical commit_sha + prior fail"
   escalation with a principled progress check that also covers the `improving`/empty-diff cases.

## Why a deterministic backstop (not just the reviewer's `stuck`)
The reviewer's `stuck` depends on the LLM correctly noticing non-progress; it can hallucinate `improving`
on an unchanged diff (we saw an empty-diff worker failure earlier in the project). `stall-check` is
non-LLM ground truth — if the artifact literally isn't changing, the run is stalled regardless of what the
reviewer says. The two are complementary: reviewer `stuck` catches *semantic* dead-ends; `stall-check`
catches *mechanical* non-progress.

## What's reused / new
- **Reused:** the `iterations` store rows (diff, commit_sha) from `iter-add`; the orchestrator loop + its
  escalation path; ceilings (still the outer bound).
- **New:** `cub stall-check` subcommand + `Store` helper to read the last N iterations; the orchestrator
  skill's post-iteration stall gate. No behavior change to the reviewer or worker.

## Error handling
- Fewer than `window` iterations → `stalled=false` (don't false-positive a young run).
- Missing/empty diffs handled (an all-empty history → empty-diff stall on the latest).
- Pure-local; deterministic; cannot break a session.

## Testing
- **Deterministic `cub stall-check`:** offline unit tests — identical-diffs-across-N → stalled; empty latest
  diff → stalled; progressing diffs → not stalled; <N iterations → not stalled. No Claude.
- **Orchestrator wiring:** structural test that the skill calls `cub stall-check` after `iter-add` and
  escalates on `stalled` (even when state=improving); coherence guard (no phantom flags).
- **Live (Claude Code):** drive a job where the worker makes no change twice → `cub stall-check` reports
  stalled → orchestrator escalates instead of looping to the budget.

## Out of scope
Wall-clock/hung-step detection (already covered by the per-iteration timeout + ceilings) · process-death
detection (covered by heartbeat/recover) · auto-*recovery* from a stall (we escalate to the human; smarter
intervention is later) · ops/connector/cloud.
