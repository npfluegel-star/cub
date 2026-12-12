# Stall Detection — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A deterministic `cub stall-check` that flags an alive-but-not-progressing run (identical or empty diffs), wired into the orchestrator to escalate immediately — even when the reviewer says `improving`.

**Architecture:** Add a pure-local `cub stall-check --db --job-id [--window N]` over the iteration rows already stored; the `cub-orchestrator` calls it after each `iter-add` and escalates on `stalled`. No changes to the worker/reviewer. No new store schema (reuses `get_iterations`).

**Tech Stack:** Python 3.11+ stdlib + existing `overseer` package + pytest; Claude Code plugin (Markdown skill). Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`; CLI entry `cub`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-19-stall-detection-design.md`.
- `cub stall-check` is **pure-local** (no Claude/network) — reads `store.get_iterations(job_id)`.
- **Stall logic (exact):** given iterations ordered by `n`, `window` default 2:
  - no iterations → `stalled=false`.
  - latest diff is empty/blank → `stalled=true`, reason `"empty diff (worker made no changes)"` (applies regardless of window — an empty latest diff is a stall even at iteration 0).
  - else if `len(iters) >= window` and the last `window` diffs are all identical → `stalled=true`, reason `"no diff change across last {window} iterations"`.
  - else → `stalled=false`.
- Orchestrator escalates on `stalled` **even if reviewer state is `improving`** (deterministic overrides judgment). Ceilings remain the outer bound.
- Ground every `cub` call in the skill against the real `overseer/cli.py`; coherence guard must pass (no phantom flags).
- Backward-compat: additive (1 subcommand + skill wiring); existing 122 tests stay green. Commit + `git push origin main` after each task.

## File structure
- `overseer/cli.py` — MODIFY: add `stall-check` subcommand.
- `cub/skills/cub-orchestrator/SKILL.md` — MODIFY: post-iteration stall gate.
- Tests: new `tests/test_cli_stall.py`; extend `tests/test_plugin_structure.py`.

---

### Task 1: `cub stall-check` CLI

**Files:** Modify `overseer/cli.py`; Test `tests/test_cli_stall.py`.

**Interfaces — Produces:** `cub stall-check --db <db> --job-id <id> [--window N]` → JSON `{"stalled": bool, "reason": str}`, computed from `store.get_iterations(job_id)` per the exact logic in Global Constraints. Pure-local.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_stall.py
import json
from overseer.store import Store
from tests.test_cli_core import _run

def _job_with_iters(tmp_path, diffs):
    db = str(tmp_path/"o.db"); s = Store(db)
    s.create_job("j1","b.yaml","g","/wt","br","sha",10)
    for i, d in enumerate(diffs):
        s.add_iteration("j1", i, "rep", "fail", "x", f"sha{i}", confidence=0.5, diff=d)
    return db

def test_progressing_not_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a", "+a\n+b", "+a\n+b\n+c"])
    rc, out = _run(["stall-check","--db",db,"--job-id","j1"]); assert json.loads(out)["stalled"] is False

def test_identical_diffs_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a\n+b", "+a\n+b"])
    d = json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])
    assert d["stalled"] is True and "no diff change" in d["reason"]

def test_empty_latest_diff_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a", ""])
    d = json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])
    assert d["stalled"] is True and "empty diff" in d["reason"]

def test_single_iter_not_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a"])
    assert json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])["stalled"] is False

def test_no_iters_not_stalled(tmp_path):
    db = str(tmp_path/"o.db"); s = Store(db); s.create_job("j1","b.yaml","g","/wt","br","sha",10)
    assert json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])["stalled"] is False

def test_window_3(tmp_path):
    db = _job_with_iters(tmp_path, ["+a\n+b","+a\n+b","+a\n+b"])
    assert json.loads(_run(["stall-check","--db",db,"--job-id","j1","--window","3"])[1])["stalled"] is True
