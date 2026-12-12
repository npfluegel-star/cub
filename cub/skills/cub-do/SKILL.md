---
name: cub-do
description: "The unifying entry-point skill for /cub-do <task> [--target <repo>]. Resolves the target, persists session-state, decides scope (single vs multi-task), constructs briefs with baseline-guarded checks, drives each task to convergence via cub-orchestrator, and reports results. For high_stakes or abstain/low-confidence work, runs cub-verify-loop before declaring done."
---

# CUB Do — Zero-Assembly Completion

The `/cub-do <task> [--target <repo>]` command drives a task (or batch of tasks) from a plain-language description to merged, reviewed code. It composes the **cub-session**, **cub-intake**, and **cub-orchestrator** skills — invoke those sub-procedures by name rather than re-implementing them here.

## Step 1 — Resolve target and persist session-state

**Resolve the target repo:**

- If `--target <repo>` was provided, use that path.
- Otherwise, use `$PWD`.

Record `target` as the resolved absolute path.

**Persist session-state immediately** (apply the **cub-session** discipline for the rest of this task):

```
cub state-set --project <target> \
  --goal "<task description>" \
  --current-focus "scope decision" \
  --next-action "construct brief or run cub-intake"
```

Then add one plan item per step in this procedure:

```
cub state-plan-add --project <target> --item "resolve target + persist state"
cub state-plan-add --project <target> --item "decide scope"
cub state-plan-add --project <target> --item "construct brief/check"
cub state-plan-add --project <target> --item "run to convergence"
cub state-plan-add --project <target> --item "report results"
```

Mark the first step done immediately:

```
cub state-plan-check --project <target> --item "resolve target + persist state"
```

Keep state current throughout: call `cub state-set --project <target> --current-focus ... --next-action ...` as focus shifts, `cub state-plan-check` as steps complete, and `cub state-decision-add --project <target> --text ...` for key decisions.

## Step 2 — Decide scope

Using session reasoning, examine the task description (and any pasted notes):

- **Single deliverable** — the input describes exactly one self-contained change → proceed to **Step 3** to construct a single brief.
- **Multiple or ordered deliverables, or the input is raw notes / a spec** → follow the **cub-intake** procedure (`cub order-tasks` → per-task baseline-guard + orchestrator + `cub advance-target`, halting dependents on failure). Skip Steps 3 and 4 of this document — cub-intake drives everything; resume at **Step 5** for the final report.

Record the scope decision:

```
cub state-decision-add --project <target> --text "scope: single|multi — <reason>"
```

```
cub state-plan-check --project <target> --item "decide scope"
```

## Step 3 — Construct the brief and baseline-guard the check

### 3a — Infer goal, constraints, surface project memory, and identify available sources

From the task description, extract:

- `goal` — one sentence stating what must be true when the task is done
- `acceptance_criteria` — a bullet list of testable conditions
- `constraints` — always include "repo-relative paths only — never absolute paths"; add any task-specific constraints
- `available_sources` — list of connector names the worker may query read-only for grounding (e.g. `["Affinity", "Harmonic", "Notion"]`). Set this when the task involves research or diligence on real entities that benefit from live connector data. Default to an empty list `[]` for pure code tasks that need no real data grounding.
- `task_type` — classify the task as one of: `coding`, `research`, `writing`, `diligence`, `architecture`. Use the following classification rules:
  - **`research`**: task involves quant/analysis/data/research — keywords: research, analysis, analyze, quantitative, quant, data, investigate, study, benchmark
  - **`writing`**: task involves memo/prose/draft/writing — keywords: write, writing, memo, prose, draft, document, narrative, report (when non-code), blog
  - **`architecture`**: task involves system design, architecture, technical design decisions — keywords: architecture, design, system design, schema, ADR
  - **`diligence`**: task involves due diligence, vetting, or deep review — keywords: diligence, due diligence, vet, audit, review (when non-code)
  - **`coding`** (default): implement, build, refactor, fix, add, code, test, feature, bug — or when in doubt; this is the safe fallback

  Include `task_type` in the brief so the orchestrator can route to the right specialist agent.

Fetch project memory to include in the brief context:

```
cub memory-list --project <target> --db <db> --query "<goal>" --limit 15
```

Capture the result as `project_memory`. Include it in the brief as a **PROJECT MEMORY** block so the worker and reviewer both benefit from prior recorded decisions, conventions, and solutions. Even single tasks benefit from accumulated memory. (If the list is empty, omit the block.)

### 3b — Synthesize an objective check (code-shaped tasks)

If the task has a clear, objective completion signal (a test, a lint check, a build command, a file-existence assertion):

