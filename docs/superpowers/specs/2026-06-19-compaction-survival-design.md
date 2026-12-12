# Compaction / Session-State Survival (Design)

## Context
CUB's value is the **working stability of long Claude Code / Cowork runs**. The biggest remaining gap: a
long agentic run loses its thread when context **compacts** (or the session resets). The fix — proven by
how this very project survived dozens of compactions via durable ledgers + memory + a SessionStart hook — is
a first-class, automatic **session-state survival** mechanism in the `cub` plugin: persist the working state
durably, and **re-inject it on every reset (including compaction)** so the agent picks up exactly where it
left off. Part of the stability roadmap (after the convergence reviewer); ops/connectors remain out.

## The mechanism — a SessionStart hook
Claude Code's `SessionStart` hook fires on matcher `startup | resume | clear | compact` (verified: the
superpowers plugin uses exactly this). So a `cub` SessionStart hook can, on **compaction** and other resets,
read the project's durable session-state and emit it as `additionalContext` — restoring goal/plan/decisions/
progress/next-action into the fresh context. This makes long runs *recover their thread*; it does not prevent
compaction (an honest scoping line).

## Components
1. **`cub state` CLI (deterministic, pure-local).** A structured session-state record per **project (cwd
   key)**: `{project, goal, plan (checklist items with done flags), decisions[], current_focus, next_action,
   status (active|done), updated_at}`. Subcommands:
   - `state-set --project <path> [--goal --current-focus --next-action --status]` (upsert the record).
   - `state-plan-add` / `state-plan-check` (append a checklist item / mark one done).
   - `state-decision-add --project --text` (append a decision).
   - `state-get --project [--format text|json]` (read; `text` = the hook's injection blob).
   - `state-list` (active projects). Stored in the existing SQLite store (migration v4: `session_state` +
   `session_plan` tables) — no Claude/network.
2. **`cub` SessionStart hook** (`cub/hooks/hooks.json` + a small script). On `startup|resume|compact`: detect
   the project (cwd), and if there's an **active** (`status='active'`) session-state for it, print the
   `state-get --format text` blob as `additionalContext`. **Only injects when an unfinished task exists for
   this cwd** → no stale/noise injection into unrelated sessions. Fast, read-only, never errors the session
   (exits 0 with empty context on any failure).
3. **`cub-session` skill.** The discipline: at the start of a long task, `cub state-set` the goal + plan; as
   work proceeds, `state-plan-check` / `state-decision-add` / update `current_focus`+`next_action`; on finish,
   `state-set --status done`. Keeps the record current so it's accurate **when** compaction hits. (The
   orchestrator already persists cub-*job* state; this generalizes to any long task, cub-driven or not.)
4. **`/cub-resume` command** — manual backup trigger: print/ingest the current project's session-state on
   demand (same blob the hook injects).

## Data flow
agent works → `cub state-*` keeps the durable record current → context **compacts** → SessionStart(compact)
hook fires → reads `cub state-get --format text` for this cwd → injects it → agent resumes with goal/plan/
progress/next intact. All state in the SQLite store the dashboard already reads.

## Error handling & scoping
- Hook is **fail-safe**: any error → exit 0 + empty `additionalContext` (never breaks a session).
- **Project-scoped** by cwd; injects only `status='active'` records → no cross-project noise; one active record
  per project (latest wins).
- Pure-local CLI (no Claude/network); the hook is a tiny deterministic script.
- Stale guard: `state-list`/`state-get` expose `updated_at` so a very old record can be surfaced as "stale?"
  rather than blindly trusted.

## Surface portability
- **Claude Code (CLI):** SessionStart hooks + `compact` matcher are verified-supported → primary target.
- **Claude Cowork (desktop):** whether it loads plugin hooks is **UNVERIFIED** — verify during build; if it
  doesn't, the `cub state` files + `/cub-resume` still work manually there (state is portable; only the
  *auto* re-injection is hook-dependent).

## Testing
- **Deterministic `cub state` CLI:** offline unit tests — migration v4; set/get/plan-add/plan-check/decision-
  add/state-list; `state-get --format text` blob shape; project-scoping; active-vs-done filtering. No Claude.
- **Hook script:** unit-test it as a plain script — given a cwd with an active record → prints the blob as
  additionalContext JSON; given none → empty/exit 0; given a thrown error → exit 0 (fail-safe).
- **Live (Claude Code):** set a session-state, trigger a reset/compaction, confirm the hook re-injects it.
  (Cowork: verify hook firing; fall back to `/cub-resume` if not.)

## Out of scope
Preventing compaction (not possible) · cross-machine state sync · the ops/connector work · unattended-cloud.
