# Operational Hardening — CI + e2e tests + no-dead-wiring guard + architecture map — Design

## Problem
cub is feature-complete for its direction; remaining big value is usage/data-gated (user's). In-scope progress =
hardening/operationalizing. Two gaps + one bug class: (1) NO CI — the integrity guards only run on manual pytest;
(2) NO end-to-end test — the recurring "built but inert in the real flow" class (oracle freeze unwired, briefing
patterns dead, nudge wrong db, maintain inert) was caught only by the cub-critic. Findings: 2066 tests, isolated,
pass base + [ml] (matrix); python ≥3.11; git tests set per-repo identity; hook tests run once cub on PATH; wheel-
freshness test only checks command presence (stale-but-has-commands passes).

## Decision (user)
Build CI + e2e + "the hardening I see fit" (= no-dead-wiring guard + wheel-source-match + architecture doc), via cub.
No new features; nothing data-gated.

## W1 — CI (.github/workflows/ci.yml)
push + PR: base matrix (py 3.11/3.12/3.13, `pip install -e ".[dev]"`, `pytest -q`) + [ml] job (`.[dev,ml]`, full
suite) + global git identity (config user.email/name). Wheel-freshness job: `scripts/make-wheel.sh` then the W3
wheel-source-match test (FAIL if committed wheel stale). README CI badge. Implication: edit overseer/ → rebuild+commit
wheel or CI red (intended).

## W2 — End-to-end integration tests
- tests/test_e2e_learning_loop.py ($CUB_REVIEW_DB→tmp): review-capture → review-grade ×10 → maintain → calibrator
  IDENTITY at 9, ACTIVE (platt/isotonic) at 10 (cli.py maintain ~5522); verify-nudge.sh + session-start.sh fire from
  the REVIEW db (pending + gold/calibrator readiness); finetune-readiness reflects gold.
- tests/test_e2e_oracle_integrity.py: job-create --oracle-files-json freezes oracle (oracle_paths/checksums +
  check_command_text) → worker tamper (modify frozen file / substitute check / edit referenced script / rewrite
  history) → oracle-verify tampered → the gate rejects; advance-target BLOCKS grader-path merge w/o --human-approved,
  ALLOWS with it.

## W3 — No-dead-wiring guard + wheel-source-match
- tests/test_wiring_coherence.py — grep-based assertions that every must-fire wiring exists: hooks.json registers
  SessionStart/UserPromptSubmit/Stop → the right scripts; activity-log.sh calls activity-add + maintain; verify-nudge
  + session-start resolve the REVIEW db (cub review-db-path, not $dir/cub.db) + read pending_audit; orchestrator step
  2d calls oracle-verify --check-command; done/escalate call review-capture; decision-log-add/outcome →
  $(cub review-db-path); build_briefing call-sites (_cmd_briefing + dashboard /inbox) pass review_store; review-grade
  is the sole human-gold writer. Companion to the phantom-flag coherence guard (that catches fake flags; this catches
  dead wiring).
- extend tests/test_bundled_wheel.py: wheel-source-match — extract the wheel's overseer/cli.py (+store.py), assert
  byte-identical to repo source (real staleness gate). This is what W1's freshness job runs.

## W4 — docs/ARCHITECTURE.md
One map: deterministic CLI + store (migrations; three dbs — per-project state.db operational / ~/.cub/review.db
learning / ~/.cub/activity.db watcher) + skills/agents + hooks + integrity guards (oracle freeze/verify, advance-gate,
single-gold, grader-injection) + build cadence (worker→reviewer→critic) + operate-it (key commands, /cub-review,
/cub-goal, maintain, doctor, learning-loop thresholds). Links INSTALL/LEARNING-LOOP/ORACLE-INTEGRITY/CUB-GOAL/
COWORK-QUICKSTART. README link.

## Constraints
In-scope = stability/operability only (no features; nothing data-gated/deferred). Built BY cub. Additive; ~2066 tests
green + new; isolated ($CUB_REVIEW_DB/$CUB_ACTIVITY_DB→tmp, monkeypatch HOME). Rebuild wheel at end. Reuse e2e
patterns (test_cli_db_consolidation/maintain/verify_nudge), make-wheel.sh, the coherence-guard pattern.

## Testing
Per-workstream pytest green; the wiring guard goes red if a canonical call-site is removed (negative test); the
e2e tests prove the real flow composes; CI runs green on a branch push (user-observable).
