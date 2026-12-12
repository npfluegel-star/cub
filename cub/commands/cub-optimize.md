---
description: Automatically optimize reviewer principles using eval-gated candidate testing — proposes principle edits from eval failures and accepts only changes that improve the frozen eval (regression-safe)
argument-hint: --version <eval_version> [--db <path>]
allowed-tools: Bash
---

# CUB Optimize

Automatic, **eval-gated** principle optimization. Proposes principle edits motivated by eval
failures, applies each candidate, re-runs the frozen eval, and accepts ONLY changes that improve
it. Any change that fails `cub eval-gate` is **immediately reverted** — never shipping a regression.

## Inputs

Parse `$ARGUMENTS` as:

- `--version <eval_version>` (required) — the frozen eval set to optimize against
- `--db <path>` (optional) — path to the CUB database; defaults to the current project DB

If `--version` is missing, ask the user: "Please provide --version <eval_version>." before proceeding.

## Procedure

Invoke the **cub-optimize** skill with the parsed inputs:

```
/cub-optimize $ARGUMENTS
```

The cub-optimize skill handles:

1. **Discover** available eval sets: `cub eval-list --db <db>` — confirms `<eval_version>` exists
2. **Baseline**: run `/cub-eval --version <v> --label baseline` — records the current reviewer's eval_run
3. **Diagnose failures**: `cub eval-run-latest --db <db> --eval-version <v> --label baseline` — identifies items the reviewer got WRONG (reviewer verdict ≠ human_label)
4. **Propose candidates**: session-reasoning proposes ≤ 5 principle edits (add/retire) from failure patterns; dedup against existing via `cub principles-list` + `rubric.is_duplicate`
5. **Eval-gate each candidate** (the core loop):
   - APPLY: `cub principle-add` or `cub principle-retire`
   - EVAL: `/cub-eval --version <v> --label candidate` — replays reviewer over frozen eval
   - GATE: `cub eval-gate --eval-version <v> --baseline baseline --candidate candidate`
   - **ACCEPT** if `pass=true`; **REVERT** (undo the add/retire) if `pass=false` — never keep a regression
6. **Report**: accepted / rejected candidates with agreement/ECE deltas + new principle count

Pass the full `$ARGUMENTS` string to the skill so it can extract all flags.
