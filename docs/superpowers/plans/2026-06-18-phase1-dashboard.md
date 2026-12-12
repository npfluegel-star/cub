# Phase 1 Dashboard — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A FastAPI server-rendered dashboard to watch jobs and work the Reviewer Intelligence queues (review/grade), reusing the existing `Store`.

**Architecture:** Pure offline-testable `view_models.py` transforms raw Store dicts into display dicts; thin FastAPI routes call `Store` + view_models and render Jinja2 templates; a `create_app(db_path)` factory enables `TestClient` tests with a tmp DB. Two read-only Store helpers + WAL mode. `overseer dashboard` launches it. Dashboard deps are imported lazily/within the dashboard package so the core CLI and offline suite don't require FastAPI.

**Tech Stack:** Python 3.11+, FastAPI, uvicorn, Jinja2 (+httpx for TestClient in dev), existing `overseer` package, pytest. Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-18-phase1-dashboard-design.md`. v1 = read + RI write-actions (feedback/grade); **no job-start gating** (no orchestrator changes).
- `overseer/__init__.py` and the core CLI MUST NOT import FastAPI at top level (keep dashboard imports inside `overseer/dashboard/*` and the `dashboard` CLI branch) — so `overseer run/resume/...` and the existing tests don't need FastAPI.
- Reuse `store.add_feedback`+`goldset.gold_from_feedback` (feedback) and `probes.grade_probe` (grade); do not reimplement.
- `principle_summary` shaky = `calibrated==0 and clean_streak < CLEAN_STREAK_TARGET` (import `CLEAN_STREAK_TARGET` from `overseer.probes`).
- Backward compatibility: store changes are additive (2 read methods + WAL pragma); existing ~95 tests stay green.
- Commit after each task + `git push origin main`.

## File structure
- `overseer/store.py` — MODIFY: `list_jobs`, `get_principle_stats`, WAL pragma.
- `overseer/dashboard/__init__.py`, `view_models.py`, `app.py`, `routes.py`, `templates/*.html` — NEW.
- `overseer/cli.py` — MODIFY: `dashboard` subcommand.
- `pyproject.toml` — MODIFY: add fastapi/uvicorn/jinja2 (+ httpx in dev).

---

### Task 1: Store read helpers + WAL

**Files:** Modify `overseer/store.py`; Test `tests/test_store_dashboard.py`.

**Interfaces:** `list_jobs(self, status=None) -> list[dict]` (all jobs `ORDER BY updated_at DESC`, optional status filter); `get_principle_stats(self) -> dict` → `{"calibrated": int, "shaky": int, "total_active": int}` over `status='active'` principles (shaky = active and not calibrated). `Store.__init__` sets `PRAGMA journal_mode=WAL`.

- [ ] **Step 1: Failing test**

```python
# tests/test_store_dashboard.py
from overseer.store import Store


def _s(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g1", "/wt", "br", "sha", 5)
    s.create_job("j2", "b.yaml", "g2", "/wt", "br", "sha", 5)
    s.update_job_status("j2", "passed")
    return s


def test_list_jobs_all_and_filtered(tmp_path):
    s = _s(tmp_path)
    assert {j["job_id"] for j in s.list_jobs()} == {"j1", "j2"}
    assert [j["job_id"] for j in s.list_jobs(status="passed")] == ["j2"]


def test_get_principle_stats(tmp_path):
    s = _s(tmp_path)
    s.add_principle("p1", "x", "stop-gate"); s.set_calibrated("p1", 1)
    s.add_principle("p2", "y", "stop-gate")  # active, not calibrated -> shaky
    stats = s.get_principle_stats()
    assert stats == {"calibrated": 1, "shaky": 1, "total_active": 2}


def test_wal_mode_enabled(tmp_path):
    import sqlite3
    db = str(tmp_path / "o.db"); Store(db)
    mode = sqlite3.connect(db).execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
```

- [ ] **Step 2: Run** → FAIL (methods/pragma missing).
- [ ] **Step 3: Implement** in `store.py`:

```python
# in __init__ (after schema + migrations), set WAL once:
with self._connect() as conn:
    conn.execute("PRAGMA journal_mode=WAL")

def list_jobs(self, status=None):
    q = "SELECT * FROM jobs" + (" WHERE status=?" if status else "") + " ORDER BY updated_at DESC"
    with self._connect() as conn:
        rows = conn.execute(q, (status,) if status else ()).fetchall()
    return [dict(r) for r in rows]

def get_principle_stats(self):
    with self._connect() as conn:
        rows = conn.execute("SELECT calibrated, COUNT(*) c FROM principles WHERE status='active' GROUP BY calibrated").fetchall()
    by = {r["calibrated"]: r["c"] for r in rows}
    cal = by.get(1, 0); shaky = by.get(0, 0)
    return {"calibrated": cal, "shaky": shaky, "total_active": cal + shaky}
```

- [ ] **Step 4: Run** `pytest tests/test_store_dashboard.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(dashboard): store list_jobs + principle stats + WAL` & push.

---

### Task 2: `view_models.py` (pure, offline-testable)

**Files:** Create `overseer/dashboard/__init__.py` (empty), `overseer/dashboard/view_models.py`; Test `tests/test_view_models.py`.

**Interfaces:**
- `job_row(job: dict, latest_iter: dict | None) -> dict` — adds `iteration_count` is N/A here (pass via latest_iter.n); include `job_id, status, goal, iteration_n` (latest n or -1), `confidence` (latest or None), `needs_attention` (`status in {"interrupted","escalated"}` or latest `needs_review==1`), `heartbeat_at`.
- `iteration_row(it: dict) -> dict` — `n, verdict, confidence, needs_review (bool), verdict_detail, diff`.
- `probe_row(probe: dict) -> dict` — `id, principle_id, intended_verdict, reviewer_verdict, scenario, disagreement_flag` (`reviewer_verdict != intended_verdict`).
- `principle_summary(principles: list[dict]) -> dict` — `{"calibrated": [...], "shaky": [...]}` where shaky = `calibrated==0 and clean_streak < CLEAN_STREAK_TARGET`, calibrated = `calibrated==1`.

- [ ] **Step 1: Failing test**

```python
# tests/test_view_models.py
from overseer.dashboard.view_models import job_row, iteration_row, probe_row, principle_summary


def test_job_row_needs_attention():
    j = {"job_id": "j1", "status": "running", "goal": "g", "heartbeat_at": 1.0}
    r = job_row(j, {"n": 2, "confidence": 0.9, "needs_review": 0})
    assert r["iteration_n"] == 2 and r["needs_attention"] is False
    assert job_row({**j, "status": "escalated"}, None)["needs_attention"] is True
    assert job_row(j, {"n": 0, "confidence": 0.3, "needs_review": 1})["needs_attention"] is True


def test_probe_row_disagreement():
    p = {"id": "pr1", "principle_id": "p1", "intended_verdict": "fail",
         "reviewer_verdict": "pass", "scenario": "s"}
    assert probe_row(p)["disagreement_flag"] is True


def test_principle_summary_split():
    ps = [{"id": "a", "calibrated": 1, "clean_streak": 3, "text": "x", "domain": "stop-gate"},
          {"id": "b", "calibrated": 0, "clean_streak": 1, "text": "y", "domain": "stop-gate"}]
    out = principle_summary(ps)
    assert [p["id"] for p in out["calibrated"]] == ["a"]
    assert [p["id"] for p in out["shaky"]] == ["b"]


def test_iteration_row_fields():
    r = iteration_row({"n": 1, "verdict": "fail", "confidence": 0.5, "needs_review": 1,
                       "verdict_detail": "d", "diff": "diff"})
    assert r["needs_review"] is True and r["diff"] == "diff"
```

- [ ] **Step 2: Run** → FAIL (module missing).
- [ ] **Step 3: Implement**

```python
# overseer/dashboard/view_models.py
from ..probes import CLEAN_STREAK_TARGET


def job_row(job, latest_iter):
    nr = bool(latest_iter and latest_iter.get("needs_review"))
    return {
        "job_id": job["job_id"], "status": job["status"], "goal": job["goal"],
        "iteration_n": latest_iter["n"] if latest_iter else -1,
        "confidence": latest_iter["confidence"] if latest_iter else None,
        "heartbeat_at": job.get("heartbeat_at"),
        "needs_attention": job["status"] in ("interrupted", "escalated") or nr,
    }


def iteration_row(it):
    return {"n": it["n"], "verdict": it["verdict"], "confidence": it.get("confidence"),
            "needs_review": bool(it.get("needs_review")), "verdict_detail": it.get("verdict_detail", ""),
            "diff": it.get("diff", "")}


def probe_row(p):
    return {"id": p["id"], "principle_id": p["principle_id"], "intended_verdict": p["intended_verdict"],
            "reviewer_verdict": p.get("reviewer_verdict"), "scenario": p["scenario"],
            "disagreement_flag": p.get("reviewer_verdict") != p["intended_verdict"]}


def principle_summary(principles):
    cal = [p for p in principles if p.get("calibrated") == 1]
    shaky = [p for p in principles if p.get("calibrated") == 0 and p.get("clean_streak", 0) < CLEAN_STREAK_TARGET]
    return {"calibrated": cal, "shaky": shaky}
```

- [ ] **Step 4: Run** `pytest tests/test_view_models.py -q` → green.
- [ ] **Step 5: Commit** `feat(dashboard): offline-testable view models` & push.

---

### Task 3: App factory + job board + detail routes + deps

**Files:** Create `overseer/dashboard/app.py`, `overseer/dashboard/routes.py`, `overseer/dashboard/templates/{base,jobs,job_detail}.html`; Modify `pyproject.toml`; Test `tests/test_dashboard_jobs.py`.

**Interfaces:** `create_app(db_path: str) -> FastAPI` — builds the app, stores `db_path`, mounts the routes, configures a Jinja2 environment over `overseer/dashboard/templates`. Routes (in `routes.py`, registered via an `APIRouter` or `create_app`): `GET /` (job board), `GET /jobs/{job_id}` (detail, 404 if unknown).

- [ ] **Step 1: Failing test**

```python
# tests/test_dashboard_jobs.py
from fastapi.testclient import TestClient
from overseer.store import Store
from overseer.dashboard.app import create_app


def _seed(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.create_job("j1", "b.yaml", "Build the thing", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0", confidence=0.9)
    return db


def test_job_board_lists_jobs(tmp_path):
    c = TestClient(create_app(_seed(tmp_path)))
    r = c.get("/")
    assert r.status_code == 200 and "j1" in r.text and "Build the thing" in r.text


def test_job_detail_shows_iterations(tmp_path):
    c = TestClient(create_app(_seed(tmp_path)))
    r = c.get("/jobs/j1")
    assert r.status_code == 200 and "pass" in r.text


def test_job_detail_unknown_404(tmp_path):
    c = TestClient(create_app(_seed(tmp_path)))
    assert c.get("/jobs/nope").status_code == 404
```

- [ ] **Step 2: Run** → FAIL (module/deps missing). First add deps to `pyproject.toml` `dependencies`: `"fastapi>=0.110"`, `"uvicorn>=0.29"`, `"jinja2>=3"`; dev extra: add `"httpx>=0.27"`. Then `.venv/bin/pip install -e ".[dev]"`.
- [ ] **Step 3: Implement**

`overseer/dashboard/app.py`:
```python
from pathlib import Path
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from .routes import register_routes

_TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def create_app(db_path: str) -> FastAPI:
    app = FastAPI()
    app.state.db_path = db_path
    app.state.templates = _TEMPLATES
    register_routes(app)
    return app
```

`overseer/dashboard/routes.py` (job board + detail; review/principles added in Task 4):
```python
from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse
from ..store import Store
from . import view_models as vm


def register_routes(app):
    def store() -> Store:
        return Store(app.state.db_path)

    @app.get("/", response_class=HTMLResponse)
    def job_board(request: Request):
        s = store()
        rows = [vm.job_row(j, s.latest_iteration(j["job_id"])) for j in s.list_jobs()]
        return app.state.templates.TemplateResponse("jobs.html", {"request": request, "jobs": rows})

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_detail(request: Request, job_id: str):
        s = store()
        job = s.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="no such job")
        its = [vm.iteration_row(it) for it in s.get_iterations(job_id)]
        return app.state.templates.TemplateResponse("job_detail.html",
            {"request": request, "job": job, "iterations": its})

    register_review_routes(app, store)  # defined in Task 4; for Task 3, make this a no-op stub
```

For Task 3, define `register_review_routes(app, store)` as a temporary `pass` stub at the bottom of `routes.py` (Task 4 fills it in). Templates (minimal, autoescaped):
- `base.html`: HTML skeleton with `<meta http-equiv="refresh" content="15">` and a nav (Jobs / Review / Principles), `{% block body %}`.
- `jobs.html`: extends base; a table of `jobs` (job_id link to `/jobs/{id}`, status, iteration_n, needs_attention).
- `job_detail.html`: extends base; job header + a list of iterations (n, verdict, confidence, `<pre>{{ it.diff }}</pre>`).

- [ ] **Step 4: Run** `pytest tests/test_dashboard_jobs.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(dashboard): FastAPI app factory + job board/detail routes` & push.

---

### Task 4: Review + principles routes (the RI queues)

**Files:** Modify `overseer/dashboard/routes.py`; Create `overseer/dashboard/templates/{review,principles}.html`; Test `tests/test_dashboard_review.py`.

**Interfaces:** fill `register_review_routes(app, store)`: `GET /review` (reviewable iterations + surfaced probes), `POST /review/feedback` (form: job_id,n,verdict,note → `add_feedback`+`gold_from_feedback`, redirect `/review`), `POST /review/grade` (form: probe_id,verdict → `grade_probe`, redirect), `GET /principles` (`principle_summary`).

- [ ] **Step 1: Failing test**

```python
# tests/test_dashboard_review.py
from fastapi.testclient import TestClient
from overseer.store import Store
from overseer.dashboard.app import create_app


def _seed(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0", confidence=0.3, needs_review=1)
    s.add_principle("p1", "x", "stop-gate")
    s.add_probe("pr1", "p1", "scn", "cand", "fail", 1, "pass", 0.4, "surfaced")
    return db, s


def test_review_lists_queues(tmp_path):
    db, _ = _seed(tmp_path); c = TestClient(create_app(db))
    r = c.get("/review")
    assert r.status_code == 200 and "j1" in r.text and "pr1" in r.text


def test_feedback_post_removes_from_queue(tmp_path):
    db, s = _seed(tmp_path); c = TestClient(create_app(db))
    r = c.post("/review/feedback", data={"job_id": "j1", "n": "0", "verdict": "pass", "note": "fine"},
               follow_redirects=False)
    assert r.status_code in (302, 303)
    assert s.list_feedback()[0]["human_verdict"] == "pass" and len(s.list_gold_items()) == 1


def test_grade_post_records_gold(tmp_path):
    db, s = _seed(tmp_path); c = TestClient(create_app(db))
    r = c.post("/review/grade", data={"probe_id": "pr1", "verdict": "fail"}, follow_redirects=False)
    assert r.status_code in (302, 303) and len(s.list_gold_items()) == 1


def test_principles_page(tmp_path):
    db, s = _seed(tmp_path); s.set_calibrated("p1", 1); c = TestClient(create_app(db))
    assert c.get("/principles").status_code == 200
```

- [ ] **Step 2: Run** → FAIL (review routes are the stub).
- [ ] **Step 3: Implement** — replace the `register_review_routes` stub:

```python
from fastapi import Form
from fastapi.responses import RedirectResponse
from ..goldset import gold_from_feedback
from ..probes import grade_probe
import uuid

def register_review_routes(app, store):
    @app.get("/review", response_class=HTMLResponse)
    def review(request: Request):
        s = store()
        reviewable = s.list_reviewable()
        probes = [vm.probe_row(p) for p in s.list_probes(status="surfaced")]
        return app.state.templates.TemplateResponse("review.html",
            {"request": request, "reviewable": reviewable, "probes": probes})

    @app.post("/review/feedback")
    def post_feedback(job_id: str = Form(...), n: int = Form(...),
                      verdict: str = Form(...), note: str = Form("")):
        s = store()
        fid = "f_" + uuid.uuid4().hex[:10]
        s.add_feedback(fid, job_id, n, verdict, note=note)
        gold_from_feedback({"id": fid, "job_id": job_id, "n": n, "human_verdict": verdict}, s)
        return RedirectResponse("/review", status_code=303)

    @app.post("/review/grade")
    def post_grade(probe_id: str = Form(...), verdict: str = Form(...)):
        grade_probe(probe_id, verdict, store())
        return RedirectResponse("/review", status_code=303)

    @app.get("/principles", response_class=HTMLResponse)
    def principles(request: Request):
        s = store()
        summary = vm.principle_summary(s.list_active_principles())
        return app.state.templates.TemplateResponse("principles.html",
            {"request": request, "summary": summary, "stats": s.get_principle_stats()})
```

Templates: `review.html` (a table of reviewable iterations each with an inline feedback form posting to `/review/feedback`; a table of surfaced probes each with a grade form posting to `/review/grade`), `principles.html` (calibrated vs shaky lists + stats). Minimal HTML forms.

- [ ] **Step 4: Run** `pytest tests/test_dashboard_review.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(dashboard): review queues + feedback/grade + principles routes` & push.

---

### Task 5: `overseer dashboard` CLI

**Files:** Modify `overseer/cli.py`; Test `tests/test_cli.py` (extend).

**Interfaces:** `overseer dashboard [--db] [--port]` (default port 8000) — lazily `import uvicorn` and `from .dashboard.app import create_app` INSIDE the branch, then `uvicorn.run(create_app(args.db), host="127.0.0.1", port=args.port)`. No subscription guard (no model calls). Keep all existing branches intact.

- [ ] **Step 1: Failing test**

```python
# tests/test_cli.py (add)
def test_dashboard_cli_launches(tmp_path, monkeypatch):
    import overseer.cli as cli
    calls = {}
    import sys, types
    fake_uv = types.ModuleType("uvicorn")
    fake_uv.run = lambda app, host=None, port=None: calls.update(app=app, port=port)
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uv)
    rc = cli.main(["dashboard", "--db", str(tmp_path / "o.db"), "--port", "9123"])
    assert rc == 0 and calls["port"] == 9123 and calls["app"] is not None
```

- [ ] **Step 2: Run** → FAIL (no `dashboard` command).
- [ ] **Step 3: Implement** — register `p_dash = sub.add_parser("dashboard"); p_dash.add_argument("--db", default="overseer.db"); p_dash.add_argument("--port", type=int, default=8000)`. Branch:
```python
if args.cmd == "dashboard":
    import uvicorn
    from .dashboard.app import create_app
    uvicorn.run(create_app(args.db), host="127.0.0.1", port=args.port)
    return 0
```
(The test injects a fake `uvicorn` module so `import uvicorn` returns the fake; `create_app` is real but never served.)

- [ ] **Step 4: Run** `pytest -q` → full suite green.
- [ ] **Step 5: Commit** `feat(dashboard): overseer dashboard CLI command` & push.

---

## Verification
**Offline:** `.venv/bin/python -m pytest -q` — all green (store helpers, view_models, all routes via TestClient, CLI) without serving or network.
**Live (local):** `overseer dashboard --db /tmp/cub-ri2.db` → open http://127.0.0.1:8000 → see jobs, drill into a job's iterations, view `/review` (surfaced probes / reviewable iterations), submit a feedback + a grade, view `/principles` calibration rollup.

## Self-review notes
- Spec coverage: store helpers + WAL (T1); pure view models (T2); app factory + job board/detail (T3); review queues + feedback/grade + principles (T4); CLI (T5). Job-start gating + WebSockets + Postgres + auth = out of scope per spec.
- Lazy/contained FastAPI imports: dashboard package imports FastAPI; `overseer/__init__` and the core CLI branches do NOT import it at top level (the `dashboard` branch imports inside it) — existing offline suite unaffected (it imports `overseer.dashboard.*` only in the dashboard tests, which have fastapi installed via the dev extra).
- Reuses `gold_from_feedback`/`grade_probe`/`add_feedback`/`list_reviewable`/`list_probes` — no logic duplication.
- Backward-compat: additive store methods + WAL; full suite re-run each task.
