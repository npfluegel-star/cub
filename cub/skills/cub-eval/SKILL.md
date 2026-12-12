---
name: cub-eval
description: "Replay the cub-reviewer over a frozen eval set, collect predictions, score them via eval-score, and record the run via eval-run-add. Provides the regression baseline for every flywheel change."
---

# CUB Eval

Provides the `/cub-eval` procedure: replay the **cub-reviewer** over a frozen eval set, collect
`{verdict, confidence}` for each item, compute agreement/ECE/Brier via `cub eval-score`, and record
the run with `cub eval-run-add`. Every later flywheel change (optimization, self-play, fine-tune)
must pass `cub eval-gate` comparing against a recorded baseline run.

## INVARIANT

This procedure is **read-only** on the eval set. It dispatches the reviewer for scoring only and
never writes to `eval_items` or `eval_sets`. No synthetic reviewer output modifies the gold set.

---

## Required inputs

- `db` — path to the CUB database
- `--version <eval_version>` — the frozen eval set to replay over (must exist in `eval_sets`)
- `--label <label>` — a string tag for this run (e.g. `baseline`, `candidate`, `v1.2-principles`)

---

## E1 — Fetch the frozen eval items

```
cub eval-items --db <db> --version <eval_version>
```

This returns a list of items, each with:
- `task_context` — the GOAL the worker was trying to accomplish
- `artifact` — the DIFF / worker output being judged
- `human_label` — the ground-truth label (`pass` / `fail` / `done` / etc.)

If the list is empty, report "No items found for eval version `<eval_version>`" and stop.

---

## E2 — Fetch the current active principles

```
cub principles-list --db <db>
```

Capture the returned list of active principles. This will be passed as PRINCIPLES to the reviewer
for every item — fresh context, consistent across the run.

---

## E3 — Replay cub-reviewer over each item

For each item in the eval set, dispatch the **cub-reviewer** subagent with a fresh context
containing:

- **GOAL**: `<item.task_context>`
- **DIFF**: `<item.artifact>`
- **PRINCIPLES**: the active principles list from E2
- **ACCEPTANCE CRITERIA**: `[]` (not available in the frozen snapshot; use the artifact only)
- **CHECK RESULT**: `{"exit_code": 0, "stdout": "", "stderr": ""}` (notional; not stored in eval_items)
- **CONSTRAINTS**: `[]`

Parse the returned JSON. Capture `verdict` and `confidence`.

**Batching note:** For eval sets with more than 10 items, dispatch the reviewer in batches of up to
10 (one subagent call per item; batch means sending multiple subagent calls in a single message per
the `superpowers:dispatching-parallel-agents` superpower). Collect all results before proceeding.

After each item is reviewed, record the prediction triple:

```json
{"verdict": "<reviewer_verdict>", "confidence": <reviewer_confidence>, "truth": "<item.human_label>"}
```

---

## E4 — Score the run

Build the full predictions JSON array from E3:

```json
[
  {"verdict": "pass", "confidence": 0.92, "truth": "pass"},
  {"verdict": "fail", "confidence": 0.71, "truth": "fail"},
  ...
]
```

Call `cub eval-score` to compute the metrics:

```
cub eval-score --predictions '<predictions_json>'
```

This returns `{agreement, ece, brier, n}`. Capture all four values.

---

## E5 — Record the eval run

```
cub eval-run-add --db <db> \
  --eval-version <eval_version> \
  --label <label> \
  --agreement <agreement> \
  --ece <ece> \
  --brier <brier> \
  --n <n>
```

The store auto-generates a UUID if `--id` is not provided. Capture the returned `id`.

---

## E6 — Report

After recording, report to the human:

```
Eval run recorded (id: <run_id>)
  eval_version : <eval_version>
  label        : <label>
  agreement    : <agreement>  (fraction of items where reviewer matched human label)
  ece          : <ece>        (expected calibration error; lower is better)
  brier        : <brier>      (Brier score; lower is better)
  n            : <n>
```

If any individual item's reviewer verdict differed from `human_label`, list the disagreements (up to
10) so the human can investigate calibration gaps.

---

## Summary of CLI calls

| Step | CLI call |
|------|----------|
| E1   | `cub eval-items --db <db> --version <eval_version>` |
| E2   | `cub principles-list --db <db>` |
| E3   | dispatch **cub-reviewer** subagent per item (fresh context) |
| E4   | `cub eval-score --predictions '<json>'` |
| E5   | `cub eval-run-add --db <db> --eval-version <eval_version> --label <label> --agreement <a> --ece <e> --brier <b> --n <n>` |
| E6   | (report to human — no CLI) |

## Invariants

- **Read-only on eval data.** Never call `cub eval-freeze`, `cub label-add`, or `cub gold-add` from
  this procedure.
- **Fresh context per item.** Each reviewer dispatch is independent — no shared history between
  items. The same principles list (from E2) is passed to every item for consistency.
- **Record every run.** Even a run with poor metrics must be recorded via `eval-run-add` so that
  `eval-gate` can compare against it.
- **Real flags only.** Use `--eval-version`, `--label`, `--agreement`, `--ece`, `--brier`, `--n`
  exactly as documented. Do not use phantom flags.
