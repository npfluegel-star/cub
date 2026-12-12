---
description: Surface pending review items for human grading (cub-reviewer-intelligence /cub-review procedure)
argument-hint: [review_db_path]
allowed-tools: Bash
---

# CUB Review

Run the **`/cub-review`** procedure from the **cub-reviewer-intelligence** skill (see
`cub/skills/cub-reviewer-intelligence/SKILL.md`, section R4b — the fast batch loop).

## Which database

**The grading queue lives in the REVIEW db — `~/.cub/review.db` — NOT the per-project `cub.db`.**

This matters, and it used to be wrong here. The `verify-nudge.sh` hook counts `pending_audit` rows in the
review db (currently reporting 94), while this command used to send you to `cub reviewable --db cub.db` —
the per-project db, which has 0 jobs and 0 iterations. So the nag said 94 and the queue looked empty.
Nothing was being ignored; the command was opening the wrong database.

`review-status`, `review-next` and `review-grade` all default to `$CUB_REVIEW_DB` → `~/.cub/review.db`,
so **omit `--db` unless the human passed one.**

## Inputs

Parse `$ARGUMENTS` as an optional single value: an explicit review-db path.

- If provided: pass it as `--db <path>` on every review command below.
- If empty: **omit `--db`** and let the CLI resolve `$CUB_REVIEW_DB` → `~/.cub/review.db`.

## Procedure

**R1 — Show the coverage readout first**

```
!cub review-status
```

Returns `{"pending": N, "grade_human_axes": M, "your_correctness_call": K, "verify_first": J,
"gold_produceable_now": M+K}`. Display it:

```
Queue: <N> pending — <M+K> ready to grade now (<M> machine-verified + <K> your-call); <J> need cub-verify-loop first.
```

If `J > 0`, tell the human those items are best handled by running `/cub-verify-loop` on them first —
abstaining beats a blind grade on a complex unverified artifact.

**R2 — Pull the top-N cards, gradeable first**

```
!cub review-next --limit 10 --prefer-gradeable
```

`--prefer-gradeable` (the default) reorders so `grade-human-axes` and `your-correctness-call` items come
before `verify-first`/`abstain-ok`. Nothing is dropped, only reordered; info-gain is the within-group
tiebreak. For pure audit-priority order, use `--no-prefer-gradeable`.

Returns `{"cards": [...], "progress": {...}}`. Each card carries `{id, task_context, artifact,
proposed_verdict, calibrated_confidence, reasoning, verification, recommended_action, axis_proposals}`.

**R3 — Present each card as a CONFIRM, not a derive**

The framing is "confirm or override the machine," never "derive a verdict from scratch." Show
`task_context` and the (truncated) `artifact`, then the confirm line:

```
[<id>] <PROPOSED_VERDICT>? machine says <proposed_verdict> · calibrated <calibrated_confidence> · <verification_status> · ACTION: <recommended_action> · because: <reasoning_summary>
y=confirm-all-axes / p=confirm-pass / f=fail / a=abstain / s=skip
```

`<recommended_action>` tells the human what is actually being asked of them:
- `grade-human-axes` — correctness is machine-verified; judge relevance / addressed-ask / obvious-errors /
  style / completeness. Say explicitly: "you don't need to re-check the math, but you DO still judge
  whether it addressed the ask."
- `your-correctness-call` — no machine verification; the human makes the correctness call.
- `verify-first` / `abstain-ok` — complex and unverified; recommend `/cub-verify-loop` first, and note
  that abstaining is safe.

If `axis_proposals` is non-null, render the per-axis pre-fill block above the confirm line so the human
confirms rather than derives. If it is null, fall back to asking each axis one at a time.

**R4 — Record each non-skipped verdict**

```
!cub review-grade --id <id> --verdict <pass|fail|abstain> --competence backed
```

Optional flags for the decomposed grade:

```
!cub review-grade --id <id> --verdict <pass|fail|abstain> \
  --correctness-disposition <backed-pass|backed-fail|machine-verified|unsure|abstain> \
  --axis-grades '{"relevance":{"verdict":"pass","backed":true}, ...}' \
  --competence <backed|unsure>
```

Correctness dispositions:
- `backed-pass` / `backed-fail` → correctness gold (`held_out=1`, provenance `graded`). Human certified.
- `machine-verified` → **NOT** correctness gold (`held_out=0`, provenance `corroborated`). The human is
  relying on the machine's verification, not certifying it themselves.
- `unsure` / `abstain` → not gold. Abstaining can never shrink the audit rate — it is always safe.

Use `--competence unsure` when the human is uncertain. Omit `--correctness-disposition` to fall back to
the legacy verdict+competence rule.

**R5 — Show running progress after each batch**

Each `review-grade` response includes a `progress` block:

```
gold <gold_n>/<reward_threshold> — <N> to the reward model; calibrator <ACTIVE|pending>
```

`calibrator ACTIVE` means `calibrator_ready=true` (gold_n >= 10).

**R6 — Contested probes (optional)**

Probes live in the **per-project** db, so pass it explicitly here:

```
!cub probe-list --db <project_db> --status surfaced
!cub probe-grade --db <project_db> --probe-id <probe_id> --verdict <human_verdict>
```

Present each surfaced probe (scenario, candidate-answer, principle text, intended verdict, reviewer
verdict) and ask the human for the correct verdict. For each disagreement, run the cub-learn procedure
with the human's notes as `feedback_text`.

**R7 — Eval (optional)**

If the human asks for a full eval, or after grading new items: fetch gold with `cub gold-list`, dispatch
cub-reviewer over each, and report the calibration score via `cub score-tally`.

## Invariants

- **Only human verdicts create gold.** `review-grade` is the sole gold-promotion path. Reviewer
  self-grades and `axis_proposals` are NEVER gold until the human confirms them here.
- **Never call `cub gold-add` from this command.** Human disagreement triggers the cub-learn procedure,
  not direct gold creation.
- `machine-verified` correctness is never correctness gold, even when every human axis is backed.
- Display once per session: *"Only YOUR verdicts (via `review-grade`) create gold."*

## Note on `cub reviewable`

`cub reviewable --db <db>` still exists, but it reads the **per-project** state db for low-confidence job
iterations — a different, currently-empty surface. It is not the grading queue and is not part of this
procedure.
