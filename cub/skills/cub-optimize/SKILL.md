---
name: cub-optimize
description: "Automatic, eval-gated principle optimization: propose principle edits from eval failures, test each candidate against the frozen eval, and accept ONLY changes that improve it — regression-safe training without weights."
---

# CUB Optimize

Provides the `/cub-optimize` procedure: automatic, **eval-gated** principle optimization.
Propose principle edits motivated by eval failures, apply each candidate, re-run the frozen eval,
and **ACCEPT only if `cub eval-gate` returns `pass`**. If the gate fails, **REVERT the change
immediately** — never ship a regression.

## Safety contract

- The eval set is **frozen + human-gold**. This procedure reads it; it never modifies `eval_items`
  or `eval_sets` (**no leakage** from candidate runs back into the eval set).
- Every principle change is **regression-gated**: a change is accepted if and only if
  `cub eval-gate --eval-version <v> --baseline baseline --candidate candidate` returns `pass`.
  Any change that fails the gate is **reverted** before the next candidate is tried.
- One optimization pass per invocation; the candidate set is bounded (≤ 5 candidates per pass)
  to keep the procedure tractable and deterministic.

---

## Required inputs

- `db` — path to the CUB database
- `--version <eval_version>` — the frozen eval set to optimize against (must exist in `eval_sets`)

---

## Step 1 — Discover available eval sets

```
cub eval-list --db <db>
```

Confirm that `<eval_version>` exists in the returned list. If it does not exist, report
"Eval version `<eval_version>` not found" and stop.

---

## Step 2 — Establish the baseline

Run the current reviewer over the frozen eval set to record the **baseline** eval run:

```
/cub-eval --version <eval_version> --label baseline --db <db>
```

This dispatches the **cub-eval** skill which:

1. Fetches the frozen eval items: `cub eval-items --db <db> --version <eval_version>`
2. Fetches the current active principles: `cub principles-list --db <db>`
3. Replays **cub-reviewer** over each item (fresh context, same principles list for every item)
4. Scores predictions: `cub eval-score --predictions '<json>'`
5. Records the run: `cub eval-run-add --db <db> --eval-version <eval_version> --label baseline ...`

Capture the baseline `{agreement, ece, brier, n}` and the `run_id`.

---

## Step 3 — Diagnose failures

```
cub eval-run-latest --db <db> --eval-version <eval_version> --label baseline
```

Retrieve the baseline run record. Inspect the per-item disagreements (items where the reviewer
verdict did not match `human_label`). These failures motivate candidate principle edits:

- A **false positive** (reviewer says `pass`, human says `fail`) suggests the reviewer is too
  permissive — a new principle tightening the acceptance bar may help.
- A **false negative** (reviewer says `fail`, human says `pass`) suggests the reviewer is too
  strict — a clarifying principle relaxing an over-broad rule may help.

Summarise the failure patterns observed (up to 5 representative examples) before proposing candidates.

---

## Step 4 — Propose candidates

Session-reasoning proposes a **small set of principle edits** (at most 5 candidates) directly
motivated by the failures identified in Step 3. Each candidate is one of:

- **Add a new principle** — a clarifying rule that addresses a class of failures.
- **Retire a misfiring principle** — a principle whose broad wording causes consistent
  false negatives; retiring it should recover those cases.

Before proposing, check for **duplicates** against the existing active principles:

```
cub principles-list --db <db>
```

Use `rubric.is_duplicate` judgement: if a proposed principle's intent is already covered by an
existing principle, skip it and propose a different candidate. Do not add redundant rules.

Document each candidate as:
```
Candidate N: <add | retire>
  text: "<principle text>"
  rationale: "<which failure pattern this addresses>"
```

---

## Step 5 — Eval-gate each candidate (the core loop)

For each candidate in order:

### 5a — Apply the candidate change

- **Add**: `cub principle-add --db <db> --text "<principle text>"`
- **Retire**: `cub principle-retire --db <db> --text "<principle text>"`

### 5b — Run the eval with the candidate principle set

```
/cub-eval --version <eval_version> --label candidate --db <db>
```

This replays the reviewer over the **same frozen eval set** using the updated principle set.
Records a new eval_run with label `candidate`.

### 5c — Gate the candidate

```
cub eval-gate --db <db> \
  --eval-version <eval_version> \
  --baseline baseline \
  --candidate candidate
```

Returns `{pass, reason, deltas}` where `deltas` includes `agreement_delta` and `ece_delta`.

**Decision rule:**

- If `pass = true` → **ACCEPT** the candidate. The principle set now includes this change.
  Immediately advance the baseline by re-running the eval with the updated principle set:

  ```
  /cub-eval --version <eval_version> --label baseline --db <db>
  ```

  This records a new `baseline` eval_run reflecting the improved state.
  The next candidate is then gated against this advanced baseline — not the stale original —
  so a candidate that regresses vs the latest accepted state is correctly rejected.
  Each candidate is gated against the current best (post-accept) state; a candidate that
  regresses vs the latest accepted state is reverted.