1. Write a shell command that exits 0 iff the acceptance criteria are satisfied. The check must be deterministic, side-effect-free, and require no network access.
2. Encode it as:

   ```json
   {"check_command": "<shell command, exit 0 = pass>", "test_files": {}}
   ```

3. Baseline-guard it:

   ```
   cub baseline-guard --target <target> --check-json '{"check_command":"...","test_files":{}}'
   ```

   - `fails: true` → proceed; the check is verified.
   - `fails: false` → regenerate the check once (tighten the assertion). Re-run `cub baseline-guard`. If still `fails: false`, set `check_unverified`, escalate to the human, and stop.

**Check precedence: natural check → evidence check → reviewer-only**

For a task with **no natural objective check** (research, analytical, quantitative, or documentation tasks), do NOT immediately omit `check_command`. First attempt to synthesize ≥1 evidence check from the pattern library below. Only if no meaningful evidence check can be synthesized (genuinely unverifiable prose) should you omit `check_command` entirely and let the **cub-reviewer** govern (reviewer-only fallback).

**Critic gate (`high_stakes`):** For tasks that reach the reviewer-only fallback — where the cub-reviewer is the sole arbiter and there is no programmatic check — set `high_stakes=true` (ON by default) when invoking the orchestrator. This activates the adversarial critic gate in the done branch, providing a second independent opinion exactly where the reviewer is weakest. For tasks with a natural check or a verified evidence check, `high_stakes` defaults to `false` (the objective check already provides the primary signal). Allow explicit opt-in/out: if the task description contains `--high-stakes` or `--no-high-stakes`, honor it. Always pass `high_stakes` to the orchestrator.

### Evidence checks for tasks with no natural test

These patterns express a `check_command` (+ optional `test_files`) using the same baseline-guarded mechanism. The check **must fail on baseline** (before the artifact/figure/citation exists) — verify this with `cub baseline-guard` as in step 3b above.

**Pattern 1 — recompute-and-compare**
Recompute a key figure a second, independent way (different formula or from raw inputs) and assert it matches the reported value within a tolerance. The script exits 0 only if `|a - b| <= tol`.

Example `check_command`:
```
python3 -c "
import json, sys
data = json.load(open('output/results.json'))
reported = data['key_figure']
recomputed = data['raw_a'] / data['raw_b']   # independent formula
tol = 0.01
assert abs(reported - recomputed) <= tol, f'Mismatch: {reported} vs {recomputed}'
"
```
Baseline behavior: the output file does not yet exist → exits non-zero → `fails: true` confirmed.

**Pattern 2 — range/sanity invariants**
Assert that units, magnitudes, and base-rate bounds hold (e.g. a percentage is in [0, 100]; a count ≤ the population; dimensional consistency). Exits 0 only if all invariants pass.

Example `check_command`:
```
python3 -c "
import json
data = json.load(open('output/results.json'))
pct = data['market_share_pct']
assert 0 <= pct <= 100, f'Percentage out of range: {pct}'
count = data['cohort_count']
population = data['total_population']
assert count <= population, f'Count exceeds population: {count} > {population}'
"
```
Baseline behavior: output file absent → exits non-zero → `fails: true` confirmed.

**Pattern 3 — source-presence**
Assert that every quantitative claim in the artifact carries a retrievable citation. For example, grep that each reported number is accompanied by a `[source: ...]` marker.

Example `check_command`:
```
python3 -c "
import re, sys, pathlib
text = pathlib.Path('output/report.md').read_text()
lines = text.splitlines()
for m in re.finditer(r'\b\d[\d,.%]*\b', text):
    start = text.rfind('\n', 0, m.start()) + 1
    end = text.find('\n', m.end())
    line = text[start:(end if end != -1 else len(text))]
    assert re.search(r'\[source:', line), f'Number {m.group()!r} at offset {m.start()} has no [source:] citation on its line'
"
```
Baseline behavior: report file absent → exits non-zero → `fails: true` confirmed.

**Pattern 4 — independent-model**
Recompute the key figure using a DIFFERENT method (different formula, different algorithm, or a small Monte Carlo simulation) and assert the result matches within tolerance. This catches errors in the shared method that a simple recompute-and-compare (same formula, different code path) cannot detect.

