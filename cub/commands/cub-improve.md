---
description: Record a CUB metric snapshot and report whether CUB is self-improving
argument-hint: [db]
allowed-tools: Bash
---

# CUB Improve

Record a metric snapshot for the current state of CUB and show the self-improvement trend across all recorded snapshots.

## Inputs

Parse `$ARGUMENTS` as an optional path to the CUB database.
- If provided: use it as `<db>`.
- If empty: use `cub.db` in the current working directory.

## Procedure

```
!cub snapshot --db <db>
!cub trend --db <db>
```

Report whether CUB is improving based on the trend output:
- Signals marked `✓` are moving in the right direction.
- Signals marked `✗` are regressing.
- Signals marked `n/a` have fewer than 2 data points and cannot yet be assessed.

Summarise whether CUB is net-improving (majority of assessed signals trending in the right direction) and highlight any regressions that need attention.
