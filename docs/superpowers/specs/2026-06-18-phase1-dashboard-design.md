# Phase 1 — Job-Board Dashboard (Design)

## Context
The durability core landed; cloud worker is deferred. The dashboard is the remaining Phase 1 track and the surface Reviewer Intelligence was built toward: a place to **watch jobs** (status/iterations/verdicts/heartbeat) and **work the RI queues** (review surfaced iterations + probes, grade them, see per-principle calibration). Repo `C-U-B/` (repo root), package `overseer`; SQLite `Store` already holds everything; ~95 offline tests. Chosen surface (design pass): **FastAPI + server-rendered HTML** — browser tab fits watching long untended runs, Railway-deployable (makes the per-coworker future a deploy config), and it imports `Store` directly so the data layer is reused. Build in the main repo (cloud track deferred → no parallel worktrees).

## Scope (v1)
Read + the existing RI write-actions (feedback, grade). **Job-start/end GATING is deferred** — v1 does not hold/launch jobs from the UI (that would touch the orchestrator); the human still uses `overseer run` in a terminal. No WebSockets — a `<meta refresh>` gives live-enough polling.

## Architecture
```
overseer/dashboard/
  __init__.py
  app.py            # create_app(db_path) -> FastAPI; mounts routes + Jinja2 env
  view_models.py    # PURE, offline-testable transforms (raw Store dicts -> display dicts)
  routes.py         # thin route handlers calling Store + view_models, rendering templates
  templates/        # base.html, jobs.html, job_detail.html, review.html, principles.html
overseer/store.py   # + list_jobs(status=None), get_principle_stats(); WAL pragma
overseer/cli.py     # + `overseer dashboard [--db] [--port]`  (uvicorn.run(create_app(db)))
```
- `create_app(db_path)` is a **factory** taking the db path → tests instantiate with a tmp db via FastAPI `TestClient`, no network.
- `view_models.py` is the offline-testable core (pure functions over dicts): `job_row`, `iteration_row`, `probe_row`, `principle_summary` — derive display fields (iteration_count, confidence_display, needs_attention, disagreement_flag, calibrated/shaky split).
- Routes are thin: call 1-2 Store methods → view_models → render template. POST routes call existing `store.add_feedback`/`gold_from_feedback` and `grade_probe`, then redirect.

## Routes
- `GET /` — job board: `store.list_jobs()` → `job_row`s (status, iterations, heartbeat "last seen", needs_attention). `<meta refresh>` for live-ish.
- `GET /jobs/{job_id}` — detail: header + `get_iterations` (verdict, confidence, diff in `<pre>`).
- `GET /review` — RI queues: `list_reviewable()` (needs_review pinned) + `list_probes(status='surfaced')`.
- `POST /review/feedback` — `{job_id,n,verdict,note}` → `add_feedback` + `gold_from_feedback` → redirect `/review`.
- `POST /review/grade` — `{probe_id,verdict}` → `grade_probe` → redirect `/review`.
- `GET /principles` — calibration rollup via `get_principle_stats()` + `principle_summary` (calibrated vs shaky = `calibrated==0 and clean_streak < CLEAN_STREAK_TARGET`).

## Store additions (read-only + 1 pragma; no schema change)
- `list_jobs(status=None) -> list[dict]` — all jobs `ORDER BY updated_at DESC`, optional status filter.
- `get_principle_stats() -> dict` — `{calibrated, shaky, total_active}` from one grouped query.
- `Store.__init__`: set `PRAGMA journal_mode=WAL` so the dashboard reads while the orchestrator writes.

## Dependencies
Add `fastapi`, `uvicorn`, `jinja2` to `pyproject.toml`. Import them **lazily inside `create_app`/the `dashboard` CLI branch** so the rest of the package + the offline unit suite don't require them unless the dashboard is used — EXCEPT the route tests need FastAPI's TestClient, so add `fastapi`+`httpx` to the `dev` extra and import within the dashboard package (the package import may require fastapi; keep dashboard imports out of `overseer/__init__` top-level so `overseer run` etc. don't need fastapi).

## Error handling
- Jinja2 autoescape ON; render `diff` in `<pre>` (it's arbitrary text).
- Unknown `job_id`/`probe_id` → 404 page, not a traceback.
- Concurrency: WAL mode lets reads not block the orchestrator's writes; short `sqlite3` busy timeout.

## Testing (offline)
- `view_models.py`: pure unit tests over fixture dicts (no Store, no HTTP) — the core logic.
- Routes: FastAPI `TestClient` + a `tmp_path` Store seeded via `Store` methods; assert 200 + key content (job ids, verdicts, probe ids appear); POST feedback/grade then GET asserts the item left the queue.
- `dashboard` CLI: monkeypatch `uvicorn.run`; assert called with the factory + port.
- Backward-compat: dashboard imports stay out of `overseer/__init__`; existing ~95 tests untouched and green.

## Deployment (documented, not built in v1)
Railway: `overseer dashboard --db $DB_PATH --port $PORT` with the SQLite file on a Railway volume (WAL on). Vercel is a poor fit (ephemeral FS). The per-coworker future = a deployed instance per user (or a later Postgres `Store` backend behind the same interface).

## Out of scope (later)
Job-start/end gating from the UI · WebSocket/SSE live updates · Postgres backend · auth/multi-tenant · the per-principle calibration *dashboard* beyond the simple rollup.