Example `check_command`:
```
python3 -c "
import json, sys
data = json.load(open('output/results.json'))
reported = data['irr']
# Independent check: approximate IRR via Newton's method on the cash flows
cf = data['cash_flows']
r = 0.1
for _ in range(1000):
    npv = sum(c / (1+r)**t for t, c in enumerate(cf))
    dnpv = sum(-t * c / (1+r)**(t+1) for t, c in enumerate(cf))
    if dnpv == 0: break
    r -= npv / dnpv
tol = 0.005
assert abs(reported - r) <= tol, f'IRR mismatch: reported={reported:.4f} vs independent={r:.4f}'
"
```
Baseline behavior: output file absent → exits non-zero → `fails: true` confirmed.

**Pattern 5 — sensitivity-sweep**
Vary key inputs ±range and assert the CONCLUSION (sign, threshold, or ranking) remains robust across the sweep, OR report the break-point where the conclusion flips. The check exits 0 if the conclusion holds for all sweep points; exits non-zero and prints the break-point if the conclusion is fragile.

The artifact precomputes NPV at several growth rates into a dict `{"growth_npv": {"0.05": 120, "0.07": 95, "0.09": 68, ...}}` — the check reads those precomputed values and asserts the CONCLUSION (e.g. NPV stays positive / ranking holds) across the swept range.

Example `check_command`:
```
python3 -c "
import json, sys
data = json.load(open('output/results.json'))
# growth_npv is a dict of {growth_rate_str: npv} precomputed by the artifact
growth_npv = data['growth_npv']  # e.g. {'0.04': 210, '0.06': 150, '0.08': 95, '0.10': 42}
base_npv = data['base_npv']
breakpoints = []
for rate_str, npv in growth_npv.items():
    if (npv < 0) != (base_npv < 0):  # conclusion (sign) flips
        breakpoints.append(float(rate_str))
base_growth = data['assumed_growth_rate']
assert not breakpoints or abs(breakpoints[0] - base_growth) >= 0.01, \
    f'Conclusion flips at {breakpoints[0]:.3f} — within 1pp of base assumption; result is fragile'
"
```
Baseline behavior: output file absent → exits non-zero → `fails: true` confirmed.

