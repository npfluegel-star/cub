# Looped, Independence-Accounted Verification — Design

## Problem
For work the user cannot directly certify (edge research, advanced tooling), the human is **not a reliable
oracle**. Today CUB has a *single-shot* `cub-crosscheck` (one cub-reviewer + one cub-critic → `crosscheck-record`)
and a *single* `agreement` number (RI dispatches the reviewer over `held_out=1` gold → `score-tally` →
`set-agreement` singleton; `audit-decide` keys off it). Both are too weak above the user's paygrade: agreement
between Claude and Claude is not evidence, and a human vouch for an artifact they can't check is not ground truth.
Trust must come from (a) **convergence of INDEPENDENT attempts** and (b) **machine-checkable evidence** — never
from re-rolling the same Claude, never from a vouch on the uncheckable. This extends the deep-verification
patterns (see [2026-06-22-deep-verification-design.md]) into an automatic, looped, independence-accounted system.

## Invariants (asserted in tests, not just docs)
1. **Independence accounting (centerpiece).** Each crosscheck round records a `method` ∈
   {`falsify`, `opposite-assumptions`, `sensitivity-sweep`, `independent-rederivation`, `real-data`} and a
   `machine_anchored` bool. Convergence credits only **DISTINCT** methods toward `independent_n`; a repeat of an
   already-seen method adds corroborating texture, NOT independence (capped). Claude-on-Claude methods
   (`falsify`, `opposite-assumptions`) carry weight `0.5`; machine-anchored methods (`independent-rederivation`,
   `sensitivity-sweep` w/ numeric break-point, `real-data`) carry weight `1.0`. Weights stored and exposed in the
   convergence readout (`independence_stats`).
2. **Gold provenance split.** `provenance` ∈ {`graded`, `adjudicated`, `corroborated`}. Only `graded` (human
   backed a full artifact) and `adjudicated` (human decided a specific surfaced divergence) are `held_out=1` /
   agreement-eligible. `corroborated` (independent attempts converged, NO human verdict) is a **separate lower
   tier**: NEVER `held_out=1`, NEVER in agreement %, NEVER shrinks the audit rate — confidence-bounding /
   training pressure only. **Enforced at the CLI write layer** (`label-add`): `provenance=corroborated` forces
   `held_out=0`.
3. **Two agreement numbers, never blended.** `cub metrics` reports `agreement_on_graded` and
   `agreement_on_adjudicated` separately, plus a labeled `corroboration_rate` ("NOT certified") on the
   uncertifiable slice. No single blended figure anywhere. Both numbers are computed **pure-locally** from stored
   `dataset_examples` rows (match of `reviewer_state` vs `human_label` over `held_out=1` rows of that provenance).
4. **Circuit-breaker + budget.** The loop refuses to auto-expand when **graded-slice** agreement is None or
   `< 0.70` or `n_gold < 5` (can't drill a boundary you haven't located). Respects `DAILY_SURFACE_CAP=20` against
   currently-surfaced-ungraded count; at cap it surfaces nothing new (machine-only rounds may still run). Per-item
   round cap default 4. Dedup rounds by normalized method+framing.

## Schema deltas (additive, migration-owned; latest committed migration = 18)
- **Migration 19**:
  - `ALTER TABLE dataset_examples ADD COLUMN provenance TEXT` — backfill existing `held_out=1` rows → `'graded'`.
  - `CREATE TABLE IF NOT EXISTS crosscheck_round (id TEXT PRIMARY KEY, item_id TEXT, round_n INTEGER,
    method TEXT, verdict TEXT, confidence REAL, machine_anchored INTEGER, what_varied TEXT, created_at REAL)`.
- **Migration 20**: `ALTER TABLE jobs ADD COLUMN high_stakes INTEGER NOT NULL DEFAULT 0` and
  `ALTER TABLE jobs ADD COLUMN above_paygrade INTEGER NOT NULL DEFAULT 0`.
- `gold_items` (legacy) is left untouched — agreement-bearing rows live in `dataset_examples`.

## Store surface (new methods)
- `add_dataset_example(..., provenance=None)` — corroborated ⇒ held_out forced 0 (defense in depth alongside CLI).
- `add_crosscheck_round(...)`, `list_crosscheck_rounds(item_id)`.
- `agreement_by_provenance(provenance)` → `{agreement: float|None, n: int}` over `held_out=1` rows of that
  provenance (reviewer_state vs human_label match rate).
- `corroboration_rate()` → rate over `provenance='corroborated'` rows (labeled, not certified).
- `independence_stats(item_id)` → `{rounds, distinct_methods, independent_n, machine_anchored_n,
  weighted_convergence, methods:[...]}` — distinct-method credit + weighted sum (0.5 Claude / 1.0 machine).
- `create_job(..., high_stakes=0, above_paygrade=0)`.

