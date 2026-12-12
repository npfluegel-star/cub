# ML Tier 2/3: Gate-Calibration → Bandit → Embeddings → Reward Model — Design

## Problem
The ML flywheel + the integrated verify subsystem already provide: reward-export (NDJSON training data by
provenance tier), finetune-readiness gate, data-calibrated independence weights, ECE/Brier, the frozen eval. What's
missing: the autonomy gates use RAW reviewer confidence (uncalibrated); no per-choice outcome logging (decisions
are heuristic); embeddings are keyword-only; and the reward-model's consuming side (features + trained model)
doesn't exist. Build the four Tier-2/3 rungs to close these — ToS-clean (pure-local, no API key; the "reward
model" is a SEPARATE small local classifier, never a Claude fine-tune).

## Decisions (user)
1. Add a LOCAL embedding model (sentence-transformers, offline).
2. Build the reward-model pipeline now, gated to fire when gold passes finetune-readiness.
3. Heavy deps (scikit-learn, sentence-transformers, numpy) → OPTIONAL `[ml]` extra with graceful fallback (keyword
   retrieval / reward-predict no-op when absent) so the base plugin stays light + Cowork-portable.

## Sequence (each builds on prior)
- **T1 Gate-calibration:** Platt+isotonic calibrator fit on gold (reviewer_confidence → correct), pick lower-ECE;
  feed CALIBRATED confidence into audit-decide + verify-trigger gates; per-gate outcome logging; raw fallback when
  unfitted. Migration v33 `confidence_calibration`. Pure stdlib (sklearn optional).
- **T2 Contextual bandit:** v34 `decision_log` (decision_point, context, action, outcome, reward); instrument
  cub-do/orchestrator to log + consult `policy-recommend` (learned best action, heuristic fallback + ε-explore);
  backfill reward on completion; `policy-update` (MAB → contextual); policy-lift metric.
- **T3 Local embeddings:** `[ml]` extra; overseer/embed.py (lazy local model) + v35 `embedding_cache`; vector mode
  for demos-select/list_memory + semantic rubric.is_duplicate (keyword fallback); `cub error-clusters` (cluster
  embedded failures/disagreements → systematic weaknesses; surface in briefing).
- **T4 Local reward model (data-gated):** overseer/reward.py — features = embedding ⊕ structured signals; `cub
  train-reward` GATED by finetune-readiness → local classifier on reward-export (graded+adjudicated) predicting
  human_label + calibrated confidence; held-out eval + promote-only-if-beats-baseline (reuse eval-gate); `cub
  reward-predict` iteration-0 triage (never auto-accepts; prose reviewer/critic/human gate; no-op without a
  promoted model).

## Integrity / constraints
ToS-clean (pure-local, no API key, no Claude fine-tune). Only human+backed gold trains/calibrates. The reward
model NEVER auto-accepts — it triages/pre-screens; the prose reviewer + critic + human still gate. T4 promote is
regression-gated by the frozen eval. `[ml]` deps optional + graceful fallback (base plugin + Cowork unchanged).
Additive/backward-compat; 1092 tests stay green; migrations v33+. Built BY cub.

## Reuse
verify: reward-export, finetune-readiness, agreement_finetune_slice, independence-weights. flywheel: _ece/_brier,
eval_sets/eval-score/eval-gate, audit-decide, demos-select, list_memory, rubric.is_duplicate. core:
jobs/iterations/crosscheck/escalations (bandit context + clustering), verify-trigger.

## Testing
T1: calibrator lowers ECE on a synthetic over/under-confident set; gates use calibrated conf; raw fallback. T2:
decision_log round-trip; policy-recommend beats random on a seeded reward table; heuristic fallback. T3: embed+
cache (skip if no `[ml]`); vector beats keyword on a semantic-non-lexical match; error-clusters group seeded
families; keyword fallback. T4: train-reward refuses when not ready, trains+evals when seeded-ready, promote
rejects a worse model, reward-predict no-ops without a promoted model. Live per phase.

## Out of scope
Fine-tuning Claude (never — ToS); any API-key/network ML (local only); auto-accepting on the reward model;
team-scale (separate); deeper RL beyond contextual bandit.
