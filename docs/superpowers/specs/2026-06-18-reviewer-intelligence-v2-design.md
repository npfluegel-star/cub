# Reviewer Intelligence v2 — Practice-Problem Generator (Design)

## Context / problem
RI v1 (built, 60 tests, live-proven) lets the user teach the reviewer one principle per comment and
measure agreement on a human gold set. But human feedback is sparse (~10–20/day, tapering), so each
comment must go further. v2 turns one comment into many **graded probes** — synthetic
"practice problems" that test whether a freshly-learned principle generalizes — and uses active
learning so the human only grades the *informative* ones. Goal: pin down each principle's boundary
fast, concentrate scarce feedback where it matters, and make probing **self-damping** (it dries up as
the reviewer gets calibrated). Builds on v1; spec preview in
`2026-06-18-reviewer-intelligence-design.md` §v2; sequence in the roadmap plan.

## Decisions (settled in brainstorming)
- **Trigger:** eager, on `overseer learn`. After v1 distills a principle, generate K probes for it
  immediately, auto-grade, surface the uncertain ones. No background daemon (predictable, bounded).
- **Stop-probing signal:** **M clean probes in a row** (auto-graded matching their intended verdict at
  high confidence, with no human disagreement on any surfaced probe for that principle). A human
  disagreement resets the streak and re-opens probing.
- **Probe substrate:** synthesized (scenario + candidate-answer) pairs only for v2 core. The tiered
  "occasional full worker re-run" reality check is **deferred to after Phase 1** (per roadmap).

## The loop
feedback → v1 distills a principle → **v2 probe cycle** for that principle:
1. **Generate K probes** — (scenario + candidate-answer) pairs, including **contrast pairs**: some
   where the principle SHOULD fire (candidate violates it → `intended_verdict = fail`) and some where
   it must NOT (candidate is fine → `intended_verdict = pass`). The `intended_verdict` is the
   generator's *hypothesis*, never ground truth.
2. **Auto-grade** each probe with v1's `evaluator.review_artifact` (scenario as goal, candidate as the
   "diff", current active principles). Compare reviewer `result` + `confidence` to `intended_verdict`:
   - agree **and** confident (≥ `CONFIDENCE_THRESHOLD`) → **clean** (low info): bump the principle's
     clean streak; not surfaced, not gold.
   - disagree **or** low confidence → **surfaced** (high info): enqueue into `overseer review`.
3. **Human grades surfaced probes** → the human verdict becomes a **gold item** (human-only) and
   records (dis)agreement on the source principle. A disagreement resets the clean streak.
4. **Self-limiting:** when a principle reaches **M clean in a row**, mark it `calibrated` → stop
   generating probes for it until a future disagreement re-opens it.

## Integrity rule (carried from v1, load-bearing)
A probe's `intended_verdict` is a hypothesis. **Auto-grading only decides what to surface; it never
creates a trusted label. Only human-graded probes become `gold_items`.** This preserves v1's
guarantee that the agreement metric is measured purely against human judgments — synthetic probes can
sharpen the rubric (and the clean-streak heuristic) but can never inflate the score.

## Governors (anti-exponential — the user's core worry)
- **Bounded fan-out:** at most K probes per principle per cycle (`PROBE_K`, default 5).
- **Calibrated flag:** a calibrated principle generates zero probes.
- **Daily surface cap:** at most `DAILY_SURFACE_CAP` (default 20) probes surface to the human per day;
  excess stays `pending` and is shown subsequently (never dropped silently). The human views a
  per-principle calibration rollup, not raw probes (full dashboard is Phase-1-shared, deferred).
- **M small** (`CLEAN_STREAK_TARGET`, default 3): principles calibrate quickly, so probing
  concentrates on shaky principles and tapers overall.

