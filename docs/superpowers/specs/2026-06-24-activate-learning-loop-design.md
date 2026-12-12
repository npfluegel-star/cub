# Activate the Learning Loop — Capture → Low-Friction Grading → Autonomous Cadence — Design

## Problem (confirmed by Phase 0)
The flywheel is in neutral with an EMPTY gold set — gates working as designed against zero human grading.
Phase 0 readout (real dbs): every current-schema db has 0 dataset_examples, 0 jobs, 0 decision_log; the
`pending_audit` queue is empty everywhere; 0 held_out=1 human-backed gold; 0 backfilled bandit rewards. The only
data anywhere is 19 stale human rows in an old-schema ~/.cub/touchstone.db (pre-pipeline, held_out=0). **Fork B —
capture is leaking.** Root cause: provisional-row capture lives only in the cub-orchestrator job loop
(`/cub-do`/`/cub-program`), but real usage (and this session's cub-on-cub build) dispatches cub-worker/reviewer/
critic as SUBAGENTS directly + via framers — bypassing the loop. Zero jobs were ever created.

## Decision (user)
Proceed (Fork B). Consolidate the grading queue + learning substrate into ONE home-level db so grading accumulates
across all projects (the grader is one person; cub's judgment quality is global).

## Architecture: one home-level LEARNING db + capture on the verdict-producing seam
- **`_resolve_review_db()`** → `$CUB_REVIEW_DB` else `~/.cub/review.db` (home-level; parallels `_resolve_activity_db`).
  THE single source of truth for: the provisional grading queue + gold (dataset_examples), confidence_calibration,
  decision_log + policy_value, reward_model. A Store on it runs all migrations (same schema). Per-project state.db
  keeps operational state (jobs/session/program/memory) — unchanged.
- **Capture rides on the REVIEWER and CRITIC** (the components that produce a gradeable verdict on an artifact —
  present in every quality path, incl. direct subagent dispatch), NOT only the orchestrator. A "certifiable
  artifact" = one that got a reviewer/critic verdict; if no verdict was produced there is nothing to grade
  (so this is the correct, non-over-capturing gate).

## Phase 1 — Capture (Fork B fix)
- `cub review-capture --task-context <t> --artifact <a> --reviewer-state <s> --reviewer-confidence <c>
  [--est-marginal-gain <g>] [--id <override>] [--db <override>]`: writes ONE provisional row to the review db
  (default `_resolve_review_db()`): `graded_by=reviewer, human_label="", held_out=0, audit_status=pending_audit,
  source=real_run`, + reviewer_state/confidence/est_marginal_gain/task_context/artifact. **id = override else
  sha256(task_context\0artifact)[:16]** → INSERT OR IGNORE (idempotent across callers + re-runs). Reuse the same
  store path `label-add` uses (do NOT fork the write). Returns {captured, id, db}.
- Wire capture into: **cub-reviewer.md** (after its verdict JSON) + **cub-critic.md** (after its verdict JSON) +
  keep the **cub-orchestrator** done/escalate capture but retarget it through `review-capture` (content-hash id →
  idempotent, no double rows). All substantive artifact verdicts now queue exactly one provisional row in the
  global queue regardless of orchestration. Trivial/no-verdict work captures nothing.
- GUARDRAIL: still `graded_by=reviewer`, `human_label=""`, `held_out=0` — a self-grade, NEVER gold.

## Phase 2 — Low-friction grading (the leverage)
- `cub review-next [--limit N] [--db]`: pull top-N `pending_audit` from the review db ranked by `audit-priority`
  (info-gain first); for each emit a compact card: task_context, artifact/diff (capped), reviewer_state+confidence,
  and the one verdict it asks to confirm. Pure data out (the skill renders + collects the keystroke).
- `cub review-grade --id <id> --verdict pass|fail|abstain [--competence backed|unsure] [--db]`: writes the human
  grade through the EXISTING promotion path (reuse label-add machinery): confirmed pass/fail →
  `graded_by=human, held_out=1, human_competence=backed, human_label=<verdict>, audit_status=human_confirmed`;
  abstain/unsure → `held_out=0, audit_status=abstained, competence=unsure|abstain` (NOT gold). One write per item.
- Inline progress toward thresholds: `gold N/10 → calibrator`, `gold N/20 → reward model` (read finetune slice).
- `/cub-review` skill: default fast batch loop over `review-next` → present cards → collect one-key verdicts →
  batch `review-grade`. Target: grade 20 high-info-gain items in single-digit minutes. Reuse the existing
  /cub-review machinery; do NOT fork a second grading codepath.

## Phase 3 — Autonomous cadence (no human)
- `cub maintain [--db] [--min-new K]`: when ≥K new backfilled decision outcomes have accrued since last refit, run
  `policy-update` (bandit refit from backfilled rewards only — touches policy_value, read-only to gold); ALWAYS run
  `calibrate-confidence` GUARDED by its own data gate (no-op identity below 10 human-backed pairs → safe to schedule
  now, self-activates when Phase 2 produces grades). Targets the review db. Returns what it did. NEVER trains the
  reward model.
- Wire: the orchestrator's `decision-log-add`/`decision-outcome` retarget the review db (so the bandit consolidates);
  the **Stop hook** (activity-log.sh, fail-safe) also calls `cub maintain` (fail-safe, never blocks); session-start
  may suggest it. NEVER schedule `train-reward`.
- Briefing: surface readiness from the review db (`gold N/20`, calibrator active?, policy refit) so progress is visible.

## Hard guardrails (verbatim from the brief)
1. Never let a self-grade create gold (capture is always graded_by=reviewer/human_label=""/held_out=0; only
   review-grade/probe-grade/adjudication by the human creates gold). 2. Never lower FINETUNE_MIN_GOLD (20) /
   FINETUNE_AGREEMENT_THRESHOLD (0.85); never --force the train gate in the shipped flow. 3. Never auto-promote a
   reward model (stays behind reward-eval + reward-promote ECE/agreement gate). 4. calibrate-confidence fires only
   past its ≥10-pair gate; identity below. 5. Additive/backward-compat; existing tests green; new tests added;
   migrations forward-only (≥v40).

## Testing
P1: review-capture writes exactly once per certifiable verdict; re-run = clean no-op (content-hash id); graded_by=
reviewer + human_label="" + held_out=0 always; targets the review db; trivial/no-verdict → no row. P2: review-next
pulls in audit-priority order; review-grade confirmed → one human/backed/held_out gold row via the existing path +
increments readiness counters; abstain → no gold; no self-grade ever becomes gold. P3: maintain refits policy from
backfilled outcomes only; calibrate-confidence stays identity <10 pairs, activates ≥10; neither writes gold nor
trains reward; Stop hook calls maintain fail-safe. Full suite green; review db round-trips.

## Out of scope
Fine-tuning Claude (never). Lowering/bypassing train/promote gates. Training on self-grades or corroborated rows.
Auto-promoting reward models. Team-scale grading. Any new ML rung — this activates existing machinery.
