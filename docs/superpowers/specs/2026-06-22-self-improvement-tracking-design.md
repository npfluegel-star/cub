# Longitudinal Self-Improvement Tracking (Capstone) — Design

## The problem
CUB now has the full self-improvement machinery — convergence reviewer, passive self-grading, competence-aware
gold, the critic + adjudication + critic→reviewer learning, calibration panels. But every metric is a
**snapshot**. The one question that validates the entire project has no answer yet: **"Is CUB getting more
autonomous and more trustworthy the more I use it?"** Without a longitudinal view, "it learns" is a claim, not
a measurement. This capstone makes it measurable.

## Mechanism
1. **`cub snapshot` (capture current signals into a time series).** Migration v10: `metric_snapshots`
   (id TEXT PK, created_at REAL, + the key signals as columns). `cub snapshot --db` computes the CURRENT metric
   values and inserts a timestamped row; returns the row. The signals (same numbers `cub metrics` shows, so
   they must be computed by ONE shared helper — see below):
   - `agreement` (REAL|null) + `n_gold` (INT) — reviewer trustworthiness on backed gold.
   - `audit_rate` (REAL) — current human-oversight load (shrinks as trust grows).
   - `critic_precision` (REAL|null) + `critic_value_rate` (REAL|null) — the critic's calibration.
   - `principles_count` (INT) — how much the reviewer has learned.
   - `jobs_passed` / `jobs_total` (INT) — throughput.
   - `median_iters_to_done` (REAL|null) — efficiency.
2. **Shared metric computation.** Extract the existing `cub metrics` scalar computation into one reusable
   helper (e.g. `_compute_snapshot_metrics(store) -> dict`) so `metrics` and `snapshot` cannot drift. Pure
   refactor; the existing metrics tests guard it.
3. **`cub trend` (is it improving?).** `cub trend --db [--last N]` reads the last N snapshots (default all),
   and for each signal reports first→latest delta + a direction read keyed to what "better" means:
   `agreement ↑`, `audit_rate ↓`, `critic_value_rate ↑`, `principles_count ↑`, `median_iters_to_done ↓`,
   `%passed ↑`. Output json + a readable text "Self-improvement trend" block (n snapshots, span, per-signal
   delta + ✓/✗ direction). Pure-local; null-safe (a signal with <2 non-null points → "n/a").
4. **Surface it.** A `/cub-improve` command (or extend `/cub-metrics`) that runs `cub snapshot` then `cub
   trend` — one call to record-and-show whether CUB is improving.

## What's reused / new
- **Reused:** the existing `cub metrics` computation (refactored into the shared helper); `store` reads
  (get_agreement, list_crosscheck, list_dataset_examples, list_jobs, get_iterations, principles list);
  `_audit_rate`; the `_MIGRATIONS` runner; CLI `_p(json)` patterns.
- **New:** migration v10 `metric_snapshots` + `add_snapshot`/`list_snapshots`; `cub snapshot` + `cub trend`;
  the `/cub-improve` surface.

## Built BY cub (dogfood)
This feature is built through cub's own loop: `cub-worker` implements each task (TDD, direct edits to the main
checkout — not a worktree, to avoid the editable-install bootstrapping wrinkle), `cub-reviewer` judges the diff,
and `cub-critic` adversarially gates the done-state. The crosscheck pairs are recorded — cub's own development
becomes cub's own dataset.

## Error handling / integrity
- All pure-local; deterministic except the snapshot timestamp.
- Null-safe everywhere (no gold yet → agreement null → trend reports "n/a" for that signal, never crashes).
- `snapshot` must reflect EXACTLY what `metrics` reports (shared helper guarantees this).

## Testing
- Migration v10 columns; add/list_snapshots round-trip.
- `_compute_snapshot_metrics` returns the same values the metrics handler reports (the metrics tests still pass
  after the refactor).
- `cub snapshot` inserts a row with the current values; `cub trend` computes correct deltas + direction on
  seeded snapshots (improving / declining / flat / <2 points → n/a). json + text.
- Live: take two snapshots with improving values → `cub trend` shows agreement ↑, audit_rate ↓, etc.

## Out of scope
Plotting/visualization (text deltas only). Auto-snapshotting on a timer (the user/`/cub-improve` triggers it).
Causal attribution (which principle caused which gain). The fine-tune milestone.
