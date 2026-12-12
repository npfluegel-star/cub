---
name: cub-reviewer-intelligence
description: "Two commands: /cub-learn distills human feedback into principles and validates them with synthetic probes autograded by cub-reviewer; /cub-review surfaces low-confidence iterations and contested probes for human grading. For abstain/unsure/low-confidence (< 0.7) work, runs cub-verify-loop before done. Maintains a calibrated gold set; only human grades ever call cub gold-add."
---

# CUB Reviewer Intelligence

Manages the learning and calibration loop for the CUB reviewer. Provides two commands:

- `/cub-learn` — extract principles from feedback, validate with probes, calibrate the reviewer
- `/cub-review` — surface items needing human judgment and collect grades

## INVARIANT (enforced throughout)

**Only human grades create gold.** The commands `cub gold-add`, `cub probe-grade` (with a human verdict), and `cub feedback-add` may only be called when a human has explicitly provided a judgment. Synthetic probes autograded by the **cub-reviewer** subagent NEVER call `cub gold-add`. Violating this invariant corrupts the gold set and invalidates the calibration score.

---

## /cub-learn

Invoke when the human has provided feedback on a completed job (e.g., "the reviewer was too strict about X" or "it should have caught Y"). Distills that feedback into durable principles, then validates them with a probe cycle.

### Required inputs

- `db` — path to the CUB database
- `feedback_text` — the raw feedback from the human (may be a quoted string or a path to a file)
- `job_id` — the job this feedback refers to (required for recording)
- `n` — the iteration number within that job (required for recording)

### L0 — Ingest human-adjudicated critic_right cross-checks (pre-step)

Before recording the immediate feedback (L1), pull any cross-check rows where a human adjudicated that the critic's objection HELD — meaning the reviewer rubber-stamped a real error it should have caught. These adjudications **are human judgments** (the human investigated the evidence and decided), so they satisfy the only-human-grades-create-gold INVARIANT and may legitimately call `cub feedback-add`.

```
cub crosscheck-list --outcome critic_right --not-distilled
```

No `--db` flag — `crosscheck-list` defaults to the GLOBAL review db (`$CUB_REVIEW_DB` / `~/.cub/review.db`) where crosscheck rows now live.

The `--not-distilled` flag restricts results to rows where `distilled_at IS NULL`, enforced at the DB level — the same `critic_right` crosscheck can never be double-ingested into the reviewer principle pipeline.

For each returned row, extract the text to use as feedback: prefer the row's `lesson` field (a generalizable takeaway recorded during adjudication); if `lesson` is empty, fall back to `divergence_note` (the critic's original objection).

For each row, record it as feedback:

```
cub feedback-add --db <db> --id cc-<row.id> --job-id crosscheck-<row.id> --n 0 \
  --human-verdict fail --note "<lesson or divergence_note>"
```

Where:
- `--id cc-<row.id>` — a **deterministic** id derived from the crosscheck row id (e.g. `cc-abc123`). Using a deterministic id is required: if a crash occurs between `feedback-add` and `crosscheck-mark-distilled`, the re-run re-issues `feedback-add` with the SAME id — which is a clean no-op (the store uses `INSERT OR IGNORE`). A random id would double-ingest on re-run.
- `--job-id crosscheck-<row.id>` — use `crosscheck-<row.id>` (no real job to reference; this labels the source)
- `--n 0` — there is no iteration number for cross-check–sourced feedback
- `--human-verdict fail` — the adjudication established the reviewer failed to catch a real error
- `--note` — the lesson or critic objection (real flag; do NOT use phantom `--text`)

After recording each row's feedback, immediately mark the crosscheck row as distilled so it cannot be re-ingested:

```
cub crosscheck-mark-distilled --id <row.id>
```

Then record a durable PROJECT memory note for this correction — so the lesson accrues to the target repo's memory, not just to the generic principle pipeline. The `--project` is the **stable target repo path** (the repo root the worker operated on — the same value passed as `--project $PWD` to `cub state-*` and used by `cub memory-list --project`). This is NOT the ephemeral `worktree_path` (which is `<target_dir>-cub-<job_id>` and is different per job). If only `worktree_path` is available, derive the stable project path by stripping the `-cub-<job_id>` suffix:

```
cub memory-add --db <db> --project <project> --kind correction \
  --title "<short lesson derived from lesson or divergence_note>" \
  --content "<full lesson or divergence_note text>" \
  --source cc-<row.id>
```

This is additive — it records a project-scoped `correction` memory alongside the generic principle (which flows through L2). The store dedups on `(project, kind, title)`, so duplicate crosschecks produce a clean no-op.

**Invariant satisfied:** The `critic_right` adjudication was a human judgment (the human investigated the actual diff/artifact with evidence before deciding). Calling `cub feedback-add` here is legitimate. The resulting feedback flows through the EXISTING distill→principle→synthetic-probe-validation path (L2 onward); do not duplicate that machinery.

**Crash-window safety — two-layer guarantee:** There is a two-step window between `feedback-add` and `crosscheck-mark-distilled`. If a crash occurs between them, the crosscheck row stays un-distilled and the re-run re-pulls it. Safety is guaranteed by two cooperating layers:

1. **Deterministic id** (`cc-<row.id>`): the re-run issues `feedback-add` with the SAME id. The store uses `INSERT OR IGNORE`, so the second call is a clean no-op (`added: false`) — no duplicate row, no IntegrityError.
2. **`distilled_at` filter** (`--not-distilled`): once `crosscheck-mark-distilled` succeeds, the row is excluded from all future pulls.

Layer 1 handles the crash-between-the-two-steps case; layer 2 prevents re-pulls once both steps complete. Neither layer alone is sufficient — both are required.

After completing L0, continue to L1 to record the immediate human feedback (if any). The critic_right feedback entries now appear in the undistilled queue and will be picked up in L2 alongside any L1 feedback.

