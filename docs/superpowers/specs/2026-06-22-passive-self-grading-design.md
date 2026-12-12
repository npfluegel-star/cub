# Passive Self-Grading — Earned Ramp-Down (Design)

## Context
The user wants CUB's loop to run autonomously and **only pull a human in on exceptions + a shrinking audit sample** — not to rubber-stamp every success. The reviewer already auto-grades each iteration and the loop already auto-accepts a confident `done` without asking. What's missing is the **calibration discipline that makes auto-accept *safe***: a reviewer grading itself is circular, so a confidently-wrong reviewer would rot silently. The fix (user-chosen "earned ramp-down"): record auto-accepts as *provisional self-grades*, surface ONLY exceptions plus a **random audit sample whose rate shrinks as the human-vs-reviewer agreement % climbs**, and a **drift trip-wire** that raises the rate if agreement falls. Builds on RI + the dataset/convergence-eval. Part of the working-stability/autonomous focus.

## Core principle
Human input on a success is *calibration data*, not praise — it's the only thing that proves the reviewer's confidence is trustworthy. So we never drop it to zero; we drop it to a small, **agreement-driven, self-shrinking sample**. You *earn* lower involvement by proving (via the agreement %) that the reviewer's confident judgments match yours.

## Components

### 1. Self-grade vs human-grade (dataset distinction + integrity)
Migration **v6**: add `dataset_examples.graded_by TEXT` (`"reviewer"` = provisional self-grade | `"human"` = confirmed) and `audit_status TEXT` (`"self_accepted"` | `"pending_audit"` | `"human_confirmed"`).
- On a confident auto-accept, the orchestrator records the example with the **reviewer's own judgment** as a provisional label, `graded_by="reviewer"`.
- **INTEGRITY (hard, preserved):** only `graded_by="human"` real_run/replay examples may be `held_out=1` and may enter the **agreement/gold** computation. Self-grades (`graded_by="reviewer"`) and synthetic sources are forced `held_out=0` and excluded from the metric. The agreement % stays a true human-vs-reviewer measure.

### 2. Stored calibration number
A single calibration record (in the store): `agreement` (float|None), `n_gold` (int), `prev_agreement` (float|None), `updated_at`. `cub set-agreement --value <a> --n <n>` (written by convergence-eval after it computes the agreement) and `cub get-agreement` (read). Pure-local.

### 3. `cub audit-decide` (the ramp + the draw)
`cub audit-decide --db [--json]` → `{"rate": p, "audit": bool, "reason": str}`, where the **rate ramps DOWN as agreement climbs** (deterministic from the stored calibration):
- `agreement is None` or `n_gold < 5` → `p = 1/3` (bootstrap: build gold first).
- `agreement < 0.70` → `p = 1/3` (reviewer not yet trustworthy → verify more).
- `0.70 ≤ agreement < 0.85` → `p = 1/8`.
- `agreement ≥ 0.85` → `p = 1/20`.
- **Drift bump:** if `prev_agreement` exists and `agreement` dropped by ≥ 0.1 → bump `p` up one tier (verify more after a regression).
`audit` = a random Bernoulli draw at rate `p` (sampling, pure-local). `--rate-only` returns `p` without drawing (for tests/inspection).

### 4. Orchestrator: self-grade + audit gate (on confident accept)
When the loop stops on a confident `done` with no alarm: record the self-grade (`graded_by=reviewer`), then `cub audit-decide` — if `audit` → set `audit_status="pending_audit"` (surfaces to the human); else `"self_accepted"` (silent). Exceptions (low-confidence, escalation/stall/check_unverified) ALWAYS surface regardless of the audit draw.

### 5. `/cub-review`: exception + audit queue (not every success)
The human queue shows ONLY: low-confidence iterations (`needs_review`), escalations, and `audit_status="pending_audit"` examples. Clean self-accepts never appear. When the human grades a surfaced/audited item, set `graded_by="human"`, `audit_status="human_confirmed"`, `held_out=1` (now gold-eligible) with the human's verdict.

### 6. convergence-eval: refresh agreement + drift alert
After the reviewer re-judges the held-out **human** gold → `cub score-tally` → `cub set-agreement`. If agreement dropped ≥ 0.1 vs prev → emit a **drift alert** ("reviewer may be miscalibrated — audit rate raised; review recent accepts"). The audit rate auto-rises because `audit-decide` keys off the lower agreement.

### 7. `cub metrics`: surface the loop's autonomy state
Add to the report: current agreement % + `n_gold`, current audit rate `p`, counts of `self_accepted` vs `human_confirmed` vs `pending_audit`, and a drift flag. So one glance shows "how autonomous is it running + is it still trustworthy."

## Data flow
confident `done` → self-grade (`graded_by=reviewer`) → `audit-decide` (rate from stored agreement) → `pending_audit` (surface) or `self_accepted` (silent). Human grades exceptions + audits → `graded_by=human` → gold. convergence-eval recomputes agreement → `set-agreement` → next `audit-decide` shrinks (or, on drift, grows) the rate. Loop tightens itself.

## Error handling & integrity
- No gold / no agreement yet → bootstrap rate (1/3) — never fully blind early.
- Only `graded_by=human` enters gold/agreement — self-grades can never inflate the metric (the circularity guard).
- `audit-decide` is pure-local (random sampling ok; `--rate-only` deterministic for tests).
- Drift bump ensures a regression *raises* oversight automatically (the "something went massively wrong with the reviewer" detector).

## Testing
- Migration v6 columns; `graded_by`/`audit_status` round-trip; held-out forced 0 for `graded_by=reviewer` (integrity).
- `cub audit-decide --rate-only`: the exact ramp (None/n<5→1/3; <0.7→1/3; 0.7–0.85→1/8; ≥0.85→1/20; drift bump). Draw at p=1→audit true.
- `set-agreement`/`get-agreement` round-trip incl. prev_agreement carry.
- convergence-eval (skill) writes set-agreement + drift alert (structural).
- `/cub-review` + orchestrator skills: exception+audit-only queue, self-grade on accept, human-grade flips graded_by (structural + coherence guard).
- `cub metrics` shows agreement/rate/audit-status counts.
- Live: a confident accept records a self-grade + an audit decision; a graded audit becomes gold; metrics reflects it.

## Out of scope
Auto-*correcting* the reviewer from drift (we raise oversight, human re-teaches) · changing the reviewer's judgment logic · ops/cloud. The actual reward-model fine-tune remains its own gated milestone.
