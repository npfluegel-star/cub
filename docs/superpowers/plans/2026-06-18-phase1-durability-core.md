# Phase 1 Durability Core — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make C-U-B jobs survive crashes (auto-detect + resume), run untended for hours with wall-clock/turn ceilings, checkpoint mid-iteration via the git worktree, and migrate the SQLite schema safely.

**Architecture:** A versioned migration runner in `Store.__init__` adds durability columns. `_loop` writes a DB **heartbeat** (plus a background thread during the long worker call); `recover_stale_jobs` flips heartbeat-stale `running` jobs to `interrupted`, capturing the worktree HEAD as a checkpoint; `resume_job` resumes the in-progress iteration with the partial diff. Wall-clock timeouts (per-iteration via a thread executor + per-job ceiling) and `max_turns_per_iteration` (threaded to `AgentSdkBackend`) bound runs. All offline-testable with fakes.

**Tech Stack:** Python 3.11+, stdlib (`sqlite3`, `threading`, `concurrent.futures`, `subprocess`, `time`), existing `overseer` package, `pytest`. Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-18-phase1-durability-core-design.md`. This track OWNS `store.py` schema + **migration version 1**.
- Crash-detection = **DB heartbeat** (not PID/supervisor). Checkpoint = **git worktree HEAD** (no SDK tool-replay). Ceilings = **wall-clock + max_turns** (no per-token meter on the subscription; exact turn counting deferred).
- Migrations: `ADD COLUMN` must be nullable or have a DEFAULT. Migration runner is idempotent.
- Backward compatibility: every new column/param/Brief-field is defaulted → the existing ~78 tests stay green (run the full suite each task).
- Subscription only; no API key. All Claude calls via `ClaudeBackend` (tests inject fakes; no network).
- Commit after each task and `git push origin main`.

## Shared shapes
- `jobs` (+v1): `pid INTEGER, heartbeat_at REAL, max_wall_seconds REAL, max_wall_seconds_total REAL, max_turns_per_iteration INTEGER, turn_count INTEGER NOT NULL DEFAULT 0`.
- `iterations` (+v1): `checkpoint_sha TEXT, checkpoint_at REAL`.
- `Brief` (+): `max_wall_seconds_per_iteration: int|None`, `max_wall_seconds_total: int|None`, `max_turns_per_iteration: int|None` (all default None).

## File structure
- `overseer/store.py` — MODIFY: migration runner + columns + durability methods.
- `overseer/brief.py` — MODIFY: 3 optional fields.
- `overseer/orchestrator.py` — MODIFY: heartbeat thread, ceilings, timeout, checkpoint-aware resume, backend from brief.
- `overseer/cli.py` — MODIFY: `recover` subcommand + recover-on-`run`-startup.

---

### Task 1: Schema migration framework + v1 columns

**Files:** Modify `overseer/store.py`; Test `tests/test_store_migrations.py`.

**Interfaces:**
- Produces: a `schema_migrations` table and `_apply_migrations(conn)` run in `Store.__init__` after the `CREATE TABLE IF NOT EXISTS` block; `_MIGRATIONS: dict[int, list[str]]` with version `1` adding the `jobs`/`iterations` columns above. `get_job`/`get_iterations` rows expose the new columns (defaults: `turn_count=0`, others NULL).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_store_migrations.py
import sqlite3
from overseer.store import Store


def test_migrates_old_db_adds_columns(tmp_path):
    db = str(tmp_path / "o.db")
    # Simulate an OLD db: a jobs table without the durability columns.
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, brief_path TEXT, goal TEXT, status TEXT,"
        " worktree_path TEXT, branch TEXT, base_sha TEXT, max_iterations INTEGER,"
        " created_at REAL, updated_at REAL);"
    )
    conn.commit(); conn.close()
    Store(db)  # opening with the new Store must migrate
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
    assert {"pid", "heartbeat_at", "max_wall_seconds", "max_wall_seconds_total",
            "max_turns_per_iteration", "turn_count"} <= cols
    icols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(iterations)")}
    assert {"checkpoint_sha", "checkpoint_at"} <= icols


def test_migrations_idempotent(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db); Store(db)  # second open must not error or double-apply
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    assert sorted(v[0] for v in rows) == sorted(set(v[0] for v in rows))  # no duplicate versions


def test_new_columns_have_defaults(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    job = s.get_job("j1")
    assert job["turn_count"] == 0 and job["heartbeat_at"] is None and job["pid"] is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_store_migrations.py -q`