### L1 — Record the feedback

Generate a unique `feedback_id` (e.g. `fb-<timestamp>-<short-random>`). Then:

```
cub feedback-add --db <db> --id <feedback_id> --job-id <job_id> --n <n> \
  --human-verdict <"pass" or "fail"> --note "<feedback_text>"
```

This persists the raw feedback. Capture the returned `id` (same as `feedback_id`).

### L2 — Distill into candidate principles (session reasoning)

Read all undistilled feedback:

```
cub feedback-list --db <db> --undistilled
```

Using session reasoning, extract 1–5 candidate principles from the returned feedback entries. Each principle must be:
- A single, actionable rule the reviewer should apply (e.g., "prefer minimal diffs; reject changes that rewrite correct code")
- Falsifiable: it must be possible to write a diff that violates it and one that satisfies it
- Unique: check for near-duplicates before adding

For deduplication, first fetch the current list:

```
cub principles-list --db <db>
```

For each candidate principle, check whether the list already contains a semantically equivalent rule. If so, discard the candidate (do not add duplicates). For each genuinely new principle, generate a unique `principle_id` (e.g. `pr-<slug>-<short-random>`) and choose a `domain` from exactly {`bad-guardrail`, `stop-gate`, `quality-tier`}:

```
cub principle-add --db <db> --id <principle_id> --text "<principle_text>" \
  --domain <domain> --source-feedback-id <feedback_id>
```

Capture the returned `id` for each added principle.

For each genuinely new principle just added, also record a durable PROJECT correction memory so the lesson is captured at the target-repo level (not just in the generic principle store). The `--project` is the **stable target repo path** (the same value passed as `--project $PWD` to `cub state-*` and used by `cub memory-list --project` reads). This is NOT the ephemeral `worktree_path` (which is `<target_dir>-cub-<job_id>` and changes per job). Using the stable project key is the same scheme used for state and memory reads — writes and reads must match. This call is ADDITIVE — it records alongside (not instead of) the principle:

```
cub memory-add --db <db> --project <project> --kind correction \
  --title "<one-line summary of the principle>" \
  --content "<principle_text>" \
  --source <feedback_id>
```

The store dedups on `(project, kind, title)` — identical lessons from different runs produce a clean no-op.

After adding all principles, mark each source feedback entry as distilled:

```
cub feedback-mark-distilled --db <db> --id <feedback_id>
```

### L3 — Probe cycle for each new principle

For each `principle_id` added in L2:

#### L3a — Generate contrast probes (session reasoning)

Using session reasoning, generate 2 contrast probes for this principle:
- **Positive probe**: a (scenario, candidate-answer) pair where the answer clearly satisfies the principle — the reviewer should return `"pass"`
- **Negative probe**: a (scenario, candidate-answer) pair where the answer clearly violates the principle — the reviewer should return `"fail"`

Each probe has:
- `probe_id`: e.g. `<principle_id>-pos-1` and `<principle_id>-neg-1`
- `scenario`: the goal/context string (what the worker was trying to do)
- `candidate_answer`: the diff/answer text being judged
- `intended_verdict`: `"pass"` (positive) or `"fail"` (negative)
- `is_contrast`: `"1"` for contrast probes

#### L3b — Autograde each probe by dispatching cub-reviewer

For each probe, dispatch the **cub-reviewer** subagent with a message containing:

- **DIFF**: `<probe.candidate_answer>`
- **GOAL**: `<probe.scenario>`
- **ACCEPTANCE CRITERIA**: `["satisfies the principle under test"]`
- **CHECK RESULT**: `{"exit_code": 0, "stdout": "", "stderr": ""}` (synthetic; check is notional)
- **PRINCIPLES**: the single principle being probed (id + text)
- **CONSTRAINTS**: `[]`

Parse the cub-reviewer's JSON output. Capture `verdict` and `confidence`.

Determine whether the autograde agreed:
- agreed if `verdict == probe.intended_verdict`
- disagreed otherwise

#### L3c — Record the probe

```
cub probe-add --db <db> --id <probe_id> \
  --principle-id <principle_id> \
  --scenario "<probe.scenario>" \
  --candidate-answer "<probe.candidate_answer>" \
  --intended-verdict <probe.intended_verdict> \
  --is-contrast 1 \
  --reviewer-verdict <verdict> \
  --reviewer-confidence <confidence> \
  --status <"surfaced" if disagreed, "pending" if agreed>
```

Set `--status surfaced` when the reviewer's verdict DISAGREES with the intended verdict (contested). Use `--status pending` when they agree.

#### L3d — Update clean streak and calibration

If the reviewer agreed (verdict matches intended_verdict):

```
cub clean-streak-bump --db <db> --principle-id <principle_id>
```

Check the returned `clean_streak`. If `clean_streak >= 3` (meaning the reviewer has correctly autograded 3 consecutive probes for this principle):

```
cub set-calibrated --db <db> --principle-id <principle_id>
```

If the reviewer disagreed, reset the clean streak:

```
cub clean-streak-reset --db <db> --principle-id <principle_id>
```

### L4 — Report

After processing all new principles, report:
- How many principles were added vs. deduplicated
- For each added principle: its id, text, probe results (positive/negative agreed?), and whether it reached calibrated status

---

## /cub-review

Invoke periodically or when the human asks to review pending items. Surfaces low-confidence iterations and contested probes for human judgment.

### Required inputs

- `db` — path to the CUB database

### R1 — Surface low-confidence iterations and escalated jobs

```
cub reviewable --db <db>
```

This returns iterations (across all jobs) where `needs_review=1` and no human feedback has been recorded yet. For each returned iteration, present to the human:

- Job ID and iteration number
- The diff (truncated if long)
- The reviewer's verdict and confidence
- The revision instructions (if verdict was fail)

