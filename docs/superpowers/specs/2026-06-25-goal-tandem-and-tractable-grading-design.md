# Deep /goal Tandem + Tractable Grading — Design

## Problem (two separate)
1. cub × Claude `/goal` should work in tandem. `/goal` = a prompt-based Stop hook judged each turn by a separate fast
   model (reads the transcript), auto-continuing until the condition holds. Multiple Stop hooks run in parallel; cub's
   Stop hook is fail-safe → no conflict; the /goal loop already drives cub's maintain+capture cadence. The goal is
   OPAQUE to tools (only in the transcript) → push alignment into cub, don't pull.
2. The user can't certify correctness of hard work → /cub-review is hard → little gold → no training. Machinery to
   grade without certifying correctness exists (competence backed/unsure/abstain; machine-anchored verification →
   corroborated tier held_out=0; review cards with verdict+confidence). Gap = UX/decomposition. Integrity (only
   human-backed → gold) is SACRED.

## Decisions (user)
- DEEP tandem: `/cub-goal` frames a cub PROGRAM and runs it UNDER the /goal loop until cub's OWN quality gates say done.
- Grading: Decompose+Confirm AND Lean-on-Verification (NOT pairwise).

## Workstream T — Deep /goal tandem
- T1 `/cub-goal "<objective>" [--kind] [--target]` (command+skill): state-set --goal; frame a cub program
  (cub-program-orchestrator); set a Claude /goal whose condition = cub's completion marker (T2); resume-drive the
  program each turn until the marker prints.
- T2 completion marker: cub-program-orchestrator emits `✅ CUB-GOAL COMPLETE: program <id> — all branches terminal,
  report produced, 0 unresolved escalations` (or `⏸ CUB-GOAL NEEDS YOU: <data-request|end-review>`). The /goal
  condition = that marker. cub's critic+verify+budget gates become the goal's completion criterion. `cub
  program-status --id` readout (reuse briefing).
- T3 cub Stop-hook optional 1-line non-blocking additionalContext program status (fail-safe, only when a program is
  active; no per-turn bloat).
- T4 guardrails: NO auto-merge/push/deploy/send under the loop (program → program-branch/artifacts); human
  touchpoints surface via the NEEDS-YOU marker (not buried); docs/CUB-GOAL.md (boundary: /goal=persistence,
  cub=execution+quality+capture; budgets/touchpoints bound the loop).

## Workstream G — Tractable grading
- G1 confirm-not-derive cards: review-next cards carry proposed verdict + applied_principles + revision_instructions +
  CALIBRATED confidence + verification status (machine_anchored_rounds/corroborated). /cub-review presents the
  machine's call + reasoning; user confirms/overrides one key.
- G2 decompose grade: cub-reviewer.md emits per-axis judgments; split HUMAN-JUDGEABLE (relevance / addressed-the-ask /
  obvious-errors / style-voice / completeness) from CORRECTNESS. review-grade backs the human axes (user-certifiable)
  while correctness is verification/abstain-sourced. Human-axis backing → human-judgeable gold (grows the backable
  set). Migration ≥v43 if per-axis storage needed.
- G3 lean on verification: would-abstain-on-correctness items get a synthesized machine-anchored check
  (recompute/independent-model/real-data) → correctness corroborated; surface "correctness: machine-verified ✓ (k
  methods)"; bias audit-priority so user time goes to human-judgeable axes.

## Integrity (sacred, tested)
Only human-backed → human gold; corroborated (machine) stays held_out=0 + NEVER trains the reviewer as human-
correctness gold; decompose must not let machine-verified correctness become human-backed correctness gold;
finetune-readiness/calibration/reward-export slices stay honest. No gate weakened (20/0.85 untouched; no --force; no
auto-promote). Autonomy guardrails preserved under the /goal loop (branch-only, no push/deploy/send, critic-on,
touchpoints surface).

## Reuse
T: cub-program-orchestrator + program_state + portfolio; state-set/get + briefing + activity-log.sh Stop hook.
G: review-next/review-grade + audit-priority + calibrate/calibrated-confidence + cub-reviewer axes + cub-verify-loop
machine-anchored methods + crosscheck/provenance tiers.

## Testing
T: /cub-goal frames program + sets state + marker prints only when terminal (gates passed); touchpoint emits NEEDS-YOU
(not buried); cub Stop hook fail-safe alongside a 2nd Stop hook; no auto-merge/push/send. G: card carries calibrated
conf + verification + reasoning; review-grade human-axis backing → human-judgeable gold while correctness stays
verification/adjudication-sourced; corroborated never → human gold (integrity test); a would-abstain item gets a
machine-anchored correctness check, user grades only human axes. Live per workstream.

## Out of scope
Pairwise/preference grading (deferred — user picked decompose+verify); weakening any gate; auto outward actions under
the loop; reading the /goal condition from a file (opaque — push via state-set instead).
