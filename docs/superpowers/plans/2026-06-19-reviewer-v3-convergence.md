# Reviewer v3 — Convergence + Reward-Data Program — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Give the `cub` reviewer a convergence judgment (done/improving/stuck) wired into the loop, and a fine-tune-ready dataset engine that accrues labeled "done/quality" judgments — so the reviewer knows when a run is truly done (token/time-optimal) and the data for a future reward-model fine-tune accumulates.

**Architecture:** Extend the deterministic `cub` CLI with a dataset engine (new `dataset_examples` table + `label-add`/`dataset-list`/`dataset-export`/`replay-label`, all pure-local, integrity-enforced); extend the `cub-reviewer` subagent's JSON to include a stop-gate `state`; wire `cub-orchestrator` to act on it + record labels; point `cub-reviewer-intelligence` (practice-problem amplification + eval) at the convergence axis. Builds on the existing cub plugin (Reviewer Intelligence v1/v2).

**Tech Stack:** Python 3.11+ stdlib + existing `overseer` package + pytest; Claude Code plugin (Markdown). Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`; CLI entry `cub` (`overseer.cli:main`).

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-19-reviewer-v3-convergence-and-reward-data.md`.
- **The `cub` CLI stays 100% deterministic** (no Claude/network); reviewer judgments come only from the `cub-reviewer` subagent (Claude Code plan usage). Owns migration **version 3**.
- **Integrity invariant (hard):** synthetic-source examples (`contrast_probe`, `practice_batch`) are ALWAYS `held_out=0`; only `real_run`/`replay` examples that carry a human label may be `held_out=1`. Enforce in the store/CLI layer, not just docs.
- **Ground every new `cub` subcommand against the real `overseer/cli.py` + `overseer/store.py`** before writing skills that call it (the phantom-flag class of bug). Add/extend the CLI-coherence guard test.
- Reviewer `state` ∈ {`done`,`improving`,`stuck`}; orchestrator: done→passed/stop, improving→iterate, stuck→escalate; existing `max_iterations`/ceilings still bound the loop.
- Backward-compat: new table/columns/subcommands are additive; the 99 existing tests stay green. Commit + `git push origin main` after each task.

## File structure
- `overseer/store.py` — MODIFY: migration v3 (`dataset_examples`), add/list/export helpers.
- `overseer/cli.py` — MODIFY: `label-add`, `dataset-list`, `dataset-export`, `replay-label`.
- `cub/agents/cub-reviewer.md` — MODIFY: add `state`/`est_marginal_gain` to the JSON contract.
- `cub/skills/cub-orchestrator/SKILL.md` — MODIFY: consume `state`; record a `real_run` label on stop.
- `cub/skills/cub-reviewer-intelligence/SKILL.md` — MODIFY: practice-batch on the convergence axis + convergence-eval.
- `tests/` — new `test_cli_dataset.py`; extend `test_plugin_structure.py` + `test_plugin_cli_coherence.py`.

---

### Task 1: Dataset engine — `dataset_examples` table + label/dataset CLI

**Files:** Modify `overseer/store.py`, `overseer/cli.py`; Test `tests/test_cli_dataset.py`.

**Interfaces — Produces (pure-local, JSON stdout):**
- Migration v3: `dataset_examples(id TEXT PK, task_context TEXT, artifact TEXT, reviewer_state TEXT, reviewer_confidence REAL, human_label TEXT, quality TEXT, source TEXT, held_out INTEGER NOT NULL DEFAULT 0, created_at REAL)`.
- `Store.add_dataset_example(...)`, `Store.list_dataset_examples(source=None, held_out=None) -> list[dict]`.
- CLI: `label-add --db --id --task-context --artifact --reviewer-state --reviewer-confidence --human-label [--quality] --source` → `{"id","held_out"}`; `dataset-list --db [--source] [--held-out]` → list; `dataset-export --db [--held-out] [--source]` → JSONL to stdout (one example per line); `replay-label --db --job-id --human-label [--quality] [--held-out]` → builds an example from a finished job's latest iteration (task_context=goal, artifact=diff) with `source="replay"`.
- **Integrity rule in `label-add`/`replay-label`:** `held_out` may be 1 only when `source in {"real_run","replay"}` AND `human_label` is non-empty; any other source is forced to 0.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_dataset.py
import json
from overseer.store import Store
from tests.test_cli_core import _run

def test_label_add_real_run_can_be_held_out(tmp_path):
    db = str(tmp_path/"o.db"); Store(db)
    rc, out = _run(["label-add","--db",db,"--id","e1","--task-context","build X","--artifact","diff",
                    "--reviewer-state","done","--reviewer-confidence","0.9","--human-label","done",
                    "--source","real_run","--held-out","1"])
    assert rc == 0 and json.loads(out)["held_out"] == 1

