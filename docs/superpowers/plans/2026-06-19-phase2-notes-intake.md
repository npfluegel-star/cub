# Phase 2 Notes-Intake Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** `overseer intake --notes <file|-> --target <repo>` turns raw notes into an ordered set of self-verified briefs and runs them unattended.

**Architecture:** A new `overseer/intake.py` pipeline — decompose notes → topologically order → synthesize each acceptance check and validate it with the **baseline guard** (the check must FAIL on the unbuilt repo) → run tasks sequentially via the existing `run_job`, fast-forwarding the target repo after each pass so later tasks build on earlier work; a failed task halts its dependents. Jobs of one intake share a `batch_id`.

**Tech Stack:** Python 3.11+, stdlib (`subprocess`, `json`, `tempfile`, `uuid`, `dataclasses`), existing `overseer` package (`Store`, `run_job`, `Brief`, `ClaudeBackend`), pytest. Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-19-phase2-notes-intake-design.md`. Owns migration **version 2** (`jobs.batch_id`).
- **Baseline guard is mandatory:** a synthesized check must exit non-zero on the unbuilt repo. Pass-on-baseline → regenerate once → still passing → mark `check_unverified` and DO NOT run that task (escalate it, halt its dependents).
- No human approval gate (user chose unattended); safety = baseline guard + existing objective/RI gates + dependency-halt + `--dry-run`.
- Subscription only; all model calls via `ClaudeBackend` (`backend.run_oneshot`); tests inject a fake backend (no network). `assert_subscription_auth()` on the `intake` CLI branch.
- Backward compatibility: `batch_id` column + all new params are optional/defaulted → existing 110 tests stay green. Run the full suite each task.
- `run_intake` must call its collaborators via **module-level names** (`decompose_notes`, `synthesize_check`, `baseline_fails`, `_materialize`, `_advance_target`, `run_job`) so tests can monkeypatch each.
- Commit after each task + `git push origin main`.

## Shared shapes (intake.py)
```python
@dataclass
class TaskSpec:
    id: str
    title: str
    goal: str
    constraints: list[str]
    depends_on: list[str]

@dataclass
class CheckPlan:
    check_command: str
    test_files: dict[str, str]   # repo-relative path -> file contents
```

## File structure
- `overseer/store.py` — MODIFY: migration v2 (`batch_id`), `create_job(batch_id=None)`, `list_jobs_by_batch`.
- `overseer/orchestrator.py` — MODIFY: `run_job(batch_id=None)` threaded to `create_job`.
- `overseer/intake.py` — NEW: dataclasses, `decompose_notes`, `order_tasks`, `synthesize_check`, `baseline_fails`, `_materialize`, `_advance_target`, `run_intake`, `_parse_json`.
- `overseer/cli.py` — MODIFY: `intake` subcommand.

---

### Task 1: Migration v2 (`batch_id`) + create_job/run_job threading + list_jobs_by_batch

**Files:** Modify `overseer/store.py`, `overseer/orchestrator.py`; Test `tests/test_store_batch.py`.

**Interfaces:**
- `_MIGRATIONS[2] = ["ALTER TABLE jobs ADD COLUMN batch_id TEXT"]`.
- `create_job(self, job_id, brief_path, goal, worktree_path, branch, base_sha, max_iterations, batch_id=None)` — persists `batch_id`.
- `list_jobs_by_batch(self, batch_id) -> list[dict]` — jobs with that `batch_id`, `ORDER BY created_at`.
- `run_job(..., backend=None, batch_id=None)` — passes `batch_id` to `create_job`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_store_batch.py
from overseer.store import Store


def test_create_job_with_batch_and_list(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b_abc")
    s.create_job("j2", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b_abc")
    s.create_job("j3", "b.yaml", "g", "/wt", "br", "sha", 5)  # no batch
    assert s.get_job("j1")["batch_id"] == "b_abc"
    assert s.get_job("j3")["batch_id"] is None
    assert [j["job_id"] for j in s.list_jobs_by_batch("b_abc")] == ["j1", "j2"]


def test_batch_id_column_migrated(tmp_path):
    import sqlite3
    db = str(tmp_path / "o.db"); Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
    assert "batch_id" in cols
```