Ask the human: "Do you agree with this verdict? (yes/no, and any notes)"

For each human response:
- If the human agrees: no action needed (the iteration record stands).
- If the human disagrees or provides additional feedback: run the cub-learn procedure with the human's notes as feedback_text, using this iteration's job_id and n.

**INVARIANT:** Do not call `cub gold-add` from this step — human disagreement triggers the cub-learn procedure, not direct gold creation.

Also surface escalated jobs — these are jobs that terminated abnormally and require human inspection:

```
cub job-list --db <db> --status escalated
```

For each returned job, present to the human:

- Job ID
- Goal (what the job was trying to accomplish)
- Why it escalated (check the job record's `detail` or latest iteration for context)

Ask the human: "How should this escalated job be handled? (retry / abandon / investigate)"

### R2 — Surface contested probes

```
cub probe-list --db <db> --status surfaced
```

This returns probes that the autograder got wrong (reviewer verdict disagreed with intended verdict) and that were written with `--status surfaced` by the L3 probe writer. For each surfaced probe, present to the human:

- The probe's scenario, candidate-answer, principle text, intended verdict, and reviewer verdict

Ask the human: "What should the correct verdict be? (pass/fail)"

Then ask: "How confident are you in this grade? (backed / unsure / abstain)"

- **backed** — record the verdict; `cub probe-grade` proceeds normally:

```
cub probe-grade --db <db> --probe-id <probe_id> --verdict <human_verdict>
```

`cub probe-grade` records the human verdict and updates the probe's status to `human_graded`, and if the human verdict matches the intended verdict, it creates a gold item. If the human's verdict matches the reviewer (not the intended), the principle text may need refinement.

- **unsure** or **abstain** — skip `cub probe-grade` (do not record a verdict). **MANDATORY verify-loop trigger:** When the reviewer confidence is < 0.7, or when a grading returns unsure/abstain, you MUST run the diversified verification loop — invoke the **cub-verify-loop** skill (the structured looped form) rather than a bare `/cub-crosscheck` call. Gate it with:

  ```
  cub verify-trigger --db <db> --item "<probe scenario>" \
    --reviewer-confidence <confidence> --graded-verdict <verdict>
  ```

  If `fires` is `true`, invoke **cub-verify-loop** to completion (it records rounds and routes divergence→adjudicated / convergence→corroborated) before proceeding. The **non-shrink rule** applies: an unsure/abstain response here does not count as a confirming grade and cannot influence the audit rate.

### R2b — Surface un-adjudicated cross-check divergences

Cross-check divergences are cases where `/cub-crosscheck` found that the cub-reviewer and cub-critic disagreed on a verdict. These require human adjudication: the human must investigate the evidence and decide who was right — do NOT rubber-stamp the critic, just as you do not rubber-stamp the reviewer.

```
cub crosscheck-list --disagreements --unadjudicated
```

No `--db` flag — routes to the GLOBAL review db automatically.

For each returned row, present to the human:

- The task context and artifact being judged
- `reviewer_verdict` — what the cub-reviewer decided
- `critic_verdict` — what the cub-critic decided
- `divergence_note` — the critic's specific objection (why it disagreed)

Ask the human to **investigate the actual evidence** (read the diff, check the code, verify the objection) and adjudicate:

```
cub crosscheck-adjudicate --id <id> --outcome <outcome> [--lesson "<generalizable takeaway>"]
```

The three outcome values and what they mean:

- **`critic_right`** — the critic's objection held up under inspection; the reviewer rubber-stamped a real error it should have caught. These adjudications feed `/cub-learn` to harden the reviewer: a critic_right adjudication is evidence the reviewer's calibration is off.
- **`original_right`** — the critic was wrong; the original reviewer verdict held up. The critic's objection did not withstand scrutiny.
- **`productive`** — the critic's objection did not hold but adjudicating it forced a genuine improvement to the work or the reviewer's reasoning. The divergence was worth surfacing even if the original verdict stands.

**Philosophy:** The human adjudicates with EVIDENCE — verify the critic's objection against the actual diff or artifact before deciding. Consistent with `/cub-crosscheck`, neither the reviewer nor the critic is trusted blindly; the human is the final arbiter based on evidence, not assertion.

**Forward note:** `critic_right` adjudications are fed into `/cub-learn` to harden the reviewer against the class of errors the critic identified.

**INVARIANT:** Do not call `cub gold-add` from this step. Adjudication records the outcome of the cross-check disagreement; if the adjudication reveals a fundamental reviewer miscalibration, run `/cub-learn` with the finding as feedback_text.

### R3 — Eval: score the reviewer against the gold set

Optionally (if the human asks for a full eval or after grading new items):

```
cub gold-list --db <db>
```

For each gold item returned, dispatch the **cub-reviewer** subagent with:

- **DIFF**: `<gold_item.diff>`
- **GOAL**: `<gold_item.goal>`
- **ACCEPTANCE CRITERIA**: `<gold_item.acceptance_criteria>`
- **CHECK RESULT**: `<gold_item.check_result>`
- **PRINCIPLES**: the active principles list from `cub principles-list --db <db>`
- **CONSTRAINTS**: `[]`

Parse the returned JSON. Record the autograded verdict and confidence.

After processing all gold items, build a pairs list: for each gold item, pair its autograded verdict (from the cub-reviewer output just obtained) with its `human_verdict` field (from `cub gold-list`). Then call:

```
cub score-tally --pairs-json '<[[autograded_verdict, human_verdict], ...]>'
```

`cub score-tally` compares the autograded verdicts against the human verdicts already stored on each gold item; feed it the [autograded, human] pairs (human verdict from `cub gold-list`). It returns `{"overall": <fraction_matching>, "n": <count>}`. Report the score to the human.

**INVARIANT:** The eval dispatches cub-reviewer over gold items for scoring only. It does NOT call `cub gold-add` — gold items already exist. No synthetic output ever adds to the gold set.

### R4 — Audit dataset examples pending human review

The orchestrator flags a sampled fraction of real-run iterations as `pending_audit` (audit_status). These are NOT gold yet — they were accepted by the reviewer but have not been confirmed by a human. `self_accepted` examples (audit_status=self_accepted) must NOT appear in this queue; they are clean and need no action.

**H4 SINGLE ENTRY POINT:** `review-grade` is the ONLY CLI path that writes `--graded-by human` gold (`--held-out 1`, `--audit-status human_confirmed`). `label-add --graded-by human` is REJECTED by the CLI for gold writes. Use `review-grade` for ALL human grading (backed and abstain alike).

**Active sampling (A2):** BEFORE presenting examples for grading, call `cub audit-priority` to rank ungraded examples by information gain (uncertainty + reviewer⊥critic disagreement + est_marginal_gain). Present the TOP-ranked examples FIRST. The earned-ramp (`audit-decide`) controls HOW MANY examples to surface (volume); `audit-priority` controls WHICH ones are shown first (highest-information first = active sampling).

```
cub audit-priority --db <db> --limit <N>
```

Where `<N>` is the count returned by `cub audit-decide --db <db>` (or a reasonable default such as 5 if no limit applies). The returned list is already sorted by `info_gain` descending — use this order for presentation.

Then fetch the full pending queue (for metadata lookup):

```
cub dataset-list --db <db> --audit-status pending_audit
```

Present examples in the order returned by `audit-priority` (highest info-gain first). Examples surfaced via `audit-priority` are tagged `sampled_by=active`; any remaining examples surfaced through the standard ramp path (not via priority ranking) are tagged `sampled_by=ramp`.

For each returned example, present to the human:

- The task context (goal/description)
- The artifact (diff or worker output)
- The reviewer's state and confidence
- The reviewer's label (`human_label` field, which is the provisional reviewer verdict)

Ask the human: "Do you agree with this verdict? If yes, confirm it. If no, provide the correct verdict."

For each human response, **first ask for competence**: "How confident are you in this grade? (backed / unsure / abstain)"

- **backed** — human is sure of the verdict. Record as gold via `review-grade`. Tag `--sampled-by active` for examples surfaced by `audit-priority`, or `--sampled-by ramp` for examples surfaced by the standard ramp path:

```
cub review-grade --db <db> \
  --id <row_id> \
  --verdict <human_verdict> \
  --competence backed \
  --sampled-by <active|ramp>
```

`review-grade` writes the row with `--graded-by human` semantics: `graded_by=human`, `--human-competence backed`, `--audit-status human_confirmed`, `--held-out 1` (gold). The `--sampled-by` tag is metadata only — it does NOT affect gold eligibility or held_out status. The `<row_id>` is the id of the existing pending_audit row (from `audit-priority` or `dataset-list`).

- **unsure** or **abstain** — human is uncertain or cannot judge. Record as NOT gold. Tag `--sampled-by` the same way (active or ramp) so data-efficiency tracking remains accurate:

```
cub review-grade --db <db> \
  --id <row_id> \
  --verdict <verdict-or-abstain> \
  --competence unsure \
  --sampled-by <active|ramp>
```

`review-grade --competence unsure` (or `--competence abstain`) writes `--human-competence unsure` (or `--human-competence abstain`), `--audit-status abstained`, `--held-out 0` (NOT gold).

**NON-SHRINK RULE (strictly enforced):** An `abstain` or `unsure` audit does NOT count as a confirming audit and CANNOT shrink the audit rate. Because `held_out=0`, these items never enter the gold set (A2 integrity); because they are not gold, they never feed the agreement percentage stored by `cub set-agreement`; because `cub audit-decide` keys its sample-rate decision off that stored agreement (which only backed gold feeds), an "I can't tell" response can never lower oversight. Put plainly: abstaining is always safe — it raises no false confidence in the reviewer.

**Cross-check trigger:** Abstained/unsure items are candidates for `/cub-crosscheck` independent verification — they surface items that need a second perspective before they can become gold. Invoke `/cub-crosscheck` on these items to get an independent adversarial second opinion; if both cub-reviewer and cub-critic agree, the item becomes a candidate for a `backed` grade (still requires explicit human confirmation).

**INVARIANT:** Only examples with `graded_by=human` (written by `review-grade`), `human_competence=backed`, and `held_out=1` contribute to the held-out gold set. `self_accepted` examples (those the reviewer accepted without audit) are never surfaced here and never receive `--held-out 1` automatically — human confirmation via `review-grade` with `backed` competence is required. `sampled_by` is metadata only and does NOT affect held_out or gold eligibility.

### R4b — Fast batch loop (preferred default for /cub-review grading sessions)

**GUARDRAIL: Only human verdicts create gold.** A reviewer/self-grade row NEVER becomes gold unless `review-grade` is explicitly called on it by the human. This is enforced by the CLI — `review-grade` is the sole gold-promotion path.

The fast batch loop cuts grading friction to near-zero. When the human wants to burn through the pending queue quickly (target: 20 high-info-gain items in single-digit minutes), use this flow instead of the manual R4 `label-add` loop.

**Step 0 — Show coverage readout at start of session (G3):**

Before pulling cards, surface the verification coverage so the human knows how many items they can turn into gold:

```
cub review-status --db <review_db>
```

This returns `{"pending": N, "grade_human_axes": M, "your_correctness_call": K, "verify_first": J, "gold_produceable_now": M+K, "note": "..."}`.

Display the readout:

```
Queue: <N> pending — <M+K> ready to grade now (<M> machine-verified + <K> your-call); <J> need cub-verify-loop first.
```

**If J > 0:** Note to the human that verify-first items are best handled by running `cub-verify-loop` on those items rather than grading them blind. The human can still grade them (they will show `recommended_action: verify-first`), but abstaining is better than a blind grade on complex unverified artifacts.

**Step 1 — Pull top-N cards from the review db (ranked by info-gain, prefer-gradeable ON):**

```
cub review-next --limit <N> --prefer-gradeable --db <review_db>
```

Where `<N>` defaults to 10. `--prefer-gradeable` (the default) reorders the queue so `grade-human-axes` and `your-correctness-call` items appear before `verify-first`/`abstain-ok` items. Audit-priority/info-gain is the within-group tiebreak. No items are dropped — items are reordered only.

To get pure audit-priority order (backward-compat): `cub review-next --no-prefer-gradeable --limit <N> --db <review_db>`.

This returns `{"cards": [...], "progress": {...}}`.

Each card contains: `{id, task_context, artifact (capped ~1500 chars), reviewer_state, reviewer_confidence, est_marginal_gain, suggested_verdict, proposed_verdict, raw_confidence, calibrated_confidence, reasoning, verification, recommended_action}`. Cards are ranked: gradeable items first (grade-human-axes, then your-correctness-call), then verify-first; within each group, highest-info-gain first.

**Step 2 — Present each card as a CONFIRM (not derive) prompt:**

The framing is "confirm or override the machine," NOT "derive a verdict from scratch." The human cannot certify subtle correctness, but CAN confirm or override a machine call that already comes with evidence, calibration, and verification status.

**C1 — Per-axis pre-fill (machine proposals, if present):**

Each card may include an `axis_proposals` field — the machine's per-axis calls from the reviewer's `axis_verdicts` output. When `axis_proposals` is non-null, use it to PRE-FILL the per-axis grading prompt so the user CONFIRMS or overrides the machine's call rather than deriving each axis from scratch.

Render the per-axis proposals alongside the card:

```
Machine per-axis proposals:
  relevance:       PASS (0.90) — confirm? [y/n/override]
  addressed_ask:   PASS (0.85) — confirm? [y/n/override]
  obvious_errors:  PASS (0.90) — confirm? [y/n/override]
  style:           n/a (not applicable)
  completeness:    PASS (0.80) — confirm? [y/n/override]
  correctness:     PASS (0.85) — machine-assessed (choose disposition below)
```

**One-key confirm path (default fast path):** The user presses `Y` (or `Enter`) to CONFIRM ALL applicable machine per-axis proposals at once. This records all applicable `na=false` axes with `backed=true` using the machine's proposed verdict. The user explicitly chose to confirm — this IS genuine human judgment (the user reviewed and accepted). The machine proposals alone (without user confirmation) are NEVER gold.

**Override path:** The user can type `n` to override individual axes, entering their own verdict. Unset axes (marked `applicable=false`) are left out of `axis_grades`.

Correctness disposition is handled separately (see Step 3 below) — the `correctness` axis in `axis_proposals` is informational reference only; the human still must explicitly choose a correctness disposition.

When `axis_proposals` is null (old row or reviewer did not emit `axis_verdicts`), fall back to the manual per-axis grading prompt (ask each axis one at a time).

**INTEGRITY GUARDRAIL:** `axis_proposals` (machine per-axis calls stored in `axis_proposals` column) are NEVER gold on their own. They are pre-fill hints only. Only when the user confirms via `review-grade --axis-grades` does human backing (human-axis gold) get recorded. A user confirming the machine's call IS human judgment — the user chose to accept it after reviewing. But the machine call alone, without user action, has zero gold value.

For each card, render a compact confirm line followed by the one-key prompt:

```
[<id>] <PROPOSED_VERDICT>? machine says <proposed_verdict> · calibrated <calibrated_confidence> · <verification_status> · because: <reasoning_summary>
p=confirm-pass / f=fail / a=abstain / s=skip / y=confirm-all-axes
```

**Rendering rules:**
- `<PROPOSED_VERDICT>`: uppercase of `proposed_verdict` (e.g. `PASS`, `FAIL`, `DONE`)
- `<calibrated_confidence>`: from `calibrated_confidence` field (2 decimal places), e.g. `0.82`
- `<recommended_action>`: from `recommended_action` field — tells the user what to do:
  - `grade-human-axes`: correctness machine-verified; judge relevance/addressed-ask/obvious-errors/style. Use `machine-verified` correctness disposition.
  - `your-correctness-call`: no machine verification; you make the call (short or evidence-backed item).
  - `verify-first`: complex, unverified artifact — best handled by running `cub-verify-loop` first; abstaining is better than a blind grade.
  - `abstain-ok`: similar to verify-first; abstaining is safe and does not shrink the audit rate.
- `<verification_status>`:
  - If `verification.correctness_machine_verified` is `true`: `verified by <independent_n> independent method(s)` — correctness is machine-verified so the user need not re-check the math; but they MUST still judge the human-judgeable axes: did it address the ask? is it relevant and complete? any obvious errors? right style/voice? Confirm only if those hold.
  - Otherwise: `not independently verified` (or `unverified`)
- `<reasoning_summary>`: if `reasoning` has non-null `reviewer_state`, use it; if `reasoning._gap` is set, note "reasoning not stored on row"
- Show task_context and artifact (truncated) above the confirm line for context
- If `axis_proposals` is present, show the per-axis pre-fill block above the confirm line

**Example confirm line (with axis_proposals pre-fill):**
```
Machine per-axis: relevance=PASS(0.9) addressed_ask=PASS(0.85) obvious_errors=PASS(0.9) style=n/a completeness=PASS(0.8) correctness=PASS(0.85)
[abc123] PASS? machine says pass · calibrated 0.82 · verified by 2 independent methods · ACTION: grade-human-axes · because: state=done, conf=0.9
y=confirm-all-axes / p=confirm-pass / f=fail / a=abstain / s=skip
```

When `recommended_action` is `grade-human-axes` (correctness_machine_verified true), explicitly inform the user: "Correctness is machine-verified (<k> methods) — you don't need to re-check the math; but you DO still judge: did it address the ask? is it relevant + complete? any obvious errors? right style/voice? Confirm only if those hold."

When `recommended_action` is `verify-first`, inform the user: "This item has complex, unverified correctness. Abstaining is better than a blind grade. Run cub-verify-loop on this item first, then come back to grade it."

Collect a single-keystroke verdict per item:
- `y` = confirm-all-axes (confirm machine's per-axis proposals; backed=true for all applicable axes — FASTEST path when axis_proposals present)
- `p` = confirm-pass (confirm the machine's PASS call, or pass regardless; axis grades from axis_proposals if present)
- `f` = fail (override — record fail)
- `a` = abstain
- `s` = skip (defer; no grade recorded)

**Step 3 — Batch-call `review-grade` for each non-skipped item:**

The grade is now decomposed into two independent judgments:

**A. Human-judgeable axes** (relevance, addressed_ask, obvious_errors, style, completeness):
The human CAN certify these. Backing them creates a NEW human-axis gold slice (informational — does NOT feed the correctness finetune gate).

**B. Correctness disposition** (one of: `backed-pass`, `backed-fail`, `machine-verified`, `unsure`, `abstain`):
- `backed-pass` / `backed-fail` → **correctness gold** (held_out=1, provenance=graded). Human certified.
- `machine-verified` → **NOT correctness gold** (held_out=0, provenance=corroborated). The human is relying on the machine's verification — they are NOT certifying correctness themselves. This NEVER becomes correctness gold. The human-axis backing still counts.
- `unsure` / `abstain` → NOT gold (today's behavior preserved).

**SACRED INTEGRITY MODEL:** machine-verified correctness is NEVER correctness gold, even when all human axes are backed. The human explicitly choosing `machine-verified` means "I am NOT certifying correctness myself." Only `backed-pass` / `backed-fail` (human certified) or adjudicated rows create correctness gold.

```
cub review-grade --id <id> --verdict <pass|fail|abstain> \
  [--correctness-disposition backed-pass|backed-fail|machine-verified|unsure|abstain] \
  [--axis-grades '{"relevance":{"verdict":"pass","backed":true},"addressed_ask":{"verdict":"pass","backed":true},...}'] \
  [--competence backed|unsure] --db <review_db>
```

**Correctness dispositions:**
- `backed-pass` → correctness gold (held_out=1, provenance=graded)
- `backed-fail` → correctness gold (held_out=1, provenance=graded)
- `machine-verified` → NOT correctness gold (held_out=0, provenance=corroborated); human-axis backing records separately
- `unsure` → NOT gold (held_out=0)
- `abstain` → NOT gold (held_out=0)

**Backward-compat:** Omit `--correctness-disposition` to use the legacy verdict+competence rule (pass/fail+backed → gold, abstain/unsure → not gold). This is unchanged from today.

**Rendering rules for the decomposed grade prompt:**

When `correctness_machine_verified` is true (from the card's `verification` block):
1. Offer `machine-verified` as the default correctness disposition.
2. Present the human-judgeable axes one at a time (or as a quick combined confirm):
   - "Do you back this? (y/n) — relevance: does it address the right problem?"
   - "addressed_ask: did it complete what was asked?"
   - "obvious_errors: any clear mistakes visible without deep verification?"
   - "style: appropriate tone, format, voice?"
   - "completeness: covers the necessary scope?"
3. Ask: "Correctness disposition: [m=machine-verified (not certifying)] / [p=backed-pass] / [f=backed-fail] / [u=unsure] / [a=abstain]"
4. Make CLEAR: "Choosing machine-verified means you are NOT certifying correctness yourself — the machine verification stands, but this does NOT create correctness gold."

When `correctness_machine_verified` is false:
- No machine-verified option offered. The human must choose backed-pass/backed-fail, unsure, or abstain.

Each `review-grade` response includes a `progress` block and `human_axes_backed` (bool).

**INTEGRITY INVARIANT:** The card's `correctness_machine_verified` status is informational only. It NEVER causes an auto-grade. The human still presses the key — `review-grade` is the only path to gold. Calibrated confidence is display only; verification status is display only. Choosing `machine-verified` for correctness means the human DID NOT certify correctness — that disposition is NEVER correctness gold. This invariant is the same as the broader "only human verdicts create gold" guardrail.

**Step 4 — Show running progress after the batch:**

After each batch, display the progress from the last `review-grade` response:

```
gold <gold_n>/<reward_threshold> — <N> to the reward model; calibrator <ACTIVE|pending>
```

Example: `gold 7/20 — 13 to the reward model; calibrator ACTIVE`

Where "calibrator ACTIVE" means `calibrator_ready=true` (gold_n >= 10) and "calibrator pending" means gold_n < 10.

**Guardrail reminder (display once at start of each session):**

> Only YOUR verdicts (via `review-grade`) create gold. Reviewer self-grades are NEVER gold until you confirm them here.

---

---

## /cub-practice-batch

Invoke when the human gives feedback on a *style* of task (e.g., "the reviewer is too harsh on incremental refactors") and you want to see how the lesson generalizes before committing it to the principle list. Generates a synthetic batch of similar tasks, autogrades each on the `state` axis (`done` / `improving` / `stuck`), surfaces contested ones for human review, and records every result as a dataset example via `cub label-add --source practice_batch`.

**INVARIANT:** Synthetic data is never gold. `cub label-add` with `--source practice_batch` forces `held_out=0` by CLI integrity — these examples train or calibrate, but never count as held-out evaluation data. Do not pass `--held-out 1` here.

### Required inputs

- `db` — path to the CUB database
- `feedback_text` — the style of task the human described (e.g., "small cleanup refactors", "one-line fix iterations")
- `n_synthetic` — how many synthetic task instances to generate (default: 5)

### PB1 — Generate a synthetic batch (session reasoning)

Using session reasoning, generate `n_synthetic` task instances that exemplify the style described in `feedback_text`. Each instance has:
- `task_id`: e.g. `pb-<timestamp>-<index>`
- `task_context`: a plausible goal/description for the task
- `artifact`: a plausible diff or answer the worker produced

### PB2 — Autograde each instance by dispatching cub-reviewer

For each instance, dispatch the **cub-reviewer** subagent on the `state` axis. Provide:

- **DIFF**: `<instance.artifact>`
- **GOAL**: `<instance.task_context>`
- **AXIS**: `state` (values: `done`, `improving`, `stuck`)
- **PRINCIPLES**: the active principles list from `cub principles-list --db <db>`
- **CONSTRAINTS**: `[]`

Parse the subagent's JSON output. Capture `reviewer_state` (one of `done`, `improving`, `stuck`), `reviewer_confidence` (float 0–1), and `est_marginal_gain` (float 0..1 or null).

### PB3 — Record each instance as a dataset example

For each instance (regardless of confidence):

```
cub label-add --db <db> \
  --id <task_id> \
  --task-context "<instance.task_context>" \
  --artifact "<instance.artifact>" \
  --reviewer-state <reviewer_state> \
  --reviewer-confidence <reviewer_confidence> \
  --human-label <reviewer_state> \
  --source practice_batch \
  --est-marginal-gain <est_marginal_gain>
```

Note: `--human-label` is set to the autograded `reviewer_state` because no human judgment has been collected yet. The CLI enforces `held_out=0` for `practice_batch` source — do not override this.

### PB4 — Surface contested instances

An instance is **contested** if `reviewer_confidence < 0.7` (the reviewer was uncertain about its `state` classification). After recording all instances:

1. Collect contested instances.
2. Present each to the human:
   - Task context and artifact (truncated if long)
   - Autograded `reviewer_state` and `reviewer_confidence`
3. Ask: "Does this state classification look right? (yes / no, and what should it be?)"

For each human correction, the `--human-label` on the already-recorded example can be updated via `cub label-add` with the corrected value (re-issue the same command with the corrected `--human-label`).

### PB5 — Report

After processing all instances, report:
- Total instances generated and recorded
- Contested instances (those with confidence < 0.7)
- Any corrections the human provided

---

## /cub-convergence-eval

Invoke when the human asks "is the reviewer trustworthy yet?" or "should we fine-tune?". Dispatches `cub-reviewer` over the held-out gold examples (examples labeled by a human from real runs), collects `[reviewer_state, human_label]` pairs, and computes agreement percentage via `cub score-tally --pairs-json`. This is the gate metric for convergence.

**INVARIANT:** This procedure is read-only on the dataset — it dispatches the reviewer for scoring only. It does not call `cub label-add` or `cub gold-add`. No synthetic output modifies the gold set.

### Required inputs

- `db` — path to the CUB database

### CE1 — Fetch held-out gold examples

```
cub dataset-list --db <db> --source real_run --held-out 1
```

This returns examples that were (a) sourced from real runs and (b) human-labeled and set aside as held-out evaluation data. If the list is empty, report "No held-out gold available yet — collect more human labels with `cub label-add --source real_run --held-out 1`" and stop.

> **NOTE:** `held_out=1` already excludes self-grades (`graded_by=reviewer`) by the integrity rule — only examples with `graded_by=human` and `human_competence=backed` can ever be marked held-out (the store enforces this on write). So the gold set returned here is **backed-only by construction** (abstain/unsure can't be held_out=1); no further filter is needed.

### CE2 — Autograde each held-out example by dispatching cub-reviewer

For each returned example, dispatch the **cub-reviewer** subagent on the `state` axis:

- **DIFF**: `<example.artifact>`
- **GOAL**: `<example.task_context>`
- **AXIS**: `state` (values: `done`, `improving`, `stuck`)
- **PRINCIPLES**: the active principles list from `cub principles-list --db <db>`
- **CONSTRAINTS**: `[]`

Parse the subagent's JSON output. Capture `reviewer_state`.

### CE3 — Compute agreement

Build a pairs list: for each example, pair `[reviewer_state, example.human_label]` (autograded first, human second). Then call:

```
cub score-tally --pairs-json '<[[reviewer_state, human_label], ...]>'
```

`cub score-tally` returns `{"overall": <fraction_matching>, "n": <count>}`.

### CE4 — Persist agreement, check for drift, report and gate decision

**4a — Persist the new agreement score:**

```
cub set-agreement --db <db> --value <overall> --n <n>
```

where `<overall>` and `<n>` come from the `score-tally` result in CE3.

**4b — Read back and check for drift:**

```
cub get-agreement --db <db>
```

This returns `{"agreement": <current>, "n_gold": <n>, "prev_agreement": <prev_or_null>, "updated_at": <ts>}`.

If `prev_agreement` is present (not null) AND `agreement` has dropped by **≥ 0.1** versus `prev_agreement`, print the following DRIFT ALERT to the human:

> ⚠️ Reviewer drift detected (agreement `<prev_agreement>` → `<agreement>`): the reviewer may be miscalibrated. The audit sample rate has automatically risen; review recent accepts and re-grade.

Explain that the audit rate auto-rises because `cub audit-decide` keys off the lower agreement value now stored in the database.

**4c — Report and gate decision:**

Report the score to the human:
- Agreement percentage and n
- Which examples the reviewer got wrong (if any): show `task_context`, autograded `reviewer_state`, and `human_label`

Gate guidance:
- **< 70% agreement**: Reviewer not yet trustworthy. Run `/cub-learn` with more feedback; generate additional probes.
- **70–85% agreement**: Borderline. Fine-tuning *may* help; prioritize fixing the disagreement cases first.
- **≥ 85% agreement**: Reviewer is calibrated well enough to trust as a stop-gate; fine-tuning is likely worth it.

**After updating the gold set or agreement score**, also run `cub calibrate-confidence --db <db>` to refit the confidence calibrator so the autonomy gates (verify-trigger) stay calibrated as data grows.

**Refit the bandit policy:** Also run `cub policy-update` so the learned routing and check-pattern policies reflect the recent outcomes accumulated since the last convergence-eval run:

```
cub policy-update --db <db>
```

This refits the bandit policy's mean-reward estimates for all decision points (route, check_pattern, high_stakes) based on all backfilled `decision-outcome` records. Running it here (alongside `calibrate-confidence`) ensures the policy stays current as the job corpus grows.

---

## Summary of CLI calls by command

| Step | CLI call |
|------|----------|
| L0 | `cub crosscheck-list --outcome critic_right --not-distilled` (no --db — routes to review db), then per-row: `cub feedback-add --db <db> --id cc-<row.id> --job-id crosscheck-<row.id> --n 0 --human-verdict fail --note "<lesson or divergence_note>"`, then: `cub crosscheck-mark-distilled --id <row.id>` (no --db — routes to review db), then: `cub memory-add --db <db> --project <project> --kind correction --title "<short lesson>" --content "<lesson>" --source cc-<row.id>` |
| L1 | `cub feedback-add --id <id> --job-id <jid> --n <n> --human-verdict <v> --note <text>` |
| L2 | `cub feedback-list --undistilled`, `cub principles-list`, `cub principle-add --id --text --domain --source-feedback-id`, `cub memory-add --db <db> --project <project> --kind correction --title "<summary>" --content "<principle_text>" --source <feedback_id>`, `cub feedback-mark-distilled --id` |
| L3a | (session reasoning — no CLI) |
| L3b | dispatch **cub-reviewer** subagent |
| L3c | `cub probe-add --id --principle-id --scenario --candidate-answer --intended-verdict --is-contrast --reviewer-verdict --reviewer-confidence --status` |
| L3d | `cub clean-streak-bump`, `cub clean-streak-reset`, `cub set-calibrated` |
| R1 | `cub reviewable --db <db>`, `cub job-list --db <db> --status escalated` |
| R2 | `cub probe-list --db <db> --status surfaced`, `cub probe-grade --db <db> --probe-id <id> --verdict <v>` |
| R2b | `cub crosscheck-list --disagreements --unadjudicated` (no --db — routes to review db), then per-row: `cub crosscheck-adjudicate --id <id> --outcome <critic_right\|original_right\|productive> [--lesson "<takeaway>"]` (no --db — routes to review db) |
| R3 | `cub gold-list`, dispatch **cub-reviewer**, `cub score-tally --pairs-json` |
| R4 | `cub audit-priority --db <db> --limit <N>` (rank by info-gain first), `cub dataset-list --db <db> --audit-status pending_audit`, then per-item: backed → `cub review-grade --db <db> --id <row_id> --verdict <verdict> --competence backed --sampled-by <active\|ramp>` (writes `--graded-by human --audit-status human_confirmed --held-out 1`); unsure/abstain → `cub review-grade --db <db> --id <row_id> --verdict <verdict> --competence unsure --sampled-by <active\|ramp>` (held_out=0, NOT gold) |
| R4b | `cub review-status --db <review_db>` (coverage readout: M machine-verified + K your-call + J verify-first); then `cub review-next --limit <N> --prefer-gradeable --db <review_db>` (pull ranked cards — gradeable items first, info-gain tiebreak); each card may include `axis_proposals` (machine per-axis pre-fill from C1); render confirm line + per-axis pre-fill (if axis_proposals present); then per non-skipped item: `cub review-grade --id <id> --verdict <pass\|fail\|abstain> [--correctness-disposition backed-pass\|backed-fail\|machine-verified\|unsure\|abstain] [--axis-grades '{"relevance":{"verdict":"pass","backed":true},...}'] [--competence backed\|unsure] --db <review_db>` — `y`=confirm-all-axes (confirm machine per-axis proposals, backed=true for applicable axes); `backed-pass`/`backed-fail` → correctness gold (held_out=1); `machine-verified` → NOT correctness gold (human is NOT certifying correctness), human-axis backing records separately; `unsure`/`abstain` → not gold |
| PB1 | (session reasoning — no CLI) |
| PB2 | dispatch **cub-reviewer** subagent (state axis) |
| PB3 | `cub label-add --db --id --task-context --artifact --reviewer-state --reviewer-confidence --human-label --source practice_batch --est-marginal-gain <est_marginal_gain>` |
| PB4 | (human interaction — no CLI) |
| CE1 | `cub dataset-list --db --source real_run --held-out 1` |
| CE2 | dispatch **cub-reviewer** subagent (state axis) |
| CE3 | `cub score-tally --pairs-json '<[[reviewer_state, human_label], ...]>'` |
| CE4 | `cub set-agreement --db <db> --value <overall> --n <n>`, then `cub get-agreement --db <db>` (drift check) |

## Calls that are HUMAN-ONLY (never synthetic)

- `cub gold-add` — only from explicit human instruction
- `cub probe-grade` — only with a verdict the human just stated
- `cub feedback-add` — only with feedback the human just provided. **Exception that is NOT an exception:** L0 calls `cub feedback-add` for `critic_right` cross-check rows. This is legitimate — the adjudication was a human judgment (the human investigated with evidence before calling `cub crosscheck-adjudicate --outcome critic_right`). The human's decision IS the feedback; L0 merely routes it into the existing distillation pipeline.
