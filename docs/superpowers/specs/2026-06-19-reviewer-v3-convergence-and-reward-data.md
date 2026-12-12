# Reviewer v3 — Convergence Reviewer + Reward-Model Data Program (Design)

## Context
The goal: a reviewer that **really knows when a run is done** — keeps Claude going while it's still meaningfully
improving, stops precisely when more iteration won't pay, optimized for tokens/time — and that **gets better
over time** from the user's feedback, accumulating a dataset aimed at an eventual **fine-tuned reward model**.
This extends the Reviewer Intelligence already built (v1 calibration + v2 practice-problem probes), now living
in the `cub` Claude Code plugin (the `cub-reviewer` subagent + `cub-reviewer-intelligence` skill + the RI
`cub` CLI: feedback/principle/probe/gold/score-tally/clean-streak/calibrated). Part of CUB's refocus on the
**working stability + autonomous completion of long Claude Code / Cowork runs** (ops/connector work is out).

**Honest constraint on the fine-tune endgame (decided with the user):** you cannot fine-tune Claude, and
there is no dataset yet. A fine-tuned reward model is therefore necessarily a **separate, non-Claude model on
its own infra/cost**, gated on (a) a large enough labeled dataset and (b) accepting a non-Claude reviewer.
The only path there runs **through the data** — so this program builds the convergence reviewer + the
dataset/amplification/eval engine now (which improves the reviewer immediately via calibration AND produces
the fine-tune-ready dataset), and treats the actual fine-tune as a **gated later milestone**, not MVP.

## Components

### 1. Convergence reviewer (the `stop-gate` judgment)
Today `cub-reviewer` emits pass/fail + confidence + applied_principles. Extend its **stop-gate** output to a
convergence call: `{state: "done" | "improving" | "stuck", confidence, applied_principles, est_marginal_gain,
rationale}`. The orchestrator loop uses it: `done`→stop, `improving`→iterate, `stuck`→escalate. "Done" is
judged against the declared bar + the calibrated stop-gate principles (the user's learned standard), weighing
*marginal improvement*, not just bar-met — so it neither gilds nor quits early. Token/time-optimality is
emergent from a well-calibrated stop-gate.

### 2. Dataset engine (fine-tune-ready label capture)
Every convergence judgment + the human's label is logged as a training example:
`{id, task_context, artifact_or_diff, reviewer_judgment(state+conf), human_label(state/quality), source, held_out}`.
- **Sources** (user-chosen): `real_run` (your grades when CUB stops/you stop it — the gold standard);
  `replay` (re-labeled completed runs, to bootstrap off zero); `contrast_probe` (graded RI v2 contrast pairs);
  `practice_batch` (RI v2 practice-problem synthetic tasks).
- **Integrity invariant (carried from RI):** only **human** labels on **real_run**/**replay** items are
  eligible for the **held-out gold/eval set**; all synthetic (`contrast_probe`, `practice_batch`) data is
  `held_out=false` → calibration/training only, never measurement.
- New deterministic `cub` CLI: `label-add`, `dataset-list`, `dataset-export` (JSONL in a fine-tune-ready
  shape; respects the held-out split), `replay-label` (backfill a finished job). All pure-local, no Claude.

### 3. Practice-problem amplification → pointed at stop-gate (RI v2, reused/generalized)
When the user gives feedback on a *style* of task, generate a **synthetic batch of similar tasks**, have
`cub-reviewer` autograde each on the done/improving/stuck axis, surface the **contested** ones to regrade, and
record the results as `practice_batch` calibration labels. Watches how a lesson **generalizes** (the user's
ask). Reuses the existing probe cycle + governors (bounded fan-out, active surfacing, self-limiting per
principle, daily budget); the convergence axis is the new target.

### 4. Convergence eval / metric
`cub convergence-eval`: have `cub-reviewer` make the done/improving/stuck call on each **held-out human-gold**
item, compare to the human label via `cub score-tally`, report agreement % (overall + per stop-gate
principle). This is the signal for "is the reviewer trustworthy enough to run unattended?" AND "is the dataset
good/big enough that a fine-tune would beat the calibrated-Claude reviewer?" — the gate for milestone #6.

### 5. Wire into the orchestrator loop
`cub-orchestrator` consumes the convergence state for continue/stop/escalate; when it stops, it prompts the
human (or, in autonomous mode, records its own decision) to produce a `real_run` label → closing the data loop.

### 6. Fine-tune milestone (GATED, NOT MVP)
When `dataset-export` has enough held-out + training examples AND convergence-eval shows the prompted reviewer
has plateaued, fine-tune a **non-Claude** reward model on the exported dataset, serve it as an *alternative*
reviewer, and **A/B it against the calibrated-Claude reviewer on the held-out gold** — adopt only if it wins.
Base-model/infra/cost decision happens at this milestone. Explicitly deferred.

## What's reused vs new
- **Reused:** `cub-reviewer` subagent, the RI `cub` CLI (feedback/principle/probe/gold/score-tally/clean-
  streak/calibrated), `cub-reviewer-intelligence` skill, the orchestrator loop, the gold/probe integrity model.
- **New:** the convergence (`state`) output on the reviewer + its loop wiring; the dataset engine (`label-add`,
  `dataset-list`, `dataset-export`, `replay-label`); the convergence-eval; the practice-batch convergence axis.
- **Deferred:** the actual non-Claude reward-model fine-tune (milestone #6).

## Error handling & integrity
- Synthetic data can never enter the held-out gold/eval set (enforced in the `cub` label layer).
- `dataset-export` is deterministic + offline (no Claude); the reviewer judgments come from the `cub-reviewer`
  subagent (Claude Code plan usage).
- Convergence loop bounded by the existing ceilings (max_iterations/wall-clock) so a mis-calibrated
  "improving" can't loop forever.

## MVP scope
Components 1–5 (convergence reviewer + dataset engine + amplification-on-stop-gate + convergence-eval + loop
wiring). The reviewer improves immediately via calibration; the dataset accrues fine-tune-ready. **Milestone
#6 (the fine-tune itself) is out of MVP** — triggered later by the data/eval gate.

## Testing
- Deterministic `cub` CLI (label-add/dataset-list/dataset-export held-out split/replay-label/score-tally
  convergence math): offline unit tests, no Claude.
- The convergence judgment + practice-batch autograde: live via the `cub-reviewer` subagent (plan usage),
  exercised on a sample run; the integrity invariant (synthetic ∉ held-out) tested offline.

## Out of scope
The reward-model fine-tune infra (gated milestone) · pairwise-comparison capture (user deprioritized) ·
ops/connector work · unattended-cloud autonomy.
