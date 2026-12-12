# Verification Efficacy Eval + Data-Calibrated Weights — Design (Phase A)

## Problem
The verifier has machinery but **no measured efficacy**: nothing says "of N deliberately-wrong artifacts, the loop
caught M." And the independence weights (falsify/opposite-assumptions=0.5, machine methods=1.0) are **invented
constants**, exactly what [[feedback-ground-in-data-not-invented-indexes]] warns against. This phase MEASURES the
loop's catch rate against a seeded-error corpus and **replaces the invented weights with measured marginal
detection rates** — every weight becomes a directly-observed quantity, or is labeled `provisional` until enough
data exists.

## Mechanism (reuse: contrast-probe construction, score-tally logic, _drift, metric snapshots)
1. **Seeded-error corpus** (reuse the contrast-probe idea): each eval item is `kind ∈ {seeded_error, correct}` with
   an `intended_verdict` (`fail` for a deliberately-wrong artifact, `pass` for a correct one). The verifier/loop is
   run (or its prior recorded verdict ingested) producing a `produced_verdict`. For seeded items we additionally
   record, per attempted method, whether THAT method caught the error — the per-(item,method) grain needed for
   honest per-method lift.
2. **Efficacy report (pure-local, deterministic):** `true_catch_rate` = seeded items where produced==intended==fail
   / n_seeded; `false_positive_rate` = correct items flagged fail / n_correct; `per_method`: detection_rate
   (caught/n_seeded) and **marginal_detection_rate** (seeded items caught by that method AND no other / n_seeded);
   machine-anchored vs Claude-only catch comparison.
3. **Data-calibrated weights:** a method's calibrated weight = its **measured marginal detection rate** — a real
   number in [0,1] (the fraction of seeded errors only it caught). A method that never uniquely catches gets
   weight 0 (correctly: it adds no independent evidence). `independence_stats` uses calibrated weights when
   `n_seeded ≥ CALIBRATION_MIN_N`; otherwise it returns the documented 0.5/1.0 defaults **labeled
   `weights_source: provisional`** (never presented as calibrated truth). `weighted_convergence` = sum of the
   active weights over distinct methods present.
4. **Drift + surface:** snapshot `true_catch_rate` over time; reuse `_drift` to flag regression; surface
   catch-rate, false-positive rate, and `weights_source` in `trust-status` / `metrics` / `briefing`.

## Schema deltas (additive; latest committed = 21)
- **Migration 22:** `verification_eval_item(id TEXT PK, corpus_id TEXT, kind TEXT, intended_verdict TEXT,
  produced_verdict TEXT, created_at REAL)` and `verification_eval_method(id TEXT PK, item_id TEXT, method TEXT,
  caught INTEGER, machine_anchored INTEGER, created_at REAL)`.
- **Migration 23:** `method_weights(method TEXT PK, weight REAL, marginal_detection_rate REAL, n_seeded INTEGER,
  calibrated INTEGER, updated_at REAL)`.
- **Migration 24:** `verification_catch_snapshot(id TEXT PK, corpus_id TEXT, true_catch_rate REAL,
  false_positive_rate REAL, n_seeded INTEGER, n_correct INTEGER, created_at REAL)`.

## CLI surface (pure-local/deterministic — no Claude in the CLI)
- `verification-eval-record --db --id --corpus-id --kind {seeded_error,correct} --intended-verdict
  --produced-verdict` (writes an item).
- `verification-eval-method-record --db --id --item-id --method {…5…} --caught {0,1} --machine-anchored {0,1}`
  (per-method catch on a seeded item).
- `verification-eval-report --db [--corpus-id]` → `{n_seeded, n_correct, true_catch_rate, false_positive_rate,
  per_method:[{method, detection_rate, marginal_detection_rate, n}], machine_anchored_catch_rate,
  claude_only_catch_rate}`.
- `independence-weights --db [--corpus-id]` → computes per-method calibrated weight = marginal_detection_rate,
  writes `method_weights` (calibrated=1 when n_seeded≥CALIBRATION_MIN_N). Reports the table.
- `verification-catch-snapshot --db [--corpus-id]` → records a catch snapshot; `verification-catch-trend --db`
  (or fold drift into existing trend) flags regression via `_drift`.

## Store methods
`add_verification_eval_item`, `add_verification_eval_method`, `list_verification_eval_items(corpus_id=None)`,
`list_verification_eval_methods(corpus_id=None)`, efficacy computation helper, `set_method_weight`/
`get_method_weights`, and **`independence_stats` reads `method_weights`** (calibrated) else defaults (provisional),
adding `weights_source` to its return. `add_catch_snapshot`/`list_catch_snapshots`.

## Invariants (assert in tests)
- Catch-rate and false-positive computed purely from stored items; no live runs required.
- Calibrated weight == measured marginal detection rate (a method with 0 unique catches → weight 0). NO invented
  scalar or normalization.
- `independence_stats` returns `weights_source: provisional` until `n_seeded ≥ CALIBRATION_MIN_N`, then
  `calibrated`; the 0.5/1.0 defaults are never relabeled as calibrated.
- corroborated provenance still excluded from agreement (unchanged); the two agreement numbers stay unblended;
  command count unchanged; new skill auto-discovered.

## ToS / scoping
The deterministic core (corpus, scoring, calibration, snapshots) runs offline with NO live runs. Populating
`produced_verdict`/per-method catches via a LIVE reviewer/loop dispatch is optional and gated (live runs must stay in-session; see the
ToS note in the cub-as-claude-code spec); the eval can ingest verdicts already recorded from prior runs. A new offline-first
skill `cub-verify-eval` documents seeding a corpus and recording outcomes.

## Testing
- Catch-rate/false-positive math on seeded fixtures; per-method detection + marginal (unique-catch) lift;
  machine-vs-Claude catch comparison.
- Weights provisional below CALIBRATION_MIN_N → calibrated above; a never-unique method → weight 0; a method that
  uniquely catches → positive weight; `independence_stats` switches source and recomputes `weighted_convergence`.
- Catch snapshot + drift flag on a declining series.
- Surface keys present in trust-status/metrics/briefing; no blended agreement; corroborated still excluded.
- Coherence green; commands count unchanged.

## Out of scope
Auto-running the live loop to populate the corpus (gated); any fabricated composite "efficacy score" — only
directly-measured rates are reported.