Expected: FAIL — columns/`schema_migrations` missing.

- [ ] **Step 3: Implement**

In `overseer/store.py`, keep the existing `_SCHEMA` create-block, then add migration support. Note `iterations`/`jobs` are created fresh on a new DB by `_SCHEMA`; the migrations handle pre-existing DBs AND add the new columns to fresh ones (so include the new columns ONLY via migrations to keep one source of truth — OR add them to `_SCHEMA` for fresh DBs and have migrations cover old DBs). Use this approach: keep `_SCHEMA` as-is (without the new columns), and let migrations add them for BOTH fresh and old DBs (migrations run on every open; v1 columns added once).

```python
_MIGRATIONS = {
    1: [
        "ALTER TABLE jobs ADD COLUMN pid INTEGER",
        "ALTER TABLE jobs ADD COLUMN heartbeat_at REAL",
        "ALTER TABLE jobs ADD COLUMN max_wall_seconds REAL",
        "ALTER TABLE jobs ADD COLUMN max_wall_seconds_total REAL",
        "ALTER TABLE jobs ADD COLUMN max_turns_per_iteration INTEGER",
        "ALTER TABLE jobs ADD COLUMN turn_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE iterations ADD COLUMN checkpoint_sha TEXT",
        "ALTER TABLE iterations ADD COLUMN checkpoint_at REAL",
    ],
}

# in __init__, AFTER executing _SCHEMA (which creates schema_migrations too — add it to _SCHEMA):
#   CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL);
def _apply_migrations(self):
    import time
    with self._connect() as conn:
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
        for version in sorted(_MIGRATIONS):
            if version in applied:
                continue
            for stmt in _MIGRATIONS[version]:
                conn.execute(stmt)
            conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                         (version, time.time()))
```

Add `CREATE TABLE IF NOT EXISTS schema_migrations (...)` to `_SCHEMA`, and call `self._apply_migrations()` at the end of `__init__`.

- [ ] **Step 4: Run tests** — `.venv/bin/python -m pytest tests/test_store_migrations.py -q && .venv/bin/python -m pytest -q` → all green.
- [ ] **Step 5: Commit** — `git add -A && git commit -q -m "feat(durability): schema migration framework + v1 columns" && git push -q origin main`

---

### Task 2: Store durability methods

**Files:** Modify `overseer/store.py`; Test `tests/test_store_durability.py`.

**Interfaces:**
- `update_heartbeat(self, job_id)` — `UPDATE jobs SET heartbeat_at=now`.
- `recover_stale_jobs(self, stale_seconds=180) -> list[str]` — set `status='interrupted'` for jobs where `status='running'` AND (`heartbeat_at IS NULL` OR `heartbeat_at < now-stale_seconds`); returns the affected job_ids.
- `list_resumable(self) -> list[dict]` — jobs with `status='interrupted'`.
- `set_iteration_checkpoint(self, job_id, n, checkpoint_sha)` — sets `iterations.checkpoint_sha`/`checkpoint_at`.
- `increment_turn_count(self, job_id, delta)` — `turn_count += delta`.
- `set_pid(self, job_id, pid)` — sets `jobs.pid`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_store_durability.py
import time
from overseer.store import Store


