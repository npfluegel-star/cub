---
description: Scan cub state and surface what needs you, what to do next, and health metrics
argument-hint: [db] [--project <project>] [--json]
allowed-tools: Bash
---

# CUB Briefing

Produce a structured briefing of current cub state: what needs human attention, what jobs are ready to run, and system health metrics.

## Inputs

Parse `$ARGUMENTS`:
- Optional `<db>` path (default: `cub.db` in the current working directory)
- Optional `--project <project>` to include session next-action for a specific project
- Optional `--json` for machine-readable JSON output

## Procedure

```
!cub briefing --db <db> [--project <project>] [--json]
```

Output sections:
- **needs_you**: escalated jobs, pending crosscheck adjudications, pending-audit dataset examples, reviewable iterations, undistilled feedback, surfaced probes, metric drift
- **could_do_next**: portfolio ready jobs, session next_action (if --project given)
- **health**: agreement, audit_rate, critic_value_rate, memory_count, trend direction

## Recurring / proactive

The briefing is surfaced automatically at session start (hook) when a `cub.db` is present in the project directory.

To drive it on a cadence:
- Use `/schedule` (cloud cron harness) or `/loop` to invoke `/cub-briefing` periodically.
- To auto-drive all ready jobs after reviewing the briefing, chain with `/cub-portfolio` — it picks up the ready set and runs them concurrently up to `--max-concurrency`.