## CLI surface (if/elif dispatch on args.cmd; JSON via _p; --db → Store)
- `label-add` gains `--provenance {graded,adjudicated,corroborated}` (enforce corroborated⇒held_out=0).
- `metrics` `autonomy` block: add `agreement_on_graded`, `agreement_on_adjudicated`, `corroboration_rate`
  (labeled). Keep no blended figure.
- `trust-status --db` → `{graded_n, adjudicated_n, corroborated_n, independent_n_distribution, breaker_tier}`.
- `verify-trigger --db --item ... [--reviewer-confidence] [--graded-verdict]` (pure-local) → `{fires: bool,
  reasons:[...], method_sequence:[...], round_budget: int}` after breaker + daily cap.
- `crosscheck-round-record --db --item --round-n --method --verdict --confidence --machine-anchored {0,1}
  [--what-varied]`.
- `finetune-readiness --db` → gate on graded+adjudicated held-out gold ONLY, agreement≥0.85 on that slice,
  n≥threshold; corroborated excluded.

## Loop algorithm (cub-verify-loop skill — replaces single-shot)
Per fired item, up to `round_budget` rounds, each a DISTINCT method in priority order:
1. `falsify` [cub-critic] — strongest objection. (Claude-only.)
2. `opposite-assumptions` / `sensitivity-sweep` [cub-research-analyst] — numeric sweep, report break-point.
   (machine_anchored.)
3. `independent-rederivation` [fresh cub-worker/cub-research-analyst] — re-solve by a DIFFERENT method, assert
   agreement within tolerance. (machine_anchored.)
4. `real-data` [read-only grounding vs e.g. Affinity/Harmonic/Notion → grounding.json]. (machine_anchored.)

Each round → `crosscheck-round-record`. **Adaptive stopping:** stop + surface for adjudication on a hard, specific
falsification; stop on a machine-anchored CONFIRMATION (independent recompute within tolerance outweighs more
critic passes). Compute `independent_n` + weighted convergence via the CLI. Then:
- **DIVERGENCE** → surface the objection via the existing `/cub-review` adjudication path; the human's verdict →
  `provenance=adjudicated` gold (`held_out=1`).
- **CONVERGENCE w/ ≥1 machine-anchored round** → `provenance=corroborated` (NOT gold; held_out=0). Report
  "corroborated by k attempts (j machine-anchored), not certified."
- **CONVERGENCE w/ ZERO machine-anchored rounds** → WEAK: not corroborated; flag "Claude-only agreement —
  independence unestablished"; if high_stakes, keep surfaced.

## Wiring (hooks gate/inject/account; judgment rounds run as session/subagent work)
- SessionStart hook (`session-start.sh`) appends a standing **TRUST PROTOCOL** directive (fail-safe).
- `cub-verify-loop` is a MANDATORY gated step in cub-orchestrator, cub-do, and the cub-review abstain path — it
  fires on the `verify-trigger` conditions without a manual command.
- A lightweight nudge hook (UserPromptSubmit/Stop) injects a one-line reminder when the adjudication queue has
  pending abstained/high_stakes items.

## Reuse
The deep-verification three patterns + `grounding.json` (Boom 2 read-only) + the high_stakes gate; cub-critic
(falsify) + cub-research-analyst (sweeps/rederivation); the `/cub-review` adjudication path + `label-add` gold
write; `crosscheck-record`/`-adjudicate`; the migration mechanism; `score-tally`/`set-agreement` (legacy single
agreement stays as a derived/legacy number).

## Trigger conditions (verify-trigger fires)
{ human graded `abstain` on the item } ∨ { job `high_stakes` } ∨ { reviewer_confidence < 0.7 }.

## Testing / integrity matrix
- Migration 19/20: columns + table + backfill `graded` + idempotent (old-DB simulate pattern).
- **Integrity:** a `corroborated` row CANNOT be promoted to `held_out=1` (CLI + store).
- metrics: two distinct agreement keys + labeled corroboration_rate, never a blended figure.
- independence: distinct-method credit; correlated-reroll (same method) discounted; machine-anchored weighting;
  weighted_convergence math.
- verify-trigger: each trigger condition; breaker paths (agreement None/<0.70/n_gold<5); daily-cap-at-limit
  surfaces nothing new; per-item round cap.
- loop (fake backend, offline): adaptive stop on falsification; stop on machine-anchored confirmation;
  divergence→adjudicated; convergence→corroborated; zero-machine→weak.
- finetune-readiness: gate passes/fails per condition; corroborated excluded.
- coherence: every new flag referenced in skills exists in argparse (no phantom flags).
- hook: TRUST PROTOCOL present in additionalContext; script still `exit 0`s when DB absent.

## Out of scope
Auto-train-and-swap of the reviewer (training/swap stays a manual human decision). Any write surface in the
real-data cross-check (grounding stays read-only). Blending the two agreement numbers anywhere.
