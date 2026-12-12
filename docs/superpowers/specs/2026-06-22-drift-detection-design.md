# Drift / Off-Track Detection (Regression Backstop) — Design

## Context
CUB's deterministic safety nets so far: `stall-check` (a run that isn't *changing* — identical/empty diffs)
and the per-iteration timeout/ceilings. The convergence reviewer judges each iteration *locally* (this
artifact vs the goal; improving/done/stuck vs the previous step). The remaining gap for long unattended runs:
a run that is **changing but getting WORSE** — reviewer confidence trending *down* across iterations
(thrashing, a regression, or an ill-posed task). A purely local "is this better than last step?" judgment can
miss a cumulative downhill slide. We add a **deterministic regression backstop**, parallel to `stall-check`.

- `stall-check` = not changing · `drift-check` = changing for the worse · reviewer `stuck` = local semantic
  judgment. Complementary, not redundant.

## Mechanism
1. **`cub drift-check` (deterministic, pure-local).** `cub drift-check --db --job-id [--window N=3]
   [--min-drop 0.15]` inspects the last N iterations' `confidence` values (already recorded by `iter-add`)
   → `{"drifting": bool, "reason": str}`:
   - Collect the confidences of the last `window` iterations, skipping any `None`.
   - **drifting = true** when, over those values: the **net drop from the window's max to the latest is ≥
     `min_drop`** (`reason="confidence regressed {max}→{latest} (drop {d} ≥ {min_drop})"`), OR the
     confidences are **strictly decreasing** across the window (`reason="confidence strictly declining over
     last {N} iterations"`).
   - **drifting = false** otherwise (fewer than 2 valid confidences → false; a young/rising/flat run → false).
   No Claude/network — pure comparison over stored iteration rows.
2. **`cub-orchestrator` wiring.** After recording each iteration (`cub iter-add`), alongside the existing
   `cub stall-check` gate, run `cub drift-check --db <db> --job-id <id>`. If `drifting` → `cub job-set-status
   escalated` + STOP, recording the reason — the run is regressing, surface it to the human. The escalation
   records its dataset label like the other escalation paths (`--graded-by reviewer --audit-status
   pending_audit`). Ceilings remain the outer bound.

## Why deterministic + distinct
The reviewer's `stuck`/`improving` is an LLM judgment relative to the previous step; it can keep saying
"improving" while the absolute quality slides. `drift-check` is non-LLM ground truth over the recorded
confidence trajectory — if the reviewer's own confidence is falling, the run is going backwards regardless of
the per-step verdict. Cheap (no extra model call), and it can't be fooled by a locally-optimistic judgment.

## What's reused / new
- **Reused:** the `iterations` store rows (`confidence`) from `iter-add`; the orchestrator loop + escalation
  path + the PSG self-grade/audit label; the `stall-check` gate placement.
- **New:** `cub drift-check` subcommand; the orchestrator skill's drift gate beside the stall gate. No change
  to the worker/reviewer.

## Error handling
- < 2 valid confidences in the window → `drifting=false` (don't false-positive a young run).
- `None`/missing confidences skipped; an all-None window → false.
- Pure-local, deterministic; cannot break a session.

## Testing
- **`cub drift-check`:** declining confidences (net drop ≥ min_drop) → drifting; strictly-decreasing →
  drifting; rising → not; flat → not; one big drop within tolerance (< min_drop) and not strictly-decreasing
  → not; < 2 valid → not; custom `--window`/`--min-drop`.
- **Orchestrator wiring:** structural test that the skill runs `cub drift-check` after `iter-add` and
  escalates on `drifting`; coherence guard (no phantom flags).
- **Live:** seed a job whose iteration confidences fall (e.g. 0.9 → 0.7 → 0.5) → `drift-check` drifting; a
  rising job → clear.

## Out of scope
Semantic goal-anchor drift ("is it still answering the original question") — that needs an LLM call and
overlaps the reviewer; defer. Auto-*recovery* from drift (we escalate to the human). Ops/cloud.
