# The ML Self-Improvement Flywheel (eval → active learning → optimization → self-play) — Design

## Problem
cub already collects rich data (gold dataset with held_out integrity, principles, probes, calibration/agreement,
snapshots/trend, replay-label + score-tally) but "learning" today only APPENDS principles. The next step is to
close real ML loops on that data. cub is Claude-based (no weights trained directly; ToS-clean), so "ML-like" =
optimizing the PROGRAM (prompts/principles/policies) + the data flywheel, with a trained model as the endgame.
User chose to build all four, sequenced eval-first.

## Flywheel (E → A → O → S)
- **E Frozen eval harness + regression gate** (foundation): versioned immutable eval set; replay reviewer; ECE/
  Brier + agreement; a gate so no change ships that regresses the eval.
- **A Active learning**: rank what to grade by information gain (uncertainty + reviewer⊥critic disagreement +
  est_marginal_gain), not a random ramp.
- **O Principle/prompt optimization**: propose principle/demo edits; accept only those that beat the frozen eval.
- **S Adversarial self-play**: critic generates hard cases to fool the reviewer; fooled cases → probes + principle
  updates; re-eval confirms.

## Phases / tasks
- E1 v20 `eval_sets` + `eval_items` (immutable snapshot of human+backed gold); `cub eval-freeze`/`eval-list`.
- E2 `ece`/`brier` helpers + `cub eval-score --predictions` (agreement+ece+brier).
- E3 `/cub-eval` skill: dispatch cub-reviewer over a frozen version → eval-score → record `eval_runs` row.
- E4 `cub eval-gate --baseline --candidate [--min-drop]` regression gate (agreement drop / ECE worse).
- A1 `cub audit-priority` (uncertainty + disagreement + marginal-gain ranking).
- A2 /cub-review surfaces top-priority first (active sampling; keep ramp for volume; sampled_by tag).
- A3 data-efficiency metric in snapshot/trend.
- O1 candidate principle proposer from eval failures.
- O2 `/cub-optimize`: propose → /cub-eval each candidate → eval-gate → accept only if it beats baseline.
- O3 `cub demos-select` few-shot demo bank; eval-gated.
- S1 cub-critic GENERATOR mode (hard near-miss cases).
- S2 `/cub-selfplay`: generate → reviewer grades → fooled → probes + /cub-learn; bounded N.
- S3 self-play yield + re-eval metric.

## Integrity / constraints
The eval set is FROZEN + human+backed only (existing held_out integrity extended to eval_items — no synthetic/
self-grades leak in). O + S changes are ALWAYS regression-gated by the frozen eval (never ship a regression).
Pure-local deterministic CLI/store; judgment agent-driven. Additive/backward-compat; 771 tests stay green; built
BY cub; migrations v20+.

## Reuse
dataset/gold + held_out integrity; principles + rubric.is_duplicate; probes + /cub-learn; crosscheck
disagreements; calibration + score-tally + replay-label; snapshots/trend + regression trip-wire; cub-reviewer/
cub-critic.

## Verification
Offline pytest per task (eval-freeze/immutability; ece/brier; eval-gate catches regression; audit-priority
ranking; demos-select; eval-gated principle accept/reject; critic generator + self-play capture). Live: eval-gate
catches a seeded regression; audit-priority surfaces boundary/disagreement first; eval-gated principle accept/
reject; self-play finds+fixes a blind spot (re-eval confirms).

## Out of scope (this program)
The actual reward-model/learned-reviewer TRAINING (endgame, data-gated — this program accrues the gold/metrics for
it); contextual-bandit learned routing + embeddings + full confidence-calibration-of-the-gates (Tier-2, later);
weight fine-tuning of Claude (never — ToS).
