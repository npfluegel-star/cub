---
description: Replay the cub-reviewer over a frozen eval set and record agreement/ECE/Brier metrics for a regression baseline
argument-hint: --version <eval_version> --label <label> [--db <path>]
allowed-tools: Bash
---

# CUB Eval

Replay the **cub-reviewer** over every item in a frozen eval set, score the predictions via
`cub eval-score`, and record the run with `cub eval-run-add`. The recorded run becomes the
regression baseline that `cub eval-gate` compares against.

## Inputs

Parse `$ARGUMENTS` as:

- `--version <eval_version>` (required) — the frozen eval set to replay over
- `--label <label>` (required) — tag for this run (e.g. `baseline`, `candidate`)
- `--db <path>` (optional) — path to the CUB database; defaults to the current project DB

If `--version` or `--label` is missing, ask the user: "Please provide both --version and --label." before proceeding.

## Procedure

Invoke the **cub-eval** skill with the parsed inputs:

```
/cub-eval $ARGUMENTS
```

The cub-eval skill handles:

1. Fetching the frozen eval items: `cub eval-items --db <db> --version <eval_version>`
2. Fetching the current active principles: `cub principles-list --db <db>`
3. Dispatching **cub-reviewer** over each item (fresh context per item, same principles list)
4. Building the predictions JSON and scoring: `cub eval-score --predictions '<json>'`
5. Recording the run: `cub eval-run-add --db <db> --eval-version <eval_version> --label <label> --agreement <a> --ece <e> --brier <b> --n <n>`
6. Reporting agreement/ECE/Brier and any disagreements to the human

Pass the full `$ARGUMENTS` string to the skill so it can extract all flags.
