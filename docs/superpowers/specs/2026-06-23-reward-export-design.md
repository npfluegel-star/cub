# Reward-Data Export — Design (Phase C)

## Problem
`finetune-readiness` only *reports* readiness; the reward-model data program from the June 2026 direction review
that turns the verified tiers into training signal doesn't exist. We need to export the labeled tuples — with
their provenance tier and independence signals — as training data, **without inventing a composite reward
scalar** (ground claims in measured data, not invented indexes). Downstream training chooses how to weight; the export
ships the raw, measured signals.

## Mechanism (reuse: dataset_examples + independence_stats + weights_source + finetune-readiness)
1. **Link corroborated rows to their evidence.** A corroborated `dataset_example` is written by the loop for a
   specific verified artifact whose rounds live in `crosscheck_round` under an `item_id`. Add an optional
   `crosscheck_item` column to `dataset_examples` (set via `label-add --crosscheck-item`) so the export can join a
   corroborated row to its `independence_stats`/`machine_anchored_rounds`. graded/adjudicated rows (human gold)
   need no link — their independence fields are null.
2. **`reward-export` (pure-local NDJSON).** One line per `dataset_example` (optionally filtered by `--source`):
   `{id, task_context, artifact, label, provenance, verdict, certified, independent_n, weighted_convergence,
   machine_anchored_rounds, weight_source}`.
   - `certified = provenance in {graded, adjudicated}` (human-backed). corroborated → `certified=false`
     (explicitly NOT certified).
   - independence fields come from `independence_stats(crosscheck_item)` + the stored machine_anchored_rounds when
     `crosscheck_item` is set; else null/0.
   - `weight_source` = `store.weights_source()` (calibrated|provisional).
   - **NO `tier_weight` / composite reward scalar** — only raw signals + the tier label. Downstream decides.
3. **Readiness by tier.** Extend `finetune-readiness` with a `reward_export` block: `{graded_n, adjudicated_n,
   corroborated_n, weights_calibrated}`. Training/swap stays a MANUAL human decision (no auto-train).

## Schema delta (additive; latest committed = 24)
- **Migration 25:** `ALTER TABLE dataset_examples ADD COLUMN crosscheck_item TEXT`.

## CLI / store surface
- `label-add` gains `--crosscheck-item` (default None); `add_dataset_example(..., crosscheck_item=None)` persists it.
- `reward-export --db [--source] [--out <file>]` → NDJSON to stdout (or `--out` file). Pure-local/deterministic.
- `finetune-readiness` → add the `reward_export` tier-count block (reuse `agreement_finetune_slice` for
  graded+adjudicated; count corroborated; `weights_calibrated` from `weights_source()`).
- cub-verify-loop skill: the corroborated `label-add` records `--crosscheck-item <item>` so the export can join.

## Invariants (assert in tests)
- corroborated rows export with `certified=false`; graded/adjudicated with `certified=true`. corroborated never
  enters the agreement numbers (unchanged) and is a SEPARATE tier in the export.
- NO `tier_weight`/composite scalar anywhere in the export — only raw measured signals + tier label.
- Migration 25 additive/idempotent; `--crosscheck-item` optional (existing label-add behavior unchanged).
- weight_source label carried (calibrated|provisional); command count unchanged.

## Testing
- reward-export NDJSON shape; tiers separated; corroborated `certified=false`, graded/adjudicated `certified=true`;
  a corroborated row WITH a crosscheck_item carries its independent_n/weighted_convergence/machine_anchored_rounds;
  a graded row has null independence fields; NO `tier_weight` key in any line.
- label-add `--crosscheck-item` persists; omitted → null (back-compat).
- finetune-readiness `reward_export` counts by tier + weights_calibrated flag; corroborated excluded from the
  readiness gate (unchanged) but counted in the reward block.
- migration 25 additive/idempotent; coherence green; commands count unchanged.

## Out of scope
Auto-training or swapping the reviewer (manual decision); any normalized/composite reward scalar.
