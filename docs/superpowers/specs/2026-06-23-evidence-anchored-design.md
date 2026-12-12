# Evidence-Backed Machine-Anchoring — Design (Phase B)

## Problem
The looped verifier ([[2026-06-23-looped-verification-design]]) credits a round `machine_anchored=1` on the
strength of a self-reported flag. The only guard is that Claude-only methods (falsify, opposite-assumptions) can't
claim it. But a `independent-rederivation` or `sensitivity-sweep` done by pure reasoning — no code run, no real
data pulled — can still be recorded as machine-anchored, which inflates `independent_n`/`weighted_convergence` and
lets the WEAK "Claude-only agreement" case masquerade as machine-anchored convergence. Independence credit must be
backed by *evidence the machine actually ran*, not a claim.

## Mechanism (reuse-heavy: extends crosscheck_round + reuses _run_check + baseline_fails + grounding.json)
A round may be stored with `machine_anchored=1` ONLY if it attaches verifiable evidence:
- **real-data** → a `grounding.json` path that exists, JSON-parses, and carries ≥1 non-null grounded value
  (reuses the read-only grounding pattern, `docs/.../2026-06-22-grounding-design.md`).
- **sensitivity-sweep / independent-rederivation** → a `check_command` that is actually executed via
  `overseer/evaluator.py::_run_check` (captures exit code + stdout/stderr). When a `--target` repo is supplied, the
  command is additionally run through `overseer/intake.py::baseline_fails` to prove **non-vacuity** (it must FAIL on
  the clean baseline — a check that already passes proves nothing).

`crosscheck-round-record` REJECTS (rc 1, no row) a `--machine-anchored 1` record that supplies no evidence, or
whose grounding is unparseable/empty, or whose check is vacuous (passes on baseline). Because the write path is the
only way `machine_anchored=1` enters the table, the stored flag — and therefore `machine_anchored_rounds` and the
machine-anchored contribution to `independence_stats` — becomes evidence-backed by construction. No change to the
independence math is needed; the gate is at write time.

## Schema delta (additive, migration 21; latest committed = 20)
`ALTER TABLE crosscheck_round ADD COLUMN` × 6: `check_command TEXT, check_output TEXT, check_exit INTEGER,
baseline_failed INTEGER, grounding_path TEXT, evidence_ok INTEGER`. All nullable; `evidence_ok` defaults absent
(0/None for legacy rows — which are all Claude-only or pre-Phase-B and unaffected).

## Reuse
`_run_check(worktree, command) -> (passed, "exit=<n>\n<out>")`; `baseline_fails(CheckPlan(check_command,
test_files), target) -> bool`; `CheckPlan` (intake.py); the existing `crosscheck-round-record` Claude-only guard;
the `grounding.json` read-only pattern. No new agent.

## Integrity / scoping
- evidence_ok means "real machine evidence attached & valid" — independent of the round's pass/fail verdict (a
  check that ran and returned exit 3 is still machine evidence; its exit is recorded for the loop to interpret).
- A `--check-command` with `--target` whose `baseline_fails` is False is VACUOUS → rejected.
- Claude-only methods remain rejected for machine_anchored=1 (unchanged). machine_anchored=0 rounds need no
  evidence (evidence fields stay null).
- Deterministic/pure-local; running the check is local subprocess execution (no Claude, no network beyond whatever
  the user's own check does). ToS-safe.

## Testing
- machine-anchored=1 with NO evidence flag → rejected, no row.
- valid grounding.json (≥1 value) → row, evidence_ok=1, grounding_path stored; empty/missing/unparseable → rejected.
- `--check-command "exit 0"` (no target) → ran, check_exit 0, evidence_ok=1; `--check-command "exit 3"` → ran,
  check_exit 3, evidence_ok=1 (evidence ≠ verdict).
- vacuous check with `--target` (passes on baseline) → rejected; non-vacuous (fails on baseline) → evidence_ok=1,
  baseline_failed=1 (reuse a tmp git repo like the baseline_fails tests).
- migration 21: columns added, idempotent, legacy rows unaffected.
- B2: cub-verify-loop skill documents attaching evidence; coherence green; commands count unchanged.

## Out of scope
Verifying the *content* of a grounding pull against the live source (the read-data correctness is the connector's
job); re-running checks at read time (evidence is captured once at write time).