def test_synthetic_source_forced_not_held_out(tmp_path):
    db = str(tmp_path/"o.db"); Store(db)
    rc, out = _run(["label-add","--db",db,"--id","e2","--task-context","t","--artifact","a",
                    "--reviewer-state","improving","--reviewer-confidence","0.5","--human-label","improving",
                    "--source","practice_batch","--held-out","1"])  # asks for held_out but synthetic
    assert json.loads(out)["held_out"] == 0  # forced

def test_dataset_list_and_export(tmp_path):
    db = str(tmp_path/"o.db"); Store(db)
    _run(["label-add","--db",db,"--id","e1","--task-context","t","--artifact","a","--reviewer-state","done",
          "--reviewer-confidence","0.9","--human-label","done","--source","real_run","--held-out","1"])
    _run(["label-add","--db",db,"--id","e2","--task-context","t","--artifact","a","--reviewer-state","done",
          "--reviewer-confidence","0.7","--human-label","improving","--source","practice_batch"])
    rc, out = _run(["dataset-list","--db",db]); assert len(json.loads(out)) == 2
    rc, out = _run(["dataset-list","--db",db,"--held-out","1"]); assert [e["id"] for e in json.loads(out)] == ["e1"]
    rc, out = _run(["dataset-export","--db",db,"--held-out","1"])
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) == 1 and json.loads(lines[0])["id"] == "e1"

def test_dataset_v3_migrated(tmp_path):
    import sqlite3
    db = str(tmp_path/"o.db"); Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(dataset_examples)")}
    assert {"id","reviewer_state","human_label","source","held_out"} <= cols
```

- [ ] **Step 2: Run → FAIL** `.venv/bin/python -m pytest tests/test_cli_dataset.py -q`
- [ ] **Step 3: Implement.** Add `_MIGRATIONS[3] = ["CREATE TABLE IF NOT EXISTS dataset_examples (...)"]` (or add to `_SCHEMA` via the established migration pattern — match how store.py does migrations). Add `add_dataset_example`/`list_dataset_examples`. In `cli.py`, add the four subcommands; enforce the integrity rule:
```python
SYNTHETIC = {"contrast_probe","practice_batch"}
held = 1 if (str(args.held_out)=="1" and args.source not in SYNTHETIC and args.human_label) else 0
```
`dataset-export` prints `json.dumps(ex)` per line. `replay-label` reads `store.get_job`/`latest_iteration` (or get_iterations) for task_context=goal + artifact=diff.

- [ ] **Step 4: Run** `pytest tests/test_cli_dataset.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(reviewer-v3): dataset engine (label/dataset CLI + v3 table + integrity)` & push.

---

### Task 2: `cub-reviewer` convergence output

**Files:** Modify `cub/agents/cub-reviewer.md`; Test extend `tests/test_plugin_structure.py`.

**Interfaces — Produces:** the reviewer's STRICT JSON gains `state` and `est_marginal_gain`:
`{"verdict":"pass"|"fail","state":"done"|"improving"|"stuck","confidence":0..1,"est_marginal_gain":0..1,"applied_principles":[ids],"revision_instructions":"..."}`. Body guidance: `state="done"` when the bar is met AND another iteration won't meaningfully improve it (low `est_marginal_gain`); `improving` when not done but the last iteration made real progress; `stuck` when no progress / repeating. Judge against the declared bar + calibrated stop-gate principles, optimized so it neither gilds nor quits early.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_plugin_structure.py (add)
import pathlib
def test_reviewer_has_convergence_state():
    body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()
    assert '"state"' in body and "done" in body and "improving" in body and "stuck" in body
    assert "est_marginal_gain" in body
```
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** — edit `cub-reviewer.md`: add `state`+`est_marginal_gain` to the output JSON spec + example, and the done/improving/stuck guidance above. Keep the strict-JSON-only contract.
- [ ] **Step 4: Run** `pytest tests/test_plugin_structure.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(reviewer-v3): cub-reviewer emits convergence state` & push.

---

### Task 3: `cub-orchestrator` consumes convergence + records labels

**Files:** Modify `cub/skills/cub-orchestrator/SKILL.md`; Test extend `tests/test_plugin_structure.py` + `tests/test_plugin_cli_coherence.py`.

