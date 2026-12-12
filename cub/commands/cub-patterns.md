---
description: Learn workflow patterns from the activity log (O3) and surface them proactively in the briefing (O4)
argument-hint: [--db <activity-db>] [--since <ts>] [--min-support N]
allowed-tools: Bash
---

# CUB Patterns

Analyse the home-level activity log to surface recurring workflow patterns:
temporal rhythms ("on Mondays in the morning, you usually do research"), sequential
transitions ("after coding, you usually do review"), and velocity estimates
("coding tasks take ~12min median").

## Inputs

Parse `$ARGUMENTS`:
- Optional `--db <path>` — activity DB path (default: `$CUB_ACTIVITY_DB` or `~/.cub/activity.db`)
- Optional `--since <unix-ts>` — only use events newer than this timestamp
- Optional `--min-support N` — minimum observations to emit a pattern (default: 3)
- Optional `--no-persist` — compute but do not write to `learned_patterns` table

## Procedure

```
!cub patterns [--db <path>] [--since <ts>] [--min-support N]
```

Output JSON:
```json
{
  "temporal":   [...],   // per (day_of_week, hour_bucket) most-common label
  "sequential": [...],   // frequent A→B transitions
  "velocity":   [...],   // median/mean duration_s per task_type
  "themes":     [...],   // content embedding clusters (requires [ml])
  "status":     "ok" | "still learning",
  "event_count": N
}
```

Patterns below `--min-support` are omitted. Thin data → `status: "still learning"`, empty arrays.

## Bandit context enrichment (O4 step 2b)

Every `cub decision-log-add` call automatically enriches the context JSON with
`day_of_week` (e.g. `"Monday"`) and `hour` (0–23 UTC) so the policy can condition
on temporal rhythm. This applies **even when `--context` is provided** (additive
merge: all provided keys are preserved; `day_of_week` and `hour` are added only if
not already present). The orchestrator passes `--context` for routing, so routing
decisions genuinely carry temporal features and the bandit can condition on rhythm.

## Velocity at program framing

Consult `cub patterns --db <activity-db>` velocity output for the task_type being
framed to estimate effort before setting a budget. The `median_s` and `mean_s`
fields give a prior on how long similar tasks typically take.

## build_briefing integration

`build_briefing(store, activity_store=...)` surfaces:
- `proactive_line`: the top temporal pattern matching the current day/hour
  (e.g. "on Mondays in the morning, you usually do research") — only when above
  the support/confidence threshold.
- `velocity_hint`: the most-observed velocity estimate.
- Empty `patterns` block when no activity_store or thin data (backward-compat).
