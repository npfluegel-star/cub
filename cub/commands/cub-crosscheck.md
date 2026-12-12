---
description: Run an independent cross-check on an artifact by dispatching cub-reviewer and cub-critic independently, recording the pair, and surfacing any divergence
argument-hint: <goal-or-job> [--target <repo>]
allowed-tools: Bash
---

# CUB Crosscheck

Run an independent adversarial cross-check on an artifact by dispatching **cub-reviewer** and **cub-critic** with fresh, independent context — recording the verdict pair via `cub crosscheck-record` and surfacing any divergence to the human for investigation.

## Inputs

Parse `$ARGUMENTS` as:

- The task goal or job description (required) — everything up to any `--` flag
- `--target <repo>` (optional) — path to the target repository; defaults to `$PWD` if not provided

If `$ARGUMENTS` is empty, ask the user: "Please provide the goal and artifact to cross-check." before proceeding.

## Procedure

Invoke the **cub-verify-loop** skill with the parsed inputs:

```
/cub-verify-loop $ARGUMENTS
```

The single-shot crosscheck is superseded by the looped procedure. `cub-verify-loop` handles:

1. Running `cub verify-trigger` to gate whether verification runs at all
2. Looping DISTINCT verification methods (critic falsify + machine-anchored sweeps / re-derivation / real-data), recording each via `cub crosscheck-round-record`
3. Stopping adaptively on a hard falsification or a machine-anchored confirmation
4. Routing divergence to `/cub-review` adjudication, or marking convergence as `corroborated` (NOT certified) — never presenting Claude-only agreement as certified

Pass the full `$ARGUMENTS` string to the skill so it can extract both the goal/artifact and any flags.
