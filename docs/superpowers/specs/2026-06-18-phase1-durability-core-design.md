# Phase 1 — Durability Core (Design)

## Context
C-U-B's loop works and runs on the subscription, but it can't yet survive a crash on its own, run untended for hours, bound its own spend, or upgrade a persistent DB. This spec is the **foundation of Phase 1** — the other two Phase 1 tracks (FastAPI dashboard, cloud worker) build on the schema + semantics defined here, so it lands first, sequentially. Decisions below were settled in a parallel design pass. Repo `C-U-B/` (repo root), package `overseer`; runs on the Claude subscription (no API key); ~78 offline tests with a fake backend. Build sequence: **this → then dashboard + cloud in parallel.**

## Components & decisions

### 1. Schema migrations (fixes a found bug)
`Store` uses `CREATE TABLE IF NOT EXISTS`, so adding columns never migrates an existing persistent DB. Add a **`schema_migrations` table** + an ordered `_MIGRATIONS: dict[int, list[str]]` of `ALTER TABLE ADD COLUMN` statements applied in `Store.__init__` for versions above the current max. Rule: `ADD COLUMN` must be nullable or have a DEFAULT (SQLite constraint). Decision: hand-rolled versioned migrations (no Alembic dependency); never drop-and-recreate.

### 2. Crash-detection + auto-resume — **DB heartbeat/lease**
`jobs` gains `heartbeat_at` (and `pid` as supplementary info). `_loop` writes `update_heartbeat(job_id)` at the top of each iteration, and a **background daemon thread** updates it every ~30s *during* the (possibly hours-long) `worker_fn` call. `Store.recover_stale_jobs(stale_seconds=180)` flips any `status='running'` job whose `heartbeat_at` is older than the threshold to `status='interrupted'`. `overseer run` calls `recover_stale_jobs()` on startup (warns if any recovered); a new **`overseer recover`** command resumes all `interrupted` jobs. Chosen over PID-files (recycled, single-machine) and OS supervisors (laptop-only, untestable).

### 3. Mid-iteration checkpointing — **the git worktree IS the checkpoint**
The worker is one opaque Agent SDK call, but it edits a git worktree. On recovery, capture the worktree's current `git rev-parse HEAD` into a new `iterations.checkpoint_sha` (+`checkpoint_at`). On resume, if the latest iteration has a `checkpoint_sha`, resume **at that same `n`** and prepend the partial diff to the worker prompt ("A previous run was interrupted mid-iteration; the worktree already contains this partial work — build on it, don't restart"). No SDK hooks / tool-replay (the SDK doesn't expose stable tool-event structure). Soft checkpoint = a head start, not a replay.

### 4. Run-for-hours
- **Per-iteration wall-clock timeout:** wrap `worker_fn` in a `concurrent.futures.ThreadPoolExecutor` with `future.result(timeout=...)`; on `TimeoutError`, commit whatever the worktree has, record a checkpoint, and continue/escalate (never hang).
- **Per-job wall-clock ceiling:** record `start = time.monotonic()`; at the top of each iteration, if elapsed > ceiling → `escalated`.
- **Liveness:** `heartbeat_at` doubles as "last seen" for the dashboard.
- Phase 1 `overseer run` stays a foreground process (document `tmux`/`nohup`); true daemonization is the cloud-worker track.

### 5. Cost / iteration ceilings (honest about the subscription)
No per-token meter exists on the subscription, so cost ≈ **wall-clock + turns**. Enforce wall-clock ceilings (above) and expose `max_turns_per_iteration` (threads `Brief → run_job → _loop → worker_fn → AgentSdkBackend(max_turns=…)`, which we already control). Exact turn/token counting needs SDK hooks — **deferred** (record `turn_count` column for later; wall-clock is the Phase-1 safety net).

## Data model (migration v1)
- `schema_migrations(version INTEGER PRIMARY KEY, applied_at REAL)`.
- `jobs` += `pid INTEGER`, `heartbeat_at REAL`, `max_wall_seconds REAL`, `max_wall_seconds_total REAL`, `max_turns_per_iteration INTEGER`, `turn_count INTEGER DEFAULT 0`.
- `iterations` += `checkpoint_sha TEXT`, `checkpoint_at REAL`.
- New `Store` methods: the migration runner; `update_heartbeat`, `recover_stale_jobs`, `list_resumable`, `set_iteration_checkpoint`, `increment_turn_count`.

## Brief (all new fields optional, default None → unchanged behavior)
`max_wall_seconds_per_iteration`, `max_wall_seconds_total`, `max_turns_per_iteration`.

## Integration points
- `overseer/store.py` — migration framework + columns + methods (this track OWNS store schema/migrations; reserve migration version 1).
- `overseer/orchestrator.py` — `_loop` heartbeat thread + timeout wrapper + ceiling checks; `resume_job` checkpoint-aware (`start_n = latest.n` when `checkpoint_sha` set, with partial-diff prompt; else `latest.n + 1`).
- `overseer/brief.py` — new optional fields.
- `overseer/cli.py` — `recover` subcommand; `recover_stale_jobs()` on `run` startup.
- `overseer/claude_backend.py` — `max_turns` already a param; thread it from the brief.

## Error handling
- Worktree gone at recovery → checkpoint capture silently leaves `checkpoint_sha=NULL` (resume restarts that iteration cleanly).
- Heartbeat thread is a plain `threading.Thread` doing SQLite writes (safe; `_collect_text` blocks the main thread in `asyncio.run`).
- Migrations idempotent (record applied versions; re-open is a no-op).

## Testing (all offline)
Manipulate `heartbeat_at` directly to test stale-recovery; real git fixtures for checkpoint capture/resume; inject `max_wall_seconds_per_iteration=0.001` + a slow fake `worker_fn` for the timeout path; a fake `store` recording `update_heartbeat` for the heartbeat-thread test; open an old-schema DB then reopen with the new `Store` and assert migrated columns exist. Backward-compat: every new column/param defaulted → existing ~78 tests stay green.

## Out of scope (other Phase 1 tracks / later)
Cloud worker (separate track, depends on this schema being migrate-able) · FastAPI dashboard (separate track) · exact turn/token counting · daemonization (cloud track).

## Shared-file note for the parallel tracks
This track owns `store.py` migrations (version 1). Dashboard adds only **read** helpers + a `dashboard` subcommand; cloud worker adds `import_iterations` + a `remote_target_repo` brief field + migration **version 2**. Both build in worktrees off the commit where this track lands.