## Components
- **`overseer/probes.py`** (NEW):
  - `generate_probes(principle: dict, backend, k=PROBE_K) -> list[dict]` — LLM → up to k
    `{scenario, candidate_answer, intended_verdict, is_contrast}`; defensively dropped if malformed.
  - `autograde(probe: dict, principles: list[dict], backend) -> tuple[str, float]` — runs
    `review_artifact`, returns `(result, confidence)`.
  - `run_probe_cycle(principle_id, store, backend, k=PROBE_K) -> dict` — skip if the principle is
    `calibrated`; else generate → autograde → persist each probe with `status` clean|surfaced; update
    the principle's clean streak; set `calibrated` when the streak hits `CLEAN_STREAK_TARGET`; respect
    the daily surface cap. Returns counts.
  - `grade_probe(probe_id, human_verdict, store) -> str` — sets the probe's `human_verdict`/status,
    creates a human `gold_item`, and on disagreement with `intended_verdict` resets the source
    principle's clean streak + clears `calibrated`. Returns the gold id.
- **`overseer/store.py`** (MODIFY): new `probes` table; `principles` gains `clean_streak INTEGER
  DEFAULT 0`, `calibrated INTEGER DEFAULT 0`; CRUD: `add_probe`, `list_probes(status=...)`,
  `set_probe_grade`, `bump_clean_streak`/`reset_clean_streak`/`set_calibrated`,
  `count_surfaced_today`.
- **`overseer/cli.py`** (MODIFY): `learn` runs `run_probe_cycle` for each newly-distilled principle;
  `review` also lists surfaced probes (pinned with the iteration queue); new `grade <probe_id>
  --verdict pass|fail` records a probe grade (no model call). `learn`/probe generation use the
  subscription guard (model calls); `review`/`grade` do not.
- Reuses v1: `principles`, `gold_items`, `review_artifact`, `learning.distill/amplify`, the `overseer
  review` surface.

## Data model
`probes`: `id, principle_id, scenario TEXT, candidate_answer TEXT, intended_verdict (pass|fail),
is_contrast INTEGER, reviewer_verdict TEXT, reviewer_confidence REAL, status (clean|surfaced|
human_graded), human_verdict TEXT NULL, created_at REAL`.
`principles` (+): `clean_streak INTEGER DEFAULT 0, calibrated INTEGER DEFAULT 0`.
Defaults (module constants): `PROBE_K=5`, `CLEAN_STREAK_TARGET=3`, `DAILY_SURFACE_CAP=20`.

## Error handling
- Malformed probe-generation output → that probe is dropped (never raises); a cycle with zero usable
  probes is a no-op (logged).
- `autograde` reuses `review_artifact`'s degrade path (empty/invalid → low-confidence fail → that
  probe surfaces rather than silently auto-resolving — fail safe toward human review).
- Calibration is reversible: `calibrated` is a flag flip, re-opened by any human disagreement.

## Testing
All offline via the injected fake `ClaudeBackend` (probe generation + autograde route through
`run_oneshot`). Tests: generate_probes parses/drops malformed; autograde clean vs surfaced bucketing
by intended-verdict + confidence; `run_probe_cycle` respects `calibrated` (no probes), bumps streak on
clean, surfaces on contested, sets `calibrated` at `CLEAN_STREAK_TARGET`, honors the daily cap;
`grade_probe` creates a human gold item AND resets streak/calibrated on disagreement; **synthetic
probes never create gold items except via `grade_probe`** (human path). Live: `learn` a principle,
watch probes surface in `review`, `grade` a couple, confirm calibration + `eval-reviewer` movement.

## Relationship to roadmap
v2 core needs no durability → builds right after v1. The deferred **real-run probe tier** and a
**per-principle calibration dashboard** ride on Phase 1. v1's `score_agreement` `by_domain` stub gets
upgraded to per-principle calibration here (the clean-streak/`calibrated` state is that signal).

## Deferred (post-v2-core)
Occasional full-worker-re-run probes (tiered realism check) · per-principle calibration dashboard UI ·
information-gain ranking of the daily surface queue (v2 uses simple recency within the cap) ·
auto prompt-optimization against the enlarged gold set.
