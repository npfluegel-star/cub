# Boom 4 — Deep Research Verification (Depth: correctness) — Design

## Problem
For the user's highest-stakes work (quantitative investment research), being confidently-wrong costs the most. The
evidence-check infra (recompute-and-compare / sanity-invariant / source-presence) is a start, but a single
recompute can share the same mistake. The leap: a verification HARNESS that proves a quant claim by attacking
it independently — build a model a different way, sweep the inputs, and (via Boom 2 grounding) cross-check
against the user's real data. This is where grounding pays off.

## Mechanism (reuse-heavy: extends evidence-checks + baseline-guard + the high_stakes gate + grounding)
1. **V4.1 deep-verification pattern library** (documented in cub-do/cub-intake, alongside the existing evidence
   patterns) — three patterns, each expressible as a baseline-guarded `check_command`:
   - **independent-model:** build a SECOND model/derivation a *different* way (different formula, method, or a
     small simulation) and assert it agrees with the reported figure within tolerance. (Catches shared-method
     errors a single recompute misses — e.g. the Jensen E[MOIC] error.)
   - **sensitivity-sweep:** vary the key inputs ± a range; assert the *conclusion* (sign/threshold/ranking) is
     robust, or report the break-point. (Catches conclusions that hinge on a fragile assumption.)
   - **real-data-cross-check:** pull the relevant real figure via Boom 2 read-only grounding (recorded to the
     artifact's `grounding.json`) and assert the artifact's claim matches the real data within tolerance.
     (Catches figures that drifted from reality.)
2. **V4.2 synthesis for high-stakes research:** when a task is `task_type=research` AND `high_stakes` (the gate
   from Phase D criticops), cub-do/cub-intake SYNTHESIZE ≥1 deep-verification check (independent-model /
   sensitivity / real-data) — not just a recompute — and baseline-guard it (must FAIL on baseline). The worker
   (cub-research-analyst, grounding-capable) builds the artifact + the verification evidence.
3. **V4.3 reviewer enforcement + the gate:** cub-reviewer's Evidence axis, for high-stakes research, requires
   the deep-verification evidence to be PRESENT and the check to PASS (a plausible-but-unverified quant result
   is NOT done). The orchestrator runs the synthesized check as the gate (reuse) + the existing critic gate
   (Phase D high_stakes) provides the adversarial pass. No new agent required — the harness is the synthesized
   checks + the research-analyst building them + reviewer/critic enforcing.

## Reuse
The evidence-check patterns + `cub baseline-guard` + the orchestrator check flow; the worker Bash/Python (builds
+ runs models/simulations); Boom 2 read-only grounding (real-data-cross-check); the `task_type=research` routing
(Boom 3) + `high_stakes` gate + the critic (Phase D); the reviewer Evidence axis.

## Integrity / scoping
- Deep verification is gated on `task_type=research` + `high_stakes` (so it doesn't burden ordinary tasks).
- The checks are baseline-guarded (must fail before the artifact exists) — never vacuous.
- real-data-cross-check uses ONLY the Boom 2 read-only grounding (no write surface).

## Testing
- The three deep patterns are documented in cub-do + synthesized for high_stakes research (structural/coherence).
- reviewer Evidence axis requires deep verification for high_stakes research (structural).
- Live: a quant artifact with a deliberately WRONG figure is caught by an independent-model recompute /
  sensitivity / real-data check (baseline-guarded), and PASSES with the correct figure.

## Out of scope
A fully separate cub-verifier agent (the harness = synthesized checks + research-analyst + reviewer/critic —
leaner, reuses everything). Auto-building arbitrarily complex models (the worker builds what the check needs).
Writing to the user's systems (grounding stays read-only).