**Pattern 6 — real-data-cross-check**
Assert that a key figure in the artifact matches a real value fetched via grounding (recorded in `grounding.json` by the worker's read-only connector calls) within a tolerance. This pattern is ONLY valid when the brief includes AVAILABLE SOURCES; the worker records the real value read-only into `grounding.json` before the check runs.

Example `check_command`:
```
python3 -c "
import json, sys
artifact = json.load(open('output/results.json'))
grounding = json.load(open('output/grounding.json'))  # written by worker, read-only connector data
reported_arr = artifact['arr_usd']
real_arr = grounding['company_arr_usd']               # pulled from connector (read-only)
tol_pct = 0.10                                        # 10% tolerance for real-data comparison
assert abs(reported_arr - real_arr) / max(real_arr, 1) <= tol_pct, \
    f'ARR mismatch: artifact={reported_arr} vs grounding={real_arr}'
"
```
Baseline behavior: output and grounding files absent → exits non-zero → `fails: true` confirmed.
**Safety:** the worker ONLY reads the connector (read-only grounding); it writes only `grounding.json`. The check itself never calls any connector — it reads the pre-recorded `grounding.json`.

**Deep-verification synthesis rule (research domain):**
When a task is `task_type=research` (quant/analytical work), recompute-and-compare ALONE is INSUFFICIENT — you MUST synthesize ≥1 **deep verification check** — independent-model, sensitivity-sweep, or real-data-cross-check. This requirement is keyed on the **research domain**, independent of `high_stakes`: a shallow Pattern-1 recompute first does NOT satisfy this rule and does NOT remove the deep-verification obligation. A recompute-and-compare alone (Pattern 1) is NOT sufficient for research because it reuses the same method and cannot catch shared-method errors. The deep check must be baseline-guarded (must fail on baseline). If the task also needs a real-data-cross-check, it may only be used when AVAILABLE SOURCES are listed in the brief.

**Synthesizing the evidence check:** pick the pattern(s) that apply to the task; write a concrete script; run `cub baseline-guard --target <target> --check-json '{"check_command":"...","test_files":{}}'` and confirm `fails: true`. If the result is `fails: false`, tighten the assertion or try a different pattern. If no pattern yields a meaningful check, fall through to **reviewer-only**.

**Bandit policy data — check_pattern logging:** After choosing the check pattern (recompute-and-compare, range-sanity, source-presence, independent-model, sensitivity-sweep, real-data-cross-check, or reviewer-only), log the decision so the bandit policy accrues data for this choice:

```
cub decision-log-add --db <db> --id <job_id>-check_pattern \
  --decision-point check_pattern \
  --action <chosen_pattern_name> \
  --job-id <job_id> \
  --context '{"task_type":"<task_type>"}'
```

The outcome is backfilled when the job resolves (passed → reward 1.0; escalated → reward 0.0). The heuristic still chooses the pattern for now; the decision log accrues data so `cub policy-recommend --decision-point check_pattern` can advise in future runs.

```
cub state-plan-check --project <target> --item "construct brief/check"
```

## Step 4 — Run to convergence via cub-orchestrator

Follow the **cub-orchestrator** procedure with the brief from Step 3:

```
cub job-create --db <db> --job-id <job_id> --brief <brief_path>
```

Then dispatch the routed specialist (per `task_type` from the brief — **cub-worker** for coding/architecture/diligence/fallback, **cub-research-analyst** for research, **cub-writer** for writing) for each iteration, run `cub commit` / `cub check` after each, dispatch **cub-reviewer**, and act on the reviewer's `state` field:

- `state = "done"` →
  ```
  cub job-set-status --db <db> --job-id <job_id> --status passed
  cub review-capture \
    --task-context "<goal>" \
    --artifact "<diff>" \
    --reviewer-state done \
    --reviewer-confidence <conf>
  ```
  `review-capture` queues the provisional artifact into the GLOBAL review db (idempotent via content-hash). No `--db` needed — it defaults to `$CUB_REVIEW_DB` / `~/.cub/review.db`.

  **Note:** For `high_stakes` jobs, the cub-orchestrator runs the adversarial critic gate at this done-candidate point before marking the job passed. The critic gate is transparent here — it is managed inside cub-orchestrator; this skill does not re-implement it. See cub-orchestrator for the critic-gate done-branch logic.
  Stop.

- `state = "improving"` → pass `revision_instructions` to the next **cub-worker** iteration; continue.

- `state = "stuck"` →
  ```
  cub job-set-status --db <db> --job-id <job_id> --status escalated
  cub review-capture \
    --task-context "<goal>" \
    --artifact "<diff>" \
    --reviewer-state stuck \
    --reviewer-confidence <conf>
  ```
  `review-capture` queues the provisional artifact into the GLOBAL review db (no `--db` needed).
  Stop; surface to the human.

Iteration and wall-clock ceilings apply as specified in the **cub-orchestrator** skill; a `verdict="pass"` with `state="improving"` is a low-confidence pass — do not stop.

```
cub state-plan-check --project <target> --item "run to convergence"
```

### MANDATORY: cub-verify-loop gate (before reporting done)

Before reporting results, run the verify trigger to decide whether the diversified verification loop is required:

```
cub verify-trigger --db <db> --item "<goal>" --job-id <job_id> \
  --reviewer-confidence <confidence> --graded-verdict <verdict>
```

If `fires` is `true`, you **MUST** invoke the **cub-verify-loop** skill to completion before proceeding to Step 5 (it records rounds and routes divergence→adjudicated / convergence→corroborated). Never present Claude-only agreement as certified.

## Step 5 — Report results

Print a concise summary:

- **Per-task status**: done / escalated / skipped / check_unverified
- **What changed**: files modified, tests added, key decisions made
- **Where the work is**: branch name, worktree path (if still open), or merged commit SHA
- **Escalations**: any tasks that require human review, with the last `revision_instructions` from the reviewer

Then close the session:

```
cub state-set --project <target> --status done
cub state-plan-check --project <target> --item "report results"
```

## Invariants

- Always resolve `--target` before touching session-state; never hard-code a path.
- Always call `cub state-set` first — do not defer session-state to "after the work is done."
- Always baseline-guard a synthesized check before running the orchestrator; never skip this step.
- A task marked `check_unverified` is never run; its dependents are also skipped.
- `cub review-capture` is always called on stop (done or stuck) to queue the provisional artifact into the GLOBAL review db. No `--db` flag — it resolves to `$CUB_REVIEW_DB` / `~/.cub/review.db` automatically.
- The provisional row lives ONLY in the review db; the human confirms via `/cub-review`.
- For multi-task input, delegate entirely to **cub-intake**; do not re-implement its ordering or dependency logic here.
- `high_stakes` is always passed to the orchestrator and defaults ON for reviewer-only (no-natural-check) tasks; for tasks with a natural or evidence check it defaults to `false`. Honor explicit `--high-stakes` / `--no-high-stakes` flags from the task description.
- Cite only real `cub` subcommands (`state-set`, `state-plan-add`, `state-plan-check`, `state-decision-add`, `baseline-guard`, `job-create`, `job-set-status`, `review-capture`, `order-tasks`, `advance-target`, `commit`, `check`). No phantom flags.