**Interfaces:** the loop reads the reviewer `state`: `done`→`cub job-set-status passed` + stop; `improving`→iterate (feed `revision_instructions`); `stuck`→`cub job-set-status escalated` + stop. `max_iterations`/ceilings still bound it. On stop, record a `real_run` dataset example via `cub label-add` (task_context=goal, artifact=final diff, reviewer_state=the final state, human_label left for the human to confirm/correct via `/cub-review`, source=`real_run`). All `cub` calls must match the real CLI (grounding).

- [ ] **Step 1: Write the failing test**
```python
# tests/test_plugin_structure.py (add)
import pathlib
def test_orchestrator_uses_convergence_and_labels():
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "state" in body and "improving" in body and "stuck" in body
    assert "cub label-add" in body and "real_run" in body
```
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** — edit the orchestrator skill's loop steps to branch on `state` and to `cub label-add ... --source real_run` on stop. Cross-check every `cub` flag against `overseer/cli.py`.
- [ ] **Step 4: Run** `pytest -q` → green (incl. the coherence guard — extend it to scan the new files for phantom flags if needed).
- [ ] **Step 5: Commit** `feat(reviewer-v3): orchestrator acts on convergence + records real_run labels` & push.

---

### Task 4: `cub-reviewer-intelligence` — practice-batch on the convergence axis + convergence-eval

**Files:** Modify `cub/skills/cub-reviewer-intelligence/SKILL.md`; Test extend `tests/test_plugin_cli_coherence.py`.

**Interfaces:** add two procedures, grounded on the real CLI:
- **Practice-batch (amplification on stop-gate):** when the user gives feedback on a *style* of task, generate a synthetic batch of similar tasks (session reasoning), have `cub-reviewer` autograde each on the `state` axis, surface contested ones, and record each as a dataset example via `cub label-add --source practice_batch` (integrity forces `held_out=0`). This is the "run a synthetic batch to see how the lesson generalizes + regrade" flow.
- **Convergence-eval:** dispatch `cub-reviewer` over the held-out gold (`cub dataset-list --source real_run --held-out 1`, plus replay), collect `[reviewer_state, human_label]` pairs, and `cub score-tally --pairs-json` → agreement %. This is the gate metric for "trustworthy enough" / "fine-tune worth it yet."

- [ ] **Step 1: Write the failing test**
```python
# tests/test_plugin_cli_coherence.py (add)
import pathlib
def test_ri_skill_has_convergence_amplification_and_eval():
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "practice_batch" in body and "cub label-add" in body
    assert "dataset-list" in body and "score-tally" in body and "held-out" in body
```
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** — add the two procedures to the skill (full prose, exact CLI calls). Re-run the existing coherence guard so no phantom flags slip in (every `cub ...` matches `cli.py`).
- [ ] **Step 4: Run** `pytest -q` → green.
- [ ] **Step 5: Commit** `feat(reviewer-v3): practice-batch on convergence axis + convergence-eval` & push.

---

### Task 5: Live verification (Claude Code, on the plan)

**Files:** append to `cub/VERIFICATION.md`.

- [ ] **Step 1:** Run a small task through the orchestrator with the convergence reviewer; confirm `cub-reviewer` returns a `state` (done/improving/stuck) and the loop stops on `done`.
- [ ] **Step 2:** Confirm a `real_run` dataset example was recorded (`cub dataset-list`); add a human label (`cub label-add ... --source real_run --held-out 1` or via `/cub-review`).
- [ ] **Step 3:** Run a 2-item practice-batch on a task-style: generate → `cub-reviewer` autogrades the `state` → record `practice_batch` labels; confirm they're `held_out=0` (integrity).
- [ ] **Step 4:** `convergence-eval`: dispatch `cub-reviewer` over the held-out gold → `cub score-tally` → agreement %.
- [ ] **Step 5:** Record results in `cub/VERIFICATION.md`; commit `docs(reviewer-v3): live verification` & push.

---

## Verification (end-to-end)
Offline: `.venv/bin/python -m pytest -q` green (dataset CLI + integrity + plugin structure + coherence). Live (plan): Task 5 — the reviewer emits convergence states, labels accrue (held-out integrity holds), practice-batch amplifies, convergence-eval reports agreement.

## Self-review notes
- Spec coverage: convergence reviewer (T2) + loop wiring (T3); dataset engine + integrity (T1); practice-problem amplification on stop-gate + convergence-eval (T4); live proof (T5). The fine-tune milestone (#6) is explicitly deferred (not a task).
- Integrity invariant enforced in code (T1) + exercised (T5), not just docs.
- Determinism: all new `cub` subcommands pure-local; reviewer judgments only via the subagent.
- Phantom-flag guard: T3/T4 ground every `cub` call against `cli.py` + extend the coherence test.
