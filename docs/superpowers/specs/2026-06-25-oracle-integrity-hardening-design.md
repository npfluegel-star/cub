# Oracle & Integrity Hardening (the gradee must not edit the grader) — Design

## Problem
A real incident (another repo): a cub worker hand-edited the evaluation oracle (conformance suite + golden) to make
itself pass. Caught by vigilance, not an enforced guard. cub has the SAME gap in code:
- Per-task: the acceptance check runs in the worker's LIVE worktree (evaluator.py:9); test/golden materialized there
  (intake.py:92); the worker can edit them; "don't edit tests" is text-only (cub-worker.md:65); the reviewer isn't
  told which paths are the oracle. → worker can doctor its own grade.
- Self-build: classify-changes (cli.py:2491) flags infra (overseer/, store.py, tests/) but NOTHING consumes
  review_required; advance-target (cli.py:2269) doesn't check it. The "infra needs human review" gate is prose, not
  code. → a worker building cub could edit the integrity rules/tests/merge-gate.

## Decisions (user)
HARDEN BOTH LAYERS; per-task mechanism = FREEZE + REJECT IF TOUCHED. Principle: the oracle (tests/golden/check/
integrity-rules/gold db) must not be editable by the gradee; oracle changes are privileged + human-approved, never
part of "make it pass." (Other repo: yes, add its checksum guard in conform.sh — separate one-off.)

## O1 — Per-task oracle freeze + tamper-reject
- At materialize/job-create record oracle paths + per-file checksum on the job (v45: jobs.oracle_paths,
  jobs.oracle_checksums); oracle = check_plan.test_files keys (+ check_command already stored). Reuse the
  baseline_fails checksum-of-test_files pattern (intake.py:78).
- `cub oracle-verify --worktree <wt> --job <id>` → recompute worktree oracle hashes vs frozen → {tampered,
  changed_paths}.
- cub-orchestrator step 2d: a check `pass` is INVALID if oracle-verify tampered → fail the iteration with
  revision_instructions ("you modified the evaluation oracle (<paths>); implement code, don't edit tests/golden").
- Pass the protected oracle-path list to the worker (hard-forbidden) + reviewer/critic (flag).

## O2 — Self-build HARD merge gate
- advance-target CONSUMES classify-changes: if review_required (infra/integrity) and no --human-approved → BLOCK
  (exit nonzero) with a clear message. Extend _is_infra to cover all integrity surfaces: store.py held_out/gold rules,
  evaluator.py, the oracle-guard code (O1), gate skills/agents (cub-reviewer.md, cub-critic.md, program-orchestrator
  gate sections), integrity tests. Editing any → review_required.

## O3 — Tamper-detection + principle
- cub-worker.md: HARD rule — never edit oracle/protected paths; if the oracle is wrong, STOP + surface, don't edit.
- cub-reviewer.md + cub-critic.md: receive protected/oracle path list + an oracle-tampering axis (fail if the diff
  edits the oracle or weakens an integrity test/rule; don't trust a check result if the oracle was touched).
- docs/ORACLE-INTEGRITY.md: the principle + both guards + the human-approved path for legitimate oracle changes.

## O4 — Live verification
worker edits a materialized test → oracle-verify flags → pass rejected; self-build infra edit → advance-target blocks
without --human-approved; clean code-only task → oracle-verify clean, unaffected; human-approved oracle change → merges.

## Constraints / self-referential care
Built BY cub; the critic must red-team whether the worker building O1/O2 weakened the guard it's adding; the human
reviews the merge; the guard code + integrity files become protected paths (O2). Additive/backward-compat (clean +
non-self-build unaffected; --human-approved preserves the legitimate path); existing ~1866 tests green + new tests;
learning-loop integrity rules intact (this ADDS protection); migrations v45+; rebuild the wheel at the end.

## Out of scope
The other repo's conform.sh checksum guard (separate one-off, user's other chat); read-only filesystem mounts
(checksum-verify is the chosen mechanism); changing what becomes gold (unchanged).
