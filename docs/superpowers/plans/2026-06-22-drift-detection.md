# Drift / Off-Track Detection (Regression Backstop) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Steps use `- [ ]`.

**Goal:** A deterministic `cub drift-check` that flags a run whose reviewer confidence is trending down
(regression), wired into the orchestrator to escalate — parallel to `stall-check`.

**Architecture:** Add a pure-local `cub drift-check --db --job-id [--window N] [--min-drop D]` over the
`confidence` of the stored iterations; the orchestrator runs it after each `iter-add` alongside `stall-check`
and escalates on `drifting`. No worker/reviewer changes. No new store schema (reuses `get_iterations`).

**Tech Stack:** Python 3.11+ stdlib + `overseer` + pytest; Claude Code plugin (Markdown skill). Repo
`C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`; CLI entry `cub`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-22-drift-detection-design.md`.
- `cub drift-check` is **pure-local** (no Claude/network) — reads `store.get_iterations(job_id)`.
- **Drift logic (exact):** last `window` (default 3) iterations' `confidence`, skipping `None`:
  - fewer than 2 valid values → `drifting=false`.
  - else if `max(values) - values[-1] >= min_drop` (default 0.15) → `drifting=true`, reason
    `"confidence regressed {max:.2f}→{latest:.2f} (drop {d:.2f} >= {min_drop})"`.
  - else if the values are strictly decreasing (each < the previous) → `drifting=true`, reason
    `"confidence strictly declining over last {k} iterations"`.
  - else → `drifting=false`.
- Orchestrator escalates on `drifting`; records the escalation label `--graded-by reviewer --audit-status
  pending_audit` (consistent with the PSG escalation paths). Ceilings remain the outer bound.
- Ground every `cub` flag against the real `overseer/cli.py`; coherence guard must pass (no phantom flags).
- Additive; existing 200 tests stay green. Commit + `git push origin main` after each task.

## File structure
- `overseer/cli.py` — add `drift-check` subcommand.
- `cub/skills/cub-orchestrator/SKILL.md` — drift gate beside the stall gate.
- Tests: new `tests/test_cli_drift.py`; extend `tests/test_plugin_structure.py`.

---

### Task 1: `cub drift-check` CLI
**Files:** Modify `overseer/cli.py`; Test `tests/test_cli_drift.py`.
**Interfaces — Produces:** `cub drift-check --db <db> --job-id <id> [--window N(=3)] [--min-drop D(=0.15)]`
→ JSON `{"drifting": bool, "reason": str}`, computed from `store.get_iterations(job_id)` per Global
Constraints. Pure-local.

- [ ] **Step 1: Write the failing test** (`tests/test_cli_drift.py`): seed jobs (Store + `add_iteration`
  with varying `confidence`) and assert via `cub drift-check --json` / stdout:
  - declining `[0.9,0.7,0.5]` → drifting true, "regress" in reason.
  - rising `[0.5,0.7,0.9]` → drifting false.
  - flat `[0.8,0.8,0.8]` → drifting false.
  - single iter `[0.8]` → drifting false.
  - small dip not strictly-decreasing within tolerance `[0.9,0.95,0.85]` (max 0.95, latest 0.85, drop 0.10 <
    0.15; not strictly decreasing) → drifting false.
  - strictly-decreasing but small `[0.90,0.86,0.83]` (drop 0.07 < 0.15 but strictly decreasing) → drifting true.
  - custom `--min-drop 0.05` on `[0.9,0.82]` → drifting true.
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the `drift-check` subcommand (argparse `--db --job-id --window(type=int,default=3)
  --min-drop(type=float,default=0.15)`). Logic per Global Constraints; collect
  `vals=[it.get("confidence") for it in iters[-window:] if it.get("confidence") is not None]`; `_p({"drifting":
  ..., "reason": ...})`. Confirm `get_iterations` ordered by `n` with a `confidence` key.
- [ ] **Step 4: Run** `pytest tests/test_cli_drift.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(cub): drift-check subcommand (confidence-regression backstop)` & push.

---

### Task 2: Orchestrator drift gate
**Files:** Modify `cub/skills/cub-orchestrator/SKILL.md`; Test extend `tests/test_plugin_structure.py`.
**Interfaces:** after `cub iter-add` and the existing `cub stall-check` gate, run `cub drift-check --db <db>
--job-id <id>`; if `drifting` → `cub job-set-status escalated` + record the escalation label (`--graded-by
reviewer --audit-status pending_audit`) + STOP, with the drift reason. Place beside the stall gate (both are
deterministic backstops ahead of acting on a non-terminal reviewer state).

- [ ] **Step 1: Write the failing test** (`tests/test_plugin_structure.py`): assert the orchestrator skill
  contains `cub drift-check` and that drift escalates (`"drift" in body.lower()` and an escalation near it).
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** — add the drift gate next to the stall gate; the escalation block mirrors the
  stall escalation (job-set-status escalated + the PSG label-add with `--graded-by reviewer --audit-status
  pending_audit`). Note in the Invariants that drift-check (confidence regression) is a deterministic backstop
  alongside stall-check. Cross-check every flag vs `overseer/cli.py`.
- [ ] **Step 4: Run** `pytest -q` → green (incl. coherence guard).
- [ ] **Step 5: Commit** `feat(cub): orchestrator escalates on confidence drift` & push.

---

### Task 3: Live verification
**Files:** append to `cub/VERIFICATION.md`.
- [ ] Seed a job with falling confidences (`0.9 → 0.7 → 0.5`) → `cub drift-check` `{drifting:true,...}`;
  a rising job (`0.5 → 0.7 → 0.9`) → `{drifting:false}`; a strictly-declining-but-small case → drifting true.
  Record results; commit `docs(cub): drift-detection live verification` & push.

---

## Verification (end-to-end)
Offline: `.venv/bin/python -m pytest -q` green (drift-check cases + plugin structure + coherence). Live:
Task 3 — `cub drift-check` flags regressing runs and clears rising/flat ones; the orchestrator gate escalates
on drift alongside stall.

## Self-review notes
- Distinct from stall-check (no-change) and the reviewer's local judgment; deterministic regression backstop.
- Reuses stored iteration confidences; no new schema; no worker/reviewer changes.
- Escalation label consistent with PSG (`--graded-by reviewer --audit-status pending_audit`).
- Phantom-flag guard: T2 cites only real flags; coherence test covers the edited skill.
