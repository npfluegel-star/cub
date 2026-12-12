---
description: Show a metrics health report over the CUB SQLite store
argument-hint: [db]
allowed-tools: Bash
---

# CUB Metrics

Show an at-a-glance health report: job counts by status, iterations-to-done stats, final confidence, and reward-dataset breakdown.

## Inputs

Parse `$ARGUMENTS` as an optional path to the CUB database.
- If provided: use it as `<db>`.
- If empty: use `cub.db` in the current working directory.

## Procedure

```
!cub metrics --db <db>
```

Display the output as-is. It includes:
- Job counts by status (passed / escalated / running / other) and distinct batch IDs
- Iterations-to-done stats (median, mean, max, n) over passed jobs only
- Mean final confidence over passed jobs
- Reward dataset totals: held-out gold, synthetic, by-source counts, real_run reviewer_state breakdown and mean est_marginal_gain
- Recent N jobs (default 10) with status, iter count, and last confidence
- A tip line pointing to /cub-review for reviewer agreement %