```

- [ ] **Step 2: Run → FAIL** `.venv/bin/python -m pytest tests/test_cli_stall.py -q`
- [ ] **Step 3: Implement** the `stall-check` subcommand (argparse `--db --job-id --window`, window `type=int default=2`). Logic:
```python
iters = store.get_iterations(args.job_id)
def _stall(iters, window):
    if not iters: return (False, "")
    latest = (iters[-1].get("diff") or "").strip()
    if latest == "": return (True, "empty diff (worker made no changes)")
    if len(iters) >= window:
        last = [ (it.get("diff") or "") for it in iters[-window:] ]
        if all(d == last[0] for d in last): return (True, f"no diff change across last {window} iterations")
    return (False, "")
stalled, reason = _stall(iters, args.window)
_p({"stalled": stalled, "reason": reason})
```
(Confirm `get_iterations` returns rows ordered by `n` with a `diff` key; adapt if the key differs.)

- [ ] **Step 4: Run** `pytest tests/test_cli_stall.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(cub): stall-check subcommand` & push.

---

### Task 2: Orchestrator post-iteration stall gate

**Files:** Modify `cub/skills/cub-orchestrator/SKILL.md`; Test extend `tests/test_plugin_structure.py`.

**Interfaces:** after each `cub iter-add`, the loop runs `cub stall-check --db <db> --job-id <id>`; if `stalled` → `cub job-set-status escalated` + STOP (record the reason), **before** acting on the reviewer `state` (so a `stalled` run escalates even when `state="improving"`). This supersedes the prior ad-hoc "identical commit_sha + prior fail" escalation. The existing `cub label-add --source real_run` on stop still fires.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_plugin_structure.py (add)
import pathlib
def test_orchestrator_has_stall_gate():
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "cub stall-check" in body
    # escalates on stall even when improving:
    assert "stall" in body.lower() and "escalated" in body
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** — edit the orchestrator loop: after `cub iter-add`, insert the `cub stall-check` gate (escalate+stop+label on `stalled`, ahead of the `state` branch). Note in the Invariants that the deterministic stall-check overrides a reviewer `improving`. Replace the old identical-commit_sha ad-hoc escalation with this principled gate (or keep it as a redundant fallback — but ensure no contradiction). Cross-check every `cub` flag against `overseer/cli.py`.
- [ ] **Step 4: Run** `pytest -q` → green (incl. coherence guard).
- [ ] **Step 5: Commit** `feat(cub): orchestrator escalates on deterministic stall` & push.

---

### Task 3: Live verification

**Files:** append to `cub/VERIFICATION.md`.

- [ ] **Step 1:** Seed a job (real Store) with two iterations whose diffs are identical (or an empty latest diff); `cub stall-check` → `{stalled:true,...}`.
- [ ] **Step 2:** Seed a progressing job (changing diffs) → `cub stall-check` → `{stalled:false}`.
- [ ] **Step 3:** (Composition note) Confirm the orchestrator skill's gate would escalate on the stalled case even with a reviewer `state=improving` — by reading the skill flow (the deterministic check precedes the state branch). Record both CLI results.
- [ ] **Step 4:** Record in `cub/VERIFICATION.md`; commit `docs(cub): stall-detection live verification` & push.

---

## Verification (end-to-end)
Offline: `.venv/bin/python -m pytest -q` green (stall-check logic across the 6 cases + plugin structure + coherence). Live: Task 3 — `cub stall-check` flags identical/empty-diff runs and clears progressing ones; the orchestrator gate escalates on stall ahead of the reviewer state.

## Self-review notes
- Spec coverage: deterministic `stall-check` with the exact empty/identical logic (T1); orchestrator gate that overrides `improving` (T2); live proof (T3).
- Reuses stored iteration diffs; no new schema; no worker/reviewer changes.
- Phantom-flag guard: T2 cites only real `cub` flags; coherence test auto-covers the edited skill.
- Empty-latest-diff flags regardless of window (catches the iteration-0 "worker did nothing" case); identical-across-N needs `window` iters (no young-run false positives).
