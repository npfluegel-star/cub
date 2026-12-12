# Critic Operationalization (Phase D) — Implementation Plan

> REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Steps use `- [ ]`.

**Goal:** Run the adversarial critic by default on high-stakes work, let sustained catches teach the reviewer,
and track the critic's calibration — all built on a shared human **adjudication** of each divergence.

**Architecture:** Add an `outcome`/`lesson` adjudication to the `crosscheck` row (the human decides each
divergence with evidence); then (D-gate) the orchestrator runs cub-critic at the done-candidate for high-stakes
tasks and iterates/escalates on a sustained objection; (D-learn) `/cub-learn` distills `critic_right`
adjudications into reviewer principles; (D-metrics) `cub metrics` reports the critic's precision/value rates.
Spec: docs/superpowers/specs/2026-06-22-critic-operationalization-design.md.

## Global constraints
- All `cub` subcommands pure-local. Adjudication is **human** (evidence-based); the critic is never auto-trusted;
  only human `critic_right` adjudications feed reviewer principles. Owns migration v9.
- Critic gate is **bounded**: done-candidate only, max_iterations cap (cost control).
- Additive/backward-compat; existing 253 tests stay green. No phantom flags (coherence guard). Commit + push per task.
- Reuse: cub-critic + crosscheck table + crosscheck-record/list (Phase B); orchestrator revision-iteration loop;
  /cub-learn feedback→principle→probe + feedback-add/principles; metrics panel patterns.

---

### T1 — Crosscheck adjudication: store + CLI [overseer/store.py (v9), overseer/cli.py; tests/test_cli_crosscheck.py]
- `_MIGRATIONS[9]`: `ALTER TABLE crosscheck ADD COLUMN outcome TEXT`; `ALTER TABLE crosscheck ADD COLUMN lesson TEXT`.
- `store.adjudicate_crosscheck(id, outcome, lesson=None)` (UPDATE the row); extend `list_crosscheck` with an
  optional `unadjudicated_only=False` filter (rows where outcome IS NULL) and an `outcome=None` filter.
- `cub crosscheck-adjudicate --db --id --outcome <critic_right|original_right|productive> [--lesson <str>]` →
  validates outcome ∈ the 3 values (else rc=1 + error), updates, returns `{id, outcome}`.
- `cub crosscheck-list` gains `--unadjudicated` (store_true) + `--outcome <v>` passthrough.
- Tests: adjudicate sets outcome/lesson; invalid outcome → rc=1; list --unadjudicated returns only outcome-null;
  list --outcome critic_right filters.

### T2 — /cub-review surfaces divergences for adjudication [cub/skills/cub-reviewer-intelligence/SKILL.md; tests]
- Add to the /cub-review queue: `cub crosscheck-list --db <db> --unadjudicated` → present each divergence
  (reviewer vs critic verdict + divergence_note) and ask the human to adjudicate WITH EVIDENCE:
  `cub crosscheck-adjudicate --db <db> --id <id> --outcome <critic_right|original_right|productive> [--lesson "..."]`.
  Explain the three outcomes (critic_right = reviewer rubber-stamped a real error; original_right = critic wrong;
  productive = objection didn't hold but forced a real improvement). Note critic_right feeds /cub-learn.
- Structural + coherence tests (real flags only).

### T3 — Critic as default loop gate [cub/skills/cub-orchestrator/SKILL.md, cub/skills/cub-do/SKILL.md; tests]
- Orchestrator inputs gain `high_stakes` (bool). When the reviewer's `state=="done"` AND `high_stakes`: before
  setting status passed, dispatch **cub-critic** on the final diff+goal (fresh context). Parse its JSON.
  - critic `verdict=="pass"` → proceed to pass (record the agreeing crosscheck via `cub crosscheck-record`).
  - critic `verdict=="fail"` → record the diverging crosscheck (`crosscheck-record` with `--divergence-note` =
    the objection); if iterations remain, feed the objection as revision_instructions and CONTINUE the loop
    (another worker pass); if at the budget → `cub job-set-status escalated` + surface the objection (don't
    silently pass).
- cub-do/cub-intake: set `high_stakes` ON by default for tasks with **no natural check** (research/analytical;
  the evidence-check path) and allow an explicit `--high-stakes`; pass it to the orchestrator. Document the gate.
- Ground all flags vs cli.py. Coherence guard. Structural tests (orchestrator runs cub-critic at done when
  high_stakes; fail→iterate/escalate; cub-do defaults high_stakes for no-check tasks).

### T4 — /cub-learn: critic_right → reviewer principles [cub/skills/cub-reviewer-intelligence/SKILL.md; tests]
- `/cub-learn` gains a step: pull `cub crosscheck-list --db <db> --outcome critic_right`; for each, treat the
  `lesson`/divergence_note as human feedback → `cub feedback-add` → distill into a principle (the existing
  feedback→principle→synthetic-probe validation flow). These are reviewer-miscalibration lessons; the reviewer
  applies the resulting principles so it stops rubber-stamping those failure modes.
- Structural + coherence tests.

### T5 — cub metrics critic panel [overseer/cli.py metrics handler; tests/test_cli_metrics.py]
- Add a `critic` block (json + text): `total` crosschecks, `diverged` (agree=0), `adjudicated`, `pending`
  (diverged & outcome null), outcome counts {critic_right, original_right, productive}, `precision` =
  critic_right/adjudicated, `value_rate` = (critic_right+productive)/adjudicated (guard /0 → null). Reuse
  `store.list_crosscheck()`. Tests assert the fields + rates on seeded data + the empty/no-adjudication case.

### T6 — Live verification [append cub/VERIFICATION.md]
- Seed crosscheck rows (some diverged), adjudicate (critic_right + productive + original_right); show
  crosscheck-list --unadjudicated shrinks; metrics critic panel shows precision/value_rate; (compose-note) the
  orchestrator gate would run cub-critic at done for a high_stakes task and iterate/escalate on a fail. Record.

---

## Verification (end-to-end)
Offline: `.venv/bin/python -m pytest -q` green — v9 adjudication + invalid-outcome guard; metrics critic
precision/value-rate (incl. /0); skills coherence. Live: T6 — adjudication flow + metrics critic panel; the
gate runs the critic at done for high-stakes work. NET: the critic runs by default on the work that needs it,
its sustained catches harden the reviewer, and its own calibration is tracked — the critic stays an
evidence-adjudicated forcing function, never a new oracle.