- If `pass = false` → **REVERT the change immediately** (do NOT re-run baseline — the principle
  set is unchanged, so the existing baseline still holds):
  - If the candidate was an **add**: `cub principle-retire --db <db> --text "<principle text>"`
  - If the candidate was a **retire**: `cub principle-add --db <db> --text "<principle text>"`
  
  Never keep a change that fails the gate. Log the rejection reason for the report.

Repeat 5a–5c for each remaining candidate.

---

## Step 6 — Report

After processing all candidates, report to the human:

```
Optimization complete (eval_version: <eval_version>)

Baseline: agreement=<a0>  ece=<e0>  brier=<b0>  n=<n>

Candidates tried: <N>

  Accepted (<k> of <N>):
    Candidate 1: <description>  → agreement Δ=+0.04, ece Δ=-0.02
    ...

  Rejected (<N-k> of <N>):
    Candidate M: <description>  → <reason from eval-gate>
    ...

New principle set: <count> active principles
```

If no candidates were accepted, note: "No improvements found in this pass; principle set unchanged."

---

## Summary of CLI calls

| Step | CLI call |
|------|----------|
| 1    | `cub eval-list --db <db>` |
| 2    | `/cub-eval --version <eval_version> --label baseline --db <db>` |
| 3    | `cub eval-run-latest --db <db> --eval-version <eval_version> --label baseline` |
| 4    | `cub principles-list --db <db>` (dedup check via `rubric.is_duplicate`) |
| 5a   | `cub principle-add --db <db> --text "..."` or `cub principle-retire --db <db> --text "..."` |
| 5b   | `/cub-eval --version <eval_version> --label candidate --db <db>` |
| 5c   | `cub eval-gate --db <db> --eval-version <eval_version> --baseline baseline --candidate candidate` |
| 5c✓  | ACCEPT (pass=true): `/cub-eval --version <eval_version> --label baseline --db <db>` (advance baseline) |
| 5c↩  | REVERT (pass=false): `cub principle-retire` (undo add) or `cub principle-add` (undo retire); do NOT re-run baseline |
| 6    | (report to human — no CLI) |

---

## Invariants

- **Eval set is frozen + human-gold.** Never call `cub eval-freeze`, `cub label-add`, `cub gold-add`,
  or any write to `eval_items` / `eval_sets` from this procedure. No leakage from candidate runs.
- **Regression-gated: accept only if pass.** A principle change is adopted if and only if
  `cub eval-gate` returns `pass`. Any change that fails the gate is **REVERTED** before proceeding.
  The principle set is always left in a state that is ≥ the baseline.
- **Baseline advanced after every ACCEPT.** After accepting a candidate, `/cub-eval --version
  <eval_version> --label baseline` is re-run to record the improved state as the new baseline.
  Subsequent candidates gate against this advanced baseline — never the stale original.
  On REVERT, the baseline is NOT re-run (the principle set is unchanged, so the baseline holds).
- **Bounded candidate set.** At most 5 candidates per invocation. The procedure does not loop.
- **Dedup before proposing.** Each candidate is checked against existing principles via
  `cub principles-list` and `rubric.is_duplicate` to avoid adding redundant rules.
- **Real flags only.** Use `eval-list`, `cub eval-items`, `cub principles-list`,
  `cub principle-add`, `cub principle-retire`, `/cub-eval`, `cub eval-gate`,
  `cub eval-run-latest` exactly as documented. Do not invent phantom flags.
- **One pass per invocation.** Re-invoke `/cub-optimize` to run another pass after reviewing the
  report.

---

## Demo sets are CANDIDATE changes — eval-gate them like principles

A set of few-shot demos selected via `cub demos-select` is a **candidate change** to the reviewer
context, subject to the same accept/revert discipline as principle edits.

### Wiring a demo set through eval-gate

1. **Select the demo set** (Phase O):
   ```
   cub demos-select --db <db> [--query <topic>] [--k N]
   ```
   This returns the top-K gold examples ranked by relevance + diversity + clarity. Only gold
   examples (graded_by=human, held_out=1, human_competence=backed) are eligible.

2. **Run the eval WITH the demos injected** into the reviewer context as few-shot examples:
   ```
   /cub-eval --version <eval_version> --label candidate --db <db>
   ```
   Inject the selected demos into the reviewer's prompt (alongside the active principles) for
   every item in this run.

3. **Gate the candidate**:
   ```
   cub eval-gate --db <db> \
     --eval-version <eval_version> \
     --baseline baseline \
     --candidate candidate
   ```

4. **Accept or revert** (same rule as principles):
   - `pass=true` → keep the demos in the reviewer context; advance the baseline.
   - `pass=false` → **discard** the demo set; do NOT inject demos in production runs.
     Never keep a demo set that regresses the eval.

The integrity invariant is identical to principles: no ungated change to the reviewer context
reaches production. A demo set that fails `eval-gate` is treated exactly like a rejected principle.