- [ ] **Step 2: Run** → FAIL. `pytest tests/test_store_batch.py -q`
- [ ] **Step 3: Implement** — add `2: ["ALTER TABLE jobs ADD COLUMN batch_id TEXT"]` to `_MIGRATIONS`. Update `create_job` signature with trailing `batch_id=None` and add `batch_id` to the INSERT column list + values. Add:
```python
def list_jobs_by_batch(self, batch_id):
    with self._connect() as conn:
        rows = conn.execute("SELECT * FROM jobs WHERE batch_id=? ORDER BY created_at", (batch_id,)).fetchall()
    return [dict(r) for r in rows]
```
In `orchestrator.py` `run_job`, add trailing `batch_id=None` and pass it: `store.create_job(job_id, brief_path, brief.goal, worktree_path, branch, base_sha, brief.max_iterations, batch_id=batch_id)`.

- [ ] **Step 4: Run** `pytest tests/test_store_batch.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(intake): batch_id migration v2 + create_job/run_job threading` & push.

---

### Task 2: `decompose_notes` + dataclasses + `_parse_json`

**Files:** Create `overseer/intake.py`; Test `tests/test_intake_decompose.py`.

**Interfaces:**
- `TaskSpec`, `CheckPlan` dataclasses (above).
- `_parse_json(text) -> object` — tolerant: strips ```json fences / leading prose, returns the first JSON array/object via `json.loads`, else raises `ValueError`.
- `decompose_notes(notes, target_dir, backend) -> list[TaskSpec]` — calls `backend.run_oneshot(prompt)`, parses a JSON array of `{id,title,goal,constraints,depends_on}`; raises `ValueError` on malformed or empty.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_intake_decompose.py
import json, pytest
from overseer.intake import decompose_notes, TaskSpec


class FakeBackend:
    def __init__(self, text): self._t = text
    def run_oneshot(self, prompt): return self._t


def test_decompose_parses_tasks():
    payload = json.dumps([
        {"id": "t1", "title": "lib", "goal": "build lib", "constraints": ["stdlib only"], "depends_on": []},
        {"id": "t2", "title": "cli", "goal": "build cli", "constraints": [], "depends_on": ["t1"]},
    ])
    tasks = decompose_notes("notes...", "/repo", FakeBackend(payload))
    assert [t.id for t in tasks] == ["t1", "t2"]
    assert isinstance(tasks[0], TaskSpec) and tasks[1].depends_on == ["t1"]


def test_decompose_tolerates_code_fence():
    payload = "```json\n[{\"id\":\"t1\",\"title\":\"x\",\"goal\":\"g\",\"constraints\":[],\"depends_on\":[]}]\n```"
    assert len(decompose_notes("n", "/repo", FakeBackend(payload))) == 1


def test_decompose_malformed_raises():
    with pytest.raises(ValueError):
        decompose_notes("n", "/repo", FakeBackend("not json at all"))


def test_decompose_empty_raises():
    with pytest.raises(ValueError):
        decompose_notes("n", "/repo", FakeBackend("[]"))
```

- [ ] **Step 2: Run** → FAIL (module missing).
- [ ] **Step 3: Implement**

```python
# overseer/intake.py
import json, re, subprocess, tempfile, uuid, os, shutil
from dataclasses import dataclass, field
from .orchestrator import run_job
from .brief import Brief

@dataclass
class TaskSpec:
    id: str
    title: str
    goal: str
    constraints: list
    depends_on: list

@dataclass
class CheckPlan:
    check_command: str
    test_files: dict

def _parse_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text); text = re.sub(r"\n?```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"(\[.*\]|\{.*\})", text, re.DOTALL)
        if not m:
            raise ValueError(f"no JSON found in model output: {text[:200]}")
        return json.loads(m.group(1))

_DECOMPOSE_PROMPT = """You are decomposing a software request into an ORDERED list of small, independently-checkable build tasks.
Notes / goal:
---
{notes}
---
Target repo: {target_dir}
Return ONLY a JSON array. Each element: {{"id": "t1", "title": "...", "goal": "<precise, self-contained goal>", "constraints": ["..."], "depends_on": ["<ids of tasks that must finish first>"]}}.
Keep tasks small and verifiable. Use depends_on for real ordering only."""

def decompose_notes(notes, target_dir, backend):
    raw = backend.run_oneshot(_DECOMPOSE_PROMPT.format(notes=notes, target_dir=target_dir))
    data = _parse_json(raw)
    if not isinstance(data, list) or not data:
        raise ValueError("decomposition must be a non-empty JSON array")
    tasks = []
    for d in data:
        tasks.append(TaskSpec(id=d["id"], title=d.get("title", d["id"]), goal=d["goal"],
                              constraints=list(d.get("constraints", [])), depends_on=list(d.get("depends_on", []))))
    return tasks
```

- [ ] **Step 4: Run** `pytest tests/test_intake_decompose.py -q` → green.
- [ ] **Step 5: Commit** `feat(intake): decompose_notes + dataclasses + json parsing` & push.

---

### Task 3: `order_tasks` (topological)

**Files:** Modify `overseer/intake.py`; Test `tests/test_intake_order.py`.

**Interfaces:** `order_tasks(tasks: list[TaskSpec]) -> list[TaskSpec]` — Kahn topological sort; raises `ValueError` on a cycle or an unknown `depends_on` id. Stable: among ready nodes, preserve input order.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_intake_order.py
import pytest
from overseer.intake import order_tasks, TaskSpec

def T(i, deps): return TaskSpec(i, i, "g", [], deps)

def test_linear_order():
    out = order_tasks([T("b", ["a"]), T("a", []), T("c", ["b"])])
    assert [t.id for t in out] == ["a", "b", "c"]

def test_diamond_valid_order():
    out = [t.id for t in order_tasks([T("a", []), T("b", ["a"]), T("c", ["a"]), T("d", ["b", "c"])])]
    assert out.index("a") < out.index("b") < out.index("d")
    assert out.index("c") < out.index("d")

def test_cycle_raises():
    with pytest.raises(ValueError):
        order_tasks([T("a", ["b"]), T("b", ["a"])])

def test_unknown_dep_raises():
    with pytest.raises(ValueError):
        order_tasks([T("a", ["nope"])])
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement**

```python
def order_tasks(tasks):
    by_id = {t.id: t for t in tasks}
    for t in tasks:
        for d in t.depends_on:
            if d not in by_id:
                raise ValueError(f"task {t.id} depends on unknown task {d}")
    indeg = {t.id: len(t.depends_on) for t in tasks}
    ordered, ready = [], [t for t in tasks if indeg[t.id] == 0]
    while ready:
        n = ready.pop(0); ordered.append(n)
        for t in tasks:
            if n.id in t.depends_on:
                indeg[t.id] -= 1
                if indeg[t.id] == 0:
                    ready.append(t)
    if len(ordered) != len(tasks):
        raise ValueError("dependency cycle detected")
    return ordered
```

- [ ] **Step 4: Run** `pytest tests/test_intake_order.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(intake): topological order_tasks` & push.

---

### Task 4: `synthesize_check` + `baseline_fails` (the baseline guard)

**Files:** Modify `overseer/intake.py`; Test `tests/test_intake_check.py`.

**Interfaces:**
- `synthesize_check(task, target_dir, backend) -> CheckPlan` — `run_oneshot` returns JSON `{"check_command": "...", "test_files": {"path": "contents"}}`; parsed into `CheckPlan` (test_files defaults `{}`).
- `baseline_fails(check_plan, target_dir) -> bool` — create a detached temp git worktree of `target_dir` HEAD, write `test_files` into it, run `check_command` (shell, cwd=worktree), return `exit != 0`; always clean up the worktree. Returns True when the check correctly FAILS on the unbuilt repo.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_intake_check.py
import json, subprocess
from overseer.intake import synthesize_check, baseline_fails, CheckPlan, TaskSpec


class FakeBackend:
    def __init__(self, text): self._t = text
    def run_oneshot(self, prompt): return self._t


def _repo(tmp_path):
    r = tmp_path / "repo"; r.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True)
    g("init", "-q"); g("config", "user.email", "t@t.t"); g("config", "user.name", "t")
    (r / "README.md").write_text("x"); g("add", "-A"); g("commit", "-q", "-m", "seed")
    return str(r)


def test_synthesize_parses_checkplan(tmp_path):
    payload = json.dumps({"check_command": "test -f solution.py", "test_files": {"t.py": "print(1)"}})
    cp = synthesize_check(TaskSpec("t1", "x", "g", [], []), _repo(tmp_path), FakeBackend(payload))
    assert cp.check_command == "test -f solution.py" and cp.test_files == {"t.py": "print(1)"}


def test_baseline_fails_rejects_vacuous_check(tmp_path):
    repo = _repo(tmp_path)
    # a check that passes on the bare repo -> NOT a valid gate -> baseline_fails == False
    assert baseline_fails(CheckPlan("python3 -c \"import sys; sys.exit(0)\"", {}), repo) is False


def test_baseline_fails_accepts_discriminating_check(tmp_path):
    repo = _repo(tmp_path)
    # solution.py absent on the bare repo -> check fails -> baseline_fails == True
    assert baseline_fails(CheckPlan("test -f solution.py", {}), repo) is True


def test_baseline_fails_materializes_test_files(tmp_path):
    repo = _repo(tmp_path)
    cp = CheckPlan("python3 acc.py", {"acc.py": "import os,sys; sys.exit(0 if os.path.exists('solution.py') else 1)"})
    assert baseline_fails(cp, repo) is True  # acc.py present but solution.py absent -> fails -> True
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement**

```python
_CHECK_PROMPT = """Write an OBJECTIVE acceptance check for this task. It must FAIL on the current repo and PASS only once the task is correctly done.
Task goal: {goal}
Constraints: {constraints}
Target repo: {target_dir}
Return ONLY JSON: {{"check_command": "<shell command, exit 0 = pass>", "test_files": {{"<repo-relative path>": "<file contents>"}}}}.
Prefer a self-contained test file run by check_command. Use only what the task allows (e.g. stdlib)."""

def synthesize_check(task, target_dir, backend):
    raw = backend.run_oneshot(_CHECK_PROMPT.format(goal=task.goal, constraints=task.constraints, target_dir=target_dir))
    d = _parse_json(raw)
    return CheckPlan(check_command=d["check_command"], test_files=dict(d.get("test_files", {})))

def baseline_fails(check_plan, target_dir):
    wt = tempfile.mkdtemp(prefix="cub-baseline-")
    try:
        subprocess.run(["git", "-C", target_dir, "worktree", "add", "--detach", wt, "HEAD"],
                       check=True, capture_output=True)
        for path, contents in check_plan.test_files.items():
            full = os.path.join(wt, path)
            os.makedirs(os.path.dirname(full), exist_ok=True) if os.path.dirname(full) else None
            with open(full, "w") as f:
                f.write(contents)
        rc = subprocess.run(check_plan.check_command, shell=True, cwd=wt, capture_output=True).returncode
        return rc != 0
    finally:
        subprocess.run(["git", "-C", target_dir, "worktree", "remove", "--force", wt], capture_output=True)
        shutil.rmtree(wt, ignore_errors=True)
```

- [ ] **Step 4: Run** `pytest tests/test_intake_check.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(intake): synthesize_check + baseline guard` & push.

---

### Task 5: `run_intake` orchestration

**Files:** Modify `overseer/intake.py`; Test `tests/test_intake_run.py`.

**Interfaces:**
- `_materialize(target_dir, test_files) -> None` — write `test_files` into `target_dir`, `git add -A && git commit` (skip commit if nothing changed).
- `_advance_target(target_dir, store, job_id) -> None` — `git -C target_dir merge --ff-only <job.branch>` so the next task builds on this one (best-effort; on non-ff, fall back to a normal merge with `-m`).
- `run_intake(notes, target_dir, store, backend=None, dry_run=False, max_iterations=3) -> dict` — orchestrates the pipeline; returns `{"batch_id": str, "dry_run": bool, "tasks": [{"id","status"}]}`. Statuses: `passed`/`escalated` (from run_job), `check_unverified`, `skipped` (dependency failed), `planned` (dry_run).
- Calls collaborators via module-level names (monkeypatchable). Builds the backend via `backend or AgentSdkBackend()` (import inside the function to avoid forcing auth in tests that pass a fake).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_intake_run.py
import overseer.intake as intake
from overseer.intake import TaskSpec, CheckPlan
from overseer.store import Store


def _setup(monkeypatch, tasks, *, check_ok=True, statuses=None):
    monkeypatch.setattr(intake, "decompose_notes", lambda notes, td, be: tasks)
    monkeypatch.setattr(intake, "order_tasks", lambda ts: ts)  # already ordered in tests
    monkeypatch.setattr(intake, "synthesize_check", lambda t, td, be: CheckPlan(f"check-{t.id}", {}))
    monkeypatch.setattr(intake, "baseline_fails", lambda cp, td: check_ok)
    monkeypatch.setattr(intake, "_materialize", lambda td, tf: None)
    monkeypatch.setattr(intake, "_advance_target", lambda td, store, jid: None)
    calls = []
    def fake_run_job(brief, store, job_id=None, brief_path="", batch_id=None, **kw):
        calls.append((job_id, batch_id, brief.goal))
        st = (statuses or {}).get(brief.goal, "passed")
        store.create_job(job_id, brief_path, brief.goal, "/wt", "br", "sha", brief.max_iterations, batch_id=batch_id)
        store.update_job_status(job_id, st)
        return {"job_id": job_id, "status": st}
    monkeypatch.setattr(intake, "run_job", fake_run_job)
    return calls


def test_run_intake_creates_ordered_batch(tmp_path, monkeypatch):
    tasks = [TaskSpec("t1", "a", "goalA", [], []), TaskSpec("t2", "b", "goalB", [], ["t1"])]
    calls = _setup(monkeypatch, tasks)
    s = Store(str(tmp_path / "o.db"))
    res = intake.run_intake("notes", "/repo", s, backend=object())
    assert res["dry_run"] is False
    assert [t["status"] for t in res["tasks"]] == ["passed", "passed"]
    bid = res["batch_id"]
    assert {c[1] for c in calls} == {bid} and len(s.list_jobs_by_batch(bid)) == 2


def test_failed_task_halts_dependents(tmp_path, monkeypatch):
    tasks = [TaskSpec("t1", "a", "goalA", [], []), TaskSpec("t2", "b", "goalB", [], ["t1"])]
    _setup(monkeypatch, tasks, statuses={"goalA": "escalated"})
    s = Store(str(tmp_path / "o.db"))
    res = intake.run_intake("notes", "/repo", s, backend=object())
    by = {t["id"]: t["status"] for t in res["tasks"]}
    assert by["t1"] == "escalated" and by["t2"] == "skipped"


def test_check_unverified_when_baseline_passes(tmp_path, monkeypatch):
    tasks = [TaskSpec("t1", "a", "goalA", [], [])]
    calls = _setup(monkeypatch, tasks, check_ok=False)  # baseline_fails always False -> vacuous
    s = Store(str(tmp_path / "o.db"))
    res = intake.run_intake("notes", "/repo", s, backend=object())
    assert res["tasks"][0]["status"] == "check_unverified" and calls == []  # never ran


def test_dry_run_runs_nothing(tmp_path, monkeypatch):
    tasks = [TaskSpec("t1", "a", "goalA", [], [])]
    calls = _setup(monkeypatch, tasks)
    s = Store(str(tmp_path / "o.db"))
    res = intake.run_intake("notes", "/repo", s, backend=object(), dry_run=True)
    assert res["dry_run"] is True and res["tasks"][0]["status"] == "planned" and calls == []
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** (regenerate-once lives here; baseline_fails monkeypatched in tests so the second synth is fine):

```python
def _materialize(target_dir, test_files):
    if not test_files:
        return
    for path, contents in test_files.items():
        full = os.path.join(target_dir, path)
        if os.path.dirname(full):
            os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(contents)
    subprocess.run(["git", "-C", target_dir, "add", "-A"], check=True, capture_output=True)
    status = subprocess.run(["git", "-C", target_dir, "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    if status:
        subprocess.run(["git", "-C", target_dir, "commit", "-q", "-m", "intake: acceptance check"], check=True, capture_output=True)

def _advance_target(target_dir, store, job_id):
    job = store.get_job(job_id)
    branch = job and job.get("branch")
    if not branch:
        return
    ff = subprocess.run(["git", "-C", target_dir, "merge", "--ff-only", branch], capture_output=True)
    if ff.returncode != 0:
        subprocess.run(["git", "-C", target_dir, "merge", "-m", f"intake merge {branch}", branch], capture_output=True)

def run_intake(notes, target_dir, store, backend=None, dry_run=False, max_iterations=3):
    if backend is None:
        from .claude_backend import AgentSdkBackend
        backend = AgentSdkBackend()
    batch_id = "b_" + uuid.uuid4().hex[:10]
    tasks = order_tasks(decompose_notes(notes, target_dir, backend))
    results, ok = [], set()
    for t in tasks:
        if any(dep not in ok for dep in t.depends_on):
            results.append({"id": t.id, "status": "skipped"}); continue
        plan = synthesize_check(t, target_dir, backend)
        if not baseline_fails(plan, target_dir):
            plan = synthesize_check(t, target_dir, backend)  # regenerate once
            if not baseline_fails(plan, target_dir):
                results.append({"id": t.id, "status": "check_unverified"}); continue
        if dry_run:
            results.append({"id": t.id, "status": "planned"}); continue
        _materialize(target_dir, plan.test_files)
        job_id = "j_" + uuid.uuid4().hex[:10]
        brief = Brief(goal=t.goal, check_command=plan.check_command, target_dir=target_dir,
                      acceptance_criteria=[], constraints=t.constraints, max_iterations=max_iterations)
        res = run_job(brief, store, job_id=job_id, brief_path="<intake>", batch_id=batch_id)
        results.append({"id": t.id, "status": res["status"]})
        if res["status"] == "passed":
            ok.add(t.id); _advance_target(target_dir, store, job_id)
    return {"batch_id": batch_id, "dry_run": dry_run, "tasks": results}
```
Note: confirm the `Brief` constructor accepts these kwargs (`goal, check_command, target_dir, acceptance_criteria, constraints, max_iterations`); match the real dataclass field names (read `overseer/brief.py`). If a required field is missing, set a sensible default.

- [ ] **Step 4: Run** `pytest tests/test_intake_run.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(intake): run_intake orchestration (decompose->guard->run->halt)` & push.

---

### Task 6: `overseer intake` CLI

**Files:** Modify `overseer/cli.py`; Test `tests/test_cli.py` (extend).

**Interfaces:** `overseer intake --notes <file|-> --target <repo> [--db] [--dry-run] [--max-iterations N]` — `assert_subscription_auth()` first; read notes from the file (or stdin if `--notes -`); call `run_intake(notes, target, Store(db), dry_run=..., max_iterations=...)`; print the batch id and each task's `id: status`. Keep all existing branches + auth preflights intact.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli.py (add)
def test_intake_cli_invokes_run_intake(tmp_path, monkeypatch):
    import overseer.cli as cli
    notes = tmp_path / "notes.md"; notes.write_text("build a thing")
    monkeypatch.setattr(cli, "assert_subscription_auth", lambda: None)
    seen = {}
    def fake_run_intake(n, target, store, dry_run=False, max_iterations=3):
        seen.update(notes=n, target=target, dry_run=dry_run)
        return {"batch_id": "b_x", "dry_run": dry_run, "tasks": [{"id": "t1", "status": "passed"}]}
    monkeypatch.setattr(cli, "run_intake", fake_run_intake)
    rc = cli.main(["intake", "--notes", str(notes), "--target", "/repo",
                   "--db", str(tmp_path / "o.db"), "--dry-run"])
    assert rc == 0 and seen["notes"] == "build a thing" and seen["target"] == "/repo" and seen["dry_run"] is True
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** — `from .intake import run_intake` at top of cli.py. Register subparser: `p_in = sub.add_parser("intake"); p_in.add_argument("--notes", required=True); p_in.add_argument("--target", required=True); p_in.add_argument("--db", default="overseer.db"); p_in.add_argument("--dry-run", action="store_true"); p_in.add_argument("--max-iterations", type=int, default=3)`. Add `"intake"` to the `assert_subscription_auth()` preflight tuple. Branch:
```python
if args.cmd == "intake":
    notes = sys.stdin.read() if args.notes == "-" else open(args.notes).read()
    res = run_intake(notes, args.target, Store(args.db), dry_run=args.dry_run, max_iterations=args.max_iterations)
    print(f"batch {res['batch_id']} (dry_run={res['dry_run']})")
    for t in res["tasks"]:
        print(f"  {t['id']}: {t['status']}")
    return 0
```
(Ensure `import sys` present.)

- [ ] **Step 4: Run** `pytest tests/test_cli.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(intake): overseer intake CLI` & push.

---

## Verification
**Offline:** `.venv/bin/python -m pytest -q` — all green (batch migration, decompose, order, baseline guard, run_intake orchestration incl. halt/dry-run/check_unverified, CLI).
**Live (subscription):** `overseer intake --notes <notes.md> --target <fresh git repo> --dry-run` → inspect the decomposed plan + synthesized checks; then without `--dry-run` → watch jobs appear under one batch in the dashboard, each gated by a baseline-validated check.

## Self-review notes
- Spec coverage: decompose (T2), order+cycle (T3), synthesize+baseline guard (T4), run+halt+dry-run+check_unverified+batch (T1,T5), CLI (T6). Out-of-scope items (meeting-tool intake, cross-repo, parallel, dashboard batch view) excluded.
- Baseline guard enforced in T4 (`baseline_fails`) + T5 (regenerate-once → `check_unverified` → no run).
- `run_intake` collaborators are module-level for monkeypatching (constraint honored in tests).
- Backward-compat: `batch_id` + params defaulted; full suite re-run each task. Confirm `Brief` field names against `overseer/brief.py` in T5.
