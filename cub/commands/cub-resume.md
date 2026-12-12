---
description: Reload the current project's saved session-state into the active thread
argument-hint: [project_path]
allowed-tools: Bash
---

# CUB Resume

Reload the saved session-state for the current project so the human or agent can continue where the last compacted thread left off.

## Inputs

Parse `$ARGUMENTS` as an optional single value: the project directory path.

- If provided: use it as the project path.
- If empty: use `$PWD` (the current working directory).

## Procedure

Fetch and display the project's saved session-state:

```
!cub state-get --project <project_path> --format text
```

The output is the same state blob injected by the SessionStart hook. Reading it aloud restores context that would otherwise be lost across compaction boundaries.

After printing the state, briefly summarise what is in progress (active brief, plan step, open decisions, labels) so the thread is oriented and ready to continue work.
