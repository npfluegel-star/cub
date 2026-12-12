---
description: Summarize all CUB jobs and their current status
argument-hint: [db_path]
allowed-tools: Bash
---

# CUB Status

Show the current status of all CUB jobs in the database.

## Inputs

Parse `$ARGUMENTS` as an optional single value: the path to the CUB database.

- If provided: use it as `db`.
- If empty: use `cub.db` in the current working directory.

## Procedure

Fetch and display the job list:

```
!cub job-list --db <db>
```

Note: the default database path is `cub.db` in the current working directory. Pass `--db <path>` explicitly if the database lives elsewhere.

Summarize the output in a concise table showing: job ID, status (pending / running / passed / escalated), number of iterations completed, and the last reviewer verdict (if any). Group by status. Highlight any jobs that are escalated or stuck.
