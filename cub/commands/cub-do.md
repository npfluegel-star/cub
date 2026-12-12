---
description: Run a natural-language task through the cub-do autonomous coding loop
argument-hint: <task> [--target <repo>]
allowed-tools: Bash
---

# CUB Do

Run a natural-language task through the full cub-do autonomous loop (intake → orchestrator → worker/reviewer cycle).

## Inputs

Parse `$ARGUMENTS` as the task description, with an optional `--target <repo>` flag specifying the target repository path.

- If `$ARGUMENTS` is empty: ask the user "What task should cub-do run?" before proceeding.
- If `--target <path>` is provided: use that path as the target repository.
- If no `--target` flag: use `$PWD` as the target repository.

## Procedure

Invoke the **cub-do** skill with the parsed inputs:

```
/cub-do $ARGUMENTS
```

The cub-do skill handles:
1. Resolving the target repo (from `--target` or `$PWD`)
2. Running intake to parse the task into a brief
3. Driving the orchestrator → worker → reviewer loop until convergence
4. Reporting the final outcome

Pass the full `$ARGUMENTS` string to the skill so it can extract both the task description and any `--target` flag.
