# Verification Honesty + Readout — Design (mini-phase, stacks on Phase A/B/C)

## Problem
The measurement layer now reports point estimates (catch-rate 0.75, weight 0.25) computed from small samples. Per
[[feedback-ground-in-data-not-invented-indexes]], a measured number must not be *oversold* either: a 0.75 from
n=4 is nearly meaningless. And the signals are scattered across `trust-status` / `metrics` / `verification-eval-
report` / `finetune-readiness` with no single human-readable verdict. This mini-phase adds (1) honest uncertainty
on every measured rate, (2) a consolidated readout, (3) a measured method-diversity check, (4) an end-to-end proof
the pipeline composes. No new schema — all compute over existing tables. Pure-local/deterministic.

## H1 — Statistical honesty (Wilson CIs + sample-size adequacy)
- `_wilson_ci(k, n, z=1.96) -> [lo, hi] | None` (standard Wilson score interval for a proportion; None if n==0;
  clamp to [0,1]). A standard statistic — NOT an invented index.
- `verification-eval-report`: for `true_catch_rate` (k=caught seeded, n=n_seeded) and `false_positive_rate`
  (k=flagged correct, n=n_correct), add `*_ci: [lo,hi]` and `*_n`, and an `adequate` bool (`n >= CALIBRATION_MIN_N`).
- `independence-weights`: per method, alongside the weight (= marginal_detection_rate = unique_catches/n_seeded),
  add `ci: [lo,hi]` (Wilson on k=unique_catches, n=n_seeded) and `n_seeded`. The report carries `adequate`.
- Surfacing reads honestly: a rate below adequacy is shown with its CI and an `adequate:false` flag — never as a
  bare authoritative number.

## H2 — `cub verify-status` consolidated readout (CLI subcommand; pure-local; NOT a plugin command)
Compose into one object: trust tiers (graded/adjudicated/corroborated n, breaker_tier), efficacy (catch-rate +
CI + adequate, false-positive + CI), weights_source (calibrated|provisional), reward-export tier counts. Emit JSON
by default and a `--format text` plain-language one-pager with explicit verdict lines (e.g. "Catch-rate: 0.75
[0.30–0.95], n=4 — NOT YET ADEQUATE (need ≥10)"; "Weights: provisional"; "Breaker: locked — agreement < 0.70").
Reuses existing store helpers only.

## H3 — Method redundancy/complementarity (measured, from verification_eval_method)
`verification-method-overlap --db [--corpus-id]` → over seeded items: for each unordered method PAIR, `co_catch`
(items both caught), `jaccard` (|both| / |either|); per method, `complementarity` = unique_catches / total_catches
(share of its catches no other method got). Grounds the independence claim in measured diversity: two methods that
always co-catch are redundant, not independent. All directly-measured counts/ratios — no invented index.

## H4 — Golden-path integration test + demo
`tests/test_verify_pipeline_e2e.py`: a deterministic, offline end-to-end run through the CLI/store: seed a corpus
(seeded_error + correct) + per-method catches; record evidence-backed crosscheck rounds (B); `independence-weights`
→ assert `weights_source` flips provisional→calibrated once n_seeded≥10; `independence_stats` recomputes;
`reward-export` emits the tiers with raw signals; `verify-status` composes them; assert CIs present and `adequate`
transitions. Plus a short `docs/superpowers/verification-pipeline-demo.md` walking the same commands.

## Invariants (assert in tests)
- Wilson CI math correct (known fixtures); None at n=0; clamped [0,1]; `adequate` keyed on CALIBRATION_MIN_N.
- No new schema; no migration. No invented composite/normalized score anywhere (CIs, Jaccard, complementarity are
  standard measured quantities). Existing keys preserved (all additive). Commands count 17. Coherence green.
- verify-status/overlap are pure-local/deterministic; no Claude/network.

## Out of scope
Bayesian/bootstrap intervals (Wilson suffices and is exact-deterministic); auto-acting on low adequacy (report only).

## BUILD STATUS — paused 2026-06-23 (resume here)
Branch `verify-honesty-readout` (stacks on PR #2 `verify-evidence-eval-reward`; not yet a PR). Worktree:
`.claude/worktrees/verify-honesty`. Tests: `<repo>/.venv/bin/python -m pytest tests/ -q` from the worktree root.
- ✅ **H1** — Wilson CIs + sample-size adequacy (commit `54013fb`, pushed).
- ✅ **H2** — `cub verify-status` consolidated readout (commit `f4dfdf5`, pushed).
- ⏸️ **H3** — method redundancy/complementarity. The TDD-red spec is committed at
  `tests/test_cli_method_overlap.py` (currently `pytest.skip`ped at module level). REMAINING: implement
  `store.method_overlap(corpus_id)` + the `verification-method-overlap` CLI command per this note's H3 section
  (worked fixture is in the test docstring), then DELETE the module-level skip guard.
- ⬜ **H4** — golden-path offline e2e test (`tests/test_verify_pipeline_e2e.py`) + `docs/superpowers/verification-pipeline-demo.md`. Not started.
- Minor carried for final review: `calibrate_method_weights` recovers unique-catch count via `round(marginal*n)`
  (indirect; no realistic failure) — forward `eff["per_method"]` `marginal_ci` instead when convenient.
- Known-external (NOT ours): `test_session_hook.py::test_hook_emits_briefing_line_when_needs_you` fails because it
  shells out to the shared `cub` console script (editable-install → main's overseer), which a concurrent session
  was editing. Transient; resolves once main settles.
