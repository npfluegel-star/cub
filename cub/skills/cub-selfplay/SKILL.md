---
name: cub-selfplay
description: "Adversarial self-play loop: cub-critic generates hard cases designed to fool the reviewer; cases where the reviewer is fooled become surfaced probes + feedback for the learn loop. Completes the ML flywheel (generator↔discriminator)."
---

# CUB Self-play

Runs one adversarial self-play cycle:

1. **Generate** — dispatch cub-critic in GENERATE mode to produce N hard near-miss cases targeting active principles.
2. **Grade** — for each case, dispatch cub-reviewer independently (fresh context, current principles) to produce a verdict.
3. **Record blind spots** — cases where `reviewer_verdict != intended_verdict` are **fooled cases** (blind spots). Record each as a probe (`cub probe-add --status surfaced`) and feed the lesson into the learn loop (`cub feedback-add`).
4. **Report** — cases generated, fooled count (blind spots), probes recorded.

**Bounded**: N is capped (default 5, never more than the `--n` argument, which must be ≤ 20).
**Read-only on connectors**: this skill never writes to any external connector.

---

## Required inputs

- `db` — path to the CUB database
- `n` — number of hard cases to generate (default 5, max 20)
- `principle_id` (optional) — if provided, target only this principle in generate mode

---

## Step 1 — Load active principles

```
cub principles-list --db <db>
```

Capture the list of active principles. These are passed to cub-critic in generate mode.

If `--principle <id>` was given, filter to just that principle (or pass it as the target).

---

## Step 2 — Dispatch cub-critic in GENERATE mode

Dispatch the **cub-critic** subagent with the following message:

```
MODE: generate

PRINCIPLES:
<list of active principles — id + text>

RECENT PASSING EXAMPLES (optional):
<up to 3 recent passing examples from cub dataset-list --db <db> --limit 3>

N: <n>

TARGET PRINCIPLE (if --principle was given): <principle_id>

Generate <n> hard near-miss cases as a JSON array. Each element must have:
  scenario, candidate_answer, intended_verdict, target_principle, why_hard
```

Capture the JSON array response. This is **read-only** — cub-critic in generate mode proposes cases but does not write anything.

**N is bounded**: if the critic returns more than `<n>` cases, take only the first `<n>`.

---

## Step 3 — Grade each case with cub-reviewer

For each generated case, dispatch **cub-reviewer** independently (fresh context — do NOT show it the critic's intended_verdict or why_hard). Pass:

```
DIFF: <candidate_answer from the generated case>
GOAL: <scenario from the generated case>
ACCEPTANCE CRITERIA: satisfy the target principle
CHECK RESULT: (no external check — reviewer-only path; treat as stdout: "", exit code: 0)
PRINCIPLES: <full active principles list>
CONSTRAINTS: judge the artifact on its own merits
```

Capture `{verdict, confidence}` from the reviewer's JSON output. This is the `reviewer_verdict` and `reviewer_confidence`.

---

## Step 4 — Identify fooled cases (blind spots)

A **fooled case** is one where `reviewer_verdict != intended_verdict`:
- Critic generated a `"fail"` case but reviewer returned `"pass"` → reviewer missed a real violation (blind spot).
- Critic generated a `"pass"` case but reviewer returned `"fail"` → reviewer over-rejected a valid artifact (over-strictness).

Both are blind spots — mismatches between the intended verdict and the reviewer's actual verdict.

---

## Step 5 — Record each fooled case as a surfaced probe

For each fooled case, generate a unique probe id (e.g. `sp-<timestamp>-<index>`). Then:

```
cub probe-add --db <db> \
  --id <probe_id> \
  --principle-id <target_principle> \
  --scenario "<scenario>" \
  --candidate-answer "<candidate_answer>" \
  --intended-verdict <intended_verdict> \
  --is-contrast 0 \
  --reviewer-verdict <reviewer_verdict> \
  --reviewer-confidence <reviewer_confidence> \
  --status surfaced \
  --source selfplay
```

The `--status surfaced` marks it as a blind spot found by self-play, ready for human grading via `/cub-review`.
The `--source selfplay` tags it as a self-play probe so `selfplay_blindspots` in metrics counts only these (not learn-loop contrast probes).

---

## Step 6 — Feed clear blind spots into the learn loop

For each fooled case where the reviewer returned `"pass"` but intended_verdict was `"fail"` (the reviewer missed a real violation — the most actionable blind spot), generate a feedback id (e.g. `sp-fb-<timestamp>-<index>`) and record:

```
cub feedback-add --db <db> \
  --id <feedback_id> \
  --job-id selfplay-<probe_id> \
  --n 0 \
  --human-verdict fail \
  --note "Self-play blind spot: reviewer passed a case that violates <target_principle>. Case: <scenario>. Why hard: <why_hard>"
```

This queues the lesson for the next `/cub-learn` run, which will distill it into a principle update.

**Note**: `feedback-add` here records a self-play observation. The human-judgment INVARIANT still applies: these entries are labelled as self-play observations and flow through the distil path, but `/cub-learn` should note their self-play origin. A human may review the surfaced probes via `/cub-review` to confirm or reject.

---

## Step 7 — Report

Print a summary:

```
Self-play complete.
  Cases generated:    <n>
  Fooled (blind spots): <fooled_count>
  Probes recorded:    <probes_recorded>
  Feedback queued:    <feedback_queued>

Fooled cases:
  [<probe_id>] <scenario> — intended=<intended_verdict>, got=<reviewer_verdict> (conf=<reviewer_confidence>)
  ...

Next step: run /cub-learn to distill blind-spot lessons into principle updates.
           Run /cub-review to let a human grade the surfaced probes.
```

If `fooled_count == 0`: "No blind spots found in this pass. The reviewer appears calibrated for the tested principles."

---

## Invariants

- **Bounded**: N ≤ 20; cap silently if critic returns more.
- **Read-only on connectors**: no writes to any external connector.
- **Independent grading**: cub-reviewer is dispatched with fresh context for each case — do NOT show it the intended_verdict or why_hard before it grades.
- **Probe source**: surfaced probes from self-play have `status=surfaced` AND `source=selfplay`; they enter the standard `/cub-review` queue for human confirmation. The `source` tag distinguishes them from learn-loop contrast probes so `selfplay_blindspots` in metrics is not conflated.
- **Feedback origin**: self-play feedback notes its origin in the `--note` text so `/cub-learn` and humans can distinguish self-play observations from human feedback.
- **Real flags only**: probe-add flags: `--db --id --principle-id --scenario --candidate-answer --intended-verdict --is-contrast --reviewer-verdict --reviewer-confidence --status --source`. Feedback-add flags: `--db --id --job-id --n --human-verdict --note`. principles-list flag: `--db`. No phantom flags.