def _running(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    return s


def test_heartbeat_and_recover(tmp_path):
    s = _running(tmp_path)
    s.update_heartbeat("j1")
    assert s.get_job("j1")["heartbeat_at"] is not None
    assert s.recover_stale_jobs(stale_seconds=10000) == []  # fresh heartbeat -> not stale
    # force stale
    import sqlite3
    c = sqlite3.connect(str(tmp_path / "o.db")); c.execute("UPDATE jobs SET heartbeat_at=? WHERE job_id='j1'", (time.time() - 9999,)); c.commit(); c.close()
    assert s.recover_stale_jobs(stale_seconds=180) == ["j1"]
    assert s.get_job("j1")["status"] == "interrupted"


def test_recover_treats_null_heartbeat_as_stale(tmp_path):
    s = _running(tmp_path)  # never heartbeat -> NULL
    assert s.recover_stale_jobs(stale_seconds=180) == ["j1"]


def test_list_resumable(tmp_path):
    s = _running(tmp_path); s.recover_stale_jobs()
    assert [j["job_id"] for j in s.list_resumable()] == ["j1"]


def test_checkpoint_and_turn_count(tmp_path):
    s = _running(tmp_path)
    s.add_iteration("j1", 0, "r", "fail", "x", "sha0")
    s.set_iteration_checkpoint("j1", 0, "deadbeef")
    it = s.latest_iteration("j1")
    assert it["checkpoint_sha"] == "deadbeef" and it["checkpoint_at"] is not None
    s.increment_turn_count("j1", 5); s.increment_turn_count("j1", 3)
    assert s.get_job("j1")["turn_count"] == 8
```

- [ ] **Step 2: Run to verify fail** — `pytest tests/test_store_durability.py -q` → FAIL (methods missing).
- [ ] **Step 3: Implement** the six methods in `store.py` (straightforward `UPDATE`/`SELECT`; `recover_stale_jobs` does the UPDATE then SELECTs the affected ids, or SELECTs ids first then UPDATEs them — return the ids).

```python
def update_heartbeat(self, job_id):
    with self._connect() as conn:
        conn.execute("UPDATE jobs SET heartbeat_at=? WHERE job_id=?", (time.time(), job_id))

def set_pid(self, job_id, pid):
    with self._connect() as conn:
        conn.execute("UPDATE jobs SET pid=? WHERE job_id=?", (pid, job_id))

def recover_stale_jobs(self, stale_seconds=180):
    cutoff = time.time() - stale_seconds
    with self._connect() as conn:
        rows = conn.execute(
            "SELECT job_id FROM jobs WHERE status='running' AND (heartbeat_at IS NULL OR heartbeat_at < ?)",
            (cutoff,)).fetchall()
        ids = [r["job_id"] for r in rows]
        for jid in ids:
            conn.execute("UPDATE jobs SET status='interrupted', updated_at=? WHERE job_id=?", (time.time(), jid))
    return ids

def list_resumable(self):
    with self._connect() as conn:
        rows = conn.execute("SELECT * FROM jobs WHERE status='interrupted' ORDER BY updated_at ASC").fetchall()
    return [dict(r) for r in rows]

def set_iteration_checkpoint(self, job_id, n, checkpoint_sha):
    with self._connect() as conn:
        conn.execute("UPDATE iterations SET checkpoint_sha=?, checkpoint_at=? WHERE job_id=? AND n=?",
                     (checkpoint_sha, time.time(), job_id, n))

def increment_turn_count(self, job_id, delta):
    with self._connect() as conn:
        conn.execute("UPDATE jobs SET turn_count = turn_count + ? WHERE job_id=?", (delta, job_id))
```

- [ ] **Step 4: Run** — `pytest tests/test_store_durability.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** — `... -m "feat(durability): heartbeat/recover/checkpoint/turn-count store methods" && git push`

---

### Task 3: Brief durability fields + backend-from-brief threading

**Files:** Modify `overseer/brief.py`, `overseer/orchestrator.py`; Test `tests/test_brief.py` (extend), `tests/test_orchestrator.py` (extend).

**Interfaces:**
- `Brief` gains `max_wall_seconds_per_iteration: int|None=None`, `max_wall_seconds_total: int|None=None`, `max_turns_per_iteration: int|None=None`; `load_brief` reads them (default None).
- `run_job`/`resume_job`: when `backend is None`, construct `AgentSdkBackend(max_turns=brief.max_turns_per_iteration or 80)` instead of letting `worker_fn` default it — so the brief's turn cap reaches the worker. (Pass that backend into `_loop`.)

- [ ] **Step 1: Write failing tests**

```python
# tests/test_brief.py (add)
def test_durability_fields_default_none(tmp_path):
    from overseer.brief import load_brief
    p = tmp_path / "b.yaml"; p.write_text("goal: G\ncheck_command: 'true'\ntarget_dir: /r\n")
    b = load_brief(str(p))
    assert b.max_wall_seconds_per_iteration is None and b.max_turns_per_iteration is None


def test_durability_fields_parsed(tmp_path):
    from overseer.brief import load_brief
    p = tmp_path / "b.yaml"
    p.write_text("goal: G\ncheck_command: 'true'\ntarget_dir: /r\nmax_turns_per_iteration: 12\nmax_wall_seconds_total: 60\n")
    b = load_brief(str(p))
    assert b.max_turns_per_iteration == 12 and b.max_wall_seconds_total == 60
```

```python
# tests/test_orchestrator.py (add)
def test_backend_built_with_brief_max_turns(tmp_path, monkeypatch):
    import subprocess, overseer.orchestrator as orch
    from overseer.brief import load_brief
    from overseer.store import Store
    from overseer.evaluator import Verdict
    repo = tmp_path / "repo"; repo.mkdir()
    r = lambda *a: subprocess.run(["git","-C",str(repo),*a], check=True, capture_output=True)
    r("init","-q"); r("config","user.email","t@t.t"); r("config","user.name","t")
    (repo/"s.txt").write_text("s"); r("add","-A"); r("commit","-q","-m","i")
    bp = tmp_path/"b.yaml"; bp.write_text(f"goal: G\ncheck_command: 'true'\ntarget_dir: {repo}\nmax_iterations: 1\nmax_turns_per_iteration: 7\n")
    built = {}
    monkeypatch.setattr(orch, "AgentSdkBackend", lambda max_turns=80: built.setdefault("max_turns", max_turns) or "BACKEND")
    orch.run_job(load_brief(str(bp)), Store(str(tmp_path/"o.db")), job_id="j1", brief_path=str(bp),
                 worker_fn=lambda *a, **k: "w", evaluator_fn=lambda *a, **k: Verdict("pass","",True,"exit=0\n"))
    assert built["max_turns"] == 7
```

- [ ] **Step 2: Run to verify fail** — `pytest tests/test_brief.py tests/test_orchestrator.py -q` → FAIL.
- [ ] **Step 3: Implement** — add the 3 fields to the `Brief` dataclass + `load_brief` (`int(...) if present else None`). In `orchestrator.py`, `import` `AgentSdkBackend` at module top; in `run_job`/`resume_job` set `backend = backend or AgentSdkBackend(max_turns=brief.max_turns_per_iteration or 80)` and pass `backend` into `_loop` (which already forwards it to `worker_fn`/`evaluator_fn`).
- [ ] **Step 4: Run** — `pytest -q` → green.
- [ ] **Step 5: Commit** — `... -m "feat(durability): brief ceiling fields + backend max_turns from brief" && git push`

---

### Task 4: Heartbeat during the worker call (`_loop`)

**Files:** Modify `overseer/orchestrator.py`; Test `tests/test_orchestrator.py` (extend).

**Interfaces:** `_loop` writes `store.update_heartbeat(job_id)` at the top of each iteration AND runs a background `threading.Thread` that calls `store.update_heartbeat(job_id)` every `HEARTBEAT_INTERVAL` (module const, default 30s) while `worker_fn` executes, stopping via a `threading.Event` after it returns. `set_pid(job_id, os.getpid())` once at job start.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_orchestrator.py (add)
def test_heartbeat_called_during_worker(tmp_path):
    import time, subprocess, overseer.orchestrator as orch
    from overseer.brief import load_brief
    from overseer.evaluator import Verdict
    repo = tmp_path / "repo"; repo.mkdir()
    r = lambda *a: subprocess.run(["git","-C",str(repo),*a], check=True, capture_output=True)
    r("init","-q"); r("config","user.email","t@t.t"); r("config","user.name","t")
    (repo/"s.txt").write_text("s"); r("add","-A"); r("commit","-q","-m","i")
    bp = tmp_path/"b.yaml"; bp.write_text(f"goal: G\ncheck_command: 'true'\ntarget_dir: {repo}\nmax_iterations: 1\n")
    orch.HEARTBEAT_INTERVAL = 0.01  # fast for the test
    calls = {"n": 0}
    class FakeStore:  # minimal store recording heartbeats; delegates the rest to a real Store
        def __init__(self, real): self._r = real
        def update_heartbeat(self, jid): calls["n"] += 1
        def __getattr__(self, name): return getattr(self._r, name)
    from overseer.store import Store
    store = FakeStore(Store(str(tmp_path/"o.db")))
    def slow_worker(*a, **k): time.sleep(0.05); return "w"
    orch.run_job(load_brief(str(bp)), store, job_id="j1", brief_path=str(bp),
                 worker_fn=slow_worker, evaluator_fn=lambda *a, **k: Verdict("pass","",True,"exit=0\n"))
    assert calls["n"] >= 2  # at least the top-of-iteration beat + one background beat
```

- [ ] **Step 2: Run to verify fail** — FAIL (no heartbeat).
- [ ] **Step 3: Implement** in `_loop`:

```python
import os, threading
HEARTBEAT_INTERVAL = 30.0

def _heartbeat_thread(store, job_id, stop):
    while not stop.wait(HEARTBEAT_INTERVAL):
        store.update_heartbeat(job_id)

# inside the iteration loop, replacing the bare worker call:
store.update_heartbeat(job_id)
stop = threading.Event()
hb = threading.Thread(target=_heartbeat_thread, args=(store, job_id, stop), daemon=True)
hb.start()
try:
    report = worker_fn(worktree_path, brief, revision_instructions=revision, backend=backend)
finally:
    stop.set(); hb.join(timeout=1)
```

`set_pid(job_id, os.getpid())` once after job creation in `run_job`.

- [ ] **Step 4: Run** — `pytest -q` → green.
- [ ] **Step 5: Commit** — `... -m "feat(durability): heartbeat thread during worker call + pid" && git push`

---

### Task 5: Wall-clock ceilings + timeout-with-checkpoint

**Files:** Modify `overseer/orchestrator.py`; Test `tests/test_orchestrator.py` (extend).

**Interfaces:** `_loop` records `start = time.monotonic()`; at the top of each iteration, if `brief.max_wall_seconds_total` and elapsed exceeds it → `escalated`. The `worker_fn` call runs inside a `ThreadPoolExecutor` with `future.result(timeout=brief.max_wall_seconds_per_iteration)` when set; on `TimeoutError`, `commit_all` the worktree, `set_iteration_checkpoint(job_id, n, sha)`, store the iteration with `verdict="fail"`/`verdict_detail="iteration timed out"`, and continue to the next iteration (or escalate if it was the last).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_orchestrator.py (add)
def test_iteration_timeout_escalates_without_hang(tmp_path):
    import time, subprocess, overseer.orchestrator as orch
    from overseer.brief import load_brief
    from overseer.evaluator import Verdict
    from overseer.store import Store
    repo = tmp_path / "repo"; repo.mkdir()
    r = lambda *a: subprocess.run(["git","-C",str(repo),*a], check=True, capture_output=True)
    r("init","-q"); r("config","user.email","t@t.t"); r("config","user.name","t")
    (repo/"s.txt").write_text("s"); r("add","-A"); r("commit","-q","-m","i")
    bp = tmp_path/"b.yaml"
    bp.write_text(f"goal: G\ncheck_command: 'true'\ntarget_dir: {repo}\nmax_iterations: 1\nmax_wall_seconds_per_iteration: 0.05\n")
    store = Store(str(tmp_path/"o.db"))
    def hang(*a, **k): time.sleep(5); return "w"   # exceeds the 0.05s cap
    res = orch.run_job(load_brief(str(bp)), store, job_id="j1", brief_path=str(bp),
                       worker_fn=hang, evaluator_fn=lambda *a, **k: Verdict("pass","",True,"exit=0\n"))
    assert res["status"] == "escalated"
    it = store.latest_iteration("j1")
    assert "timed out" in it["verdict_detail"]
```

- [ ] **Step 2: Run to verify fail** — FAIL (currently hangs/no timeout). (The test will be slow if unimplemented — that's the signal.)
- [ ] **Step 3: Implement** — wrap the worker call:

```python
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout

# at loop start: start = time.monotonic()
# top of iteration: 
if brief.max_wall_seconds_total and (time.monotonic() - start) > brief.max_wall_seconds_total:
    store.update_job_status(job_id, "escalated"); return {"job_id": job_id, "status": "escalated"}
# worker call with optional timeout:
timed_out = False
with ThreadPoolExecutor(max_workers=1) as ex:
    fut = ex.submit(worker_fn, worktree_path, brief, revision_instructions=revision, backend=backend)
    try:
        report = fut.result(timeout=brief.max_wall_seconds_per_iteration)
    except FutTimeout:
        timed_out = True; report = "(worker timed out)"
commit_sha = commit_all(worktree_path, f"overseer iteration {n}")
if timed_out:
    store.set_iteration_checkpoint(job_id, n, commit_sha)
    store.add_iteration(job_id, n, report, "fail", "iteration timed out", commit_sha, diff=get_diff(worktree_path, base_sha))
    continue   # try next iteration or fall through to escalation
```

(Keep heartbeat-thread from Task 4 around the `fut.result`; on timeout the orphaned worker thread is daemonized — acceptable for Phase 1.)

- [ ] **Step 4: Run** — `pytest -q` → green (and the timeout test returns quickly, not after 5s).
- [ ] **Step 5: Commit** — `... -m "feat(durability): wall-clock ceilings + timeout-with-checkpoint" && git push`

---

### Task 6: Checkpoint-aware resume

**Files:** Modify `overseer/orchestrator.py`; Test `tests/test_orchestrator.py` (extend).

**Interfaces:** `resume_job` — if the latest iteration has a non-null `checkpoint_sha`, resume at `start_n = latest.n` (re-run that iteration) and seed the worker with a partial-diff prefix (`"A previous run was interrupted mid-iteration; the worktree already contains this partial work — build on it, don't restart:\n<diff>"`). Otherwise `start_n = latest.n + 1` (current behavior). The partial diff is `get_diff(worktree_path, base_sha)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_orchestrator.py (add)
def test_resume_with_checkpoint_reruns_same_n_with_partial_diff(tmp_path):
    import subprocess, overseer.orchestrator as orch
    from overseer.brief import load_brief
    from overseer.store import Store
    from overseer.evaluator import Verdict
    repo = tmp_path / "repo"; repo.mkdir()
    r = lambda *a: subprocess.run(["git","-C",str(repo),*a], check=True, capture_output=True)
    r("init","-q"); r("config","user.email","t@t.t"); r("config","user.name","t")
    (repo/"s.txt").write_text("s"); r("add","-A"); r("commit","-q","-m","i")
    bp = tmp_path/"b.yaml"; bp.write_text(f"goal: G\ncheck_command: 'true'\ntarget_dir: {repo}\nmax_iterations: 3\n")
    store = Store(str(tmp_path/"o.db"))
    # First run: store a timed-out iteration 0 WITH a checkpoint, leave job 'running'/'interrupted'.
    res = orch.run_job(load_brief(str(bp)), store, job_id="j1", brief_path=str(bp),
                       worker_fn=lambda *a, **k: "w0", evaluator_fn=lambda *a, **k: Verdict("fail","fix",True,"exit=0\n"))
    # mark iteration 0 as a checkpoint to simulate a mid-iteration interruption
    its = store.get_iterations("j1")
    store.set_iteration_checkpoint("j1", its[0]["n"], its[0]["commit_sha"])
    store.update_job_status("j1", "interrupted")
    seen = {}
    def worker_fn(wt, brief, revision_instructions=None, backend=None):
        seen["n_revision"] = revision_instructions; return "w-resumed"
    res = orch.resume_job("j1", store, worker_fn=worker_fn,
                          evaluator_fn=lambda *a, **k: Verdict("pass","",True,"exit=0\n"))
    assert res["status"] == "passed"
    assert seen["n_revision"] is not None and "build on it" in seen["n_revision"]
```

- [ ] **Step 2: Run to verify fail** — FAIL (resume restarts at n+1, no partial-diff prefix).
- [ ] **Step 3: Implement** in `resume_job`:

```python
latest = store.latest_iteration(job_id)
checkpoint_prefix = None
if latest and latest.get("checkpoint_sha"):
    start_n = latest["n"]
    diff = get_diff(job["worktree_path"], job["base_sha"])
    checkpoint_prefix = ("A previous run was interrupted mid-iteration; the worktree already contains "
                         "this partial work — build on it, don't restart:\n" + diff)
else:
    start_n = (latest or {"n": -1})["n"] + 1
# pass checkpoint_prefix into _loop; for the FIRST resumed iteration, the worker's revision
# should be checkpoint_prefix (prepended to any existing fail revision).
```

Thread `checkpoint_prefix` into `_loop` so the first iteration's `revision` is `checkpoint_prefix` (combined with the prior fail's revision if both exist). Subsequent iterations use the normal revision flow.

- [ ] **Step 4: Run** — `pytest -q` → green.
- [ ] **Step 5: Commit** — `... -m "feat(durability): checkpoint-aware resume with partial diff" && git push`

---

### Task 7: `recover` CLI + recover-on-run

**Files:** Modify `overseer/cli.py`; Test `tests/test_cli.py` (extend).

**Interfaces:**
- `overseer recover [--db]` — `recover_stale_jobs()`, then for each returned/`list_resumable` job, capture its worktree HEAD via `worktree`-side `git rev-parse HEAD` into a checkpoint (best-effort; skip if worktree missing), then `resume_job(job_id, store)`. Prints what it recovered. Calls `assert_subscription_auth()` first (it runs the worker).
- `run`/`resume` startup: call `store.recover_stale_jobs()` and print a one-line warning naming any newly-interrupted jobs (so the user knows to `overseer recover`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_cli.py (add)
def test_recover_resumes_interrupted_jobs(tmp_path, monkeypatch, capsys):
    import overseer.cli as cli
    from overseer.store import Store
    db = str(tmp_path/"o.db"); s = Store(db)
    s.create_job("j1","b.yaml","g","/wt","br","sha",5); s.update_job_status("j1","interrupted")
    monkeypatch.setattr(cli, "assert_subscription_auth", lambda: None)
    resumed = []
    monkeypatch.setattr(cli, "resume_job", lambda jid, store, **k: resumed.append(jid) or {"job_id": jid, "status": "passed"})
    assert cli.main(["recover", "--db", db]) == 0
    assert resumed == ["j1"]


def test_run_warns_on_recovered_stale(tmp_path, monkeypatch, capsys):
    import overseer.cli as cli
    monkeypatch.setattr(cli, "assert_subscription_auth", lambda: None)
    # a stale running job exists in the db; run should flip + warn before doing its own thing
    from overseer.store import Store
    db = str(tmp_path/"o.db"); s = Store(db); s.create_job("old","b.yaml","g","/wt","br","sha",5)
    bp = tmp_path/"b.yaml"; bp.write_text("goal: G\ncheck_command: 'true'\ntarget_dir: /r\n")
    monkeypatch.setattr(cli, "run_job", lambda *a, **k: {"job_id":"newj","status":"passed"})
    cli.main(["run", str(bp), "--db", db])
    assert "old" in capsys.readouterr().out  # warned about the stale job (NULL heartbeat -> stale)
```

- [ ] **Step 2: Run to verify fail** — FAIL (`recover` missing; no warning).
- [ ] **Step 3: Implement** — register `recover` subparser; in the `run`/`resume` branches, after building the store (and after the auth preflight), call `recovered = store.recover_stale_jobs()` and `if recovered: print(f"warning: recovered stale jobs (now interrupted): {recovered} — run `overseer recover`")`. The `recover` branch: auth guard, then loop `list_resumable()` → best-effort checkpoint capture (`subprocess git rev-parse HEAD` in the job's worktree_path, guarded) → `resume_job`.
- [ ] **Step 4: Run** — `pytest -q` → green.
- [ ] **Step 5: Commit** — `... -m "feat(durability): overseer recover + recover-on-run warning" && git push`

---

## Verification (end-to-end)
**Offline:** `.venv/bin/python -m pytest -q` — all green (migrations, heartbeat/recover, ceilings, timeout, checkpoint-resume, recover CLI) with fakes.
**Live (subscription):** start a real job; `kill -9` it mid-run; `overseer recover` → confirm it auto-resumes from the worktree checkpoint and finishes. Run a brief with `max_wall_seconds_per_iteration` and confirm a slow iteration times out + checkpoints rather than hanging.

## Self-review notes
- Spec coverage: migrations (T1), heartbeat+recover+auto-resume (T2,T4,T7), worktree checkpoint (T2 method, T5 timeout-capture, T6 resume, T7 recover-capture), run-for-hours timeouts/ceilings (T5), max_turns ceiling (T3), schema migration (T1). 
- Backward-compat: all new columns/params/fields defaulted; full suite re-run each task.
- Owns migration version 1; dashboard/cloud tracks branch off the commit where T7 lands and (cloud) take migration version 2.
- Deferred per spec: exact turn/token counting; daemonization; cloud; dashboard.
