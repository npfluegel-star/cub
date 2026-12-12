# Boom 1 — Proactive Briefing (Initiative) — Design

## Problem
cub is entirely pull-based: it has rich queryable state (escalated/blocked jobs, pending audits, pending
crosscheck adjudications, reviewable iterations, undistilled feedback, surfaced probes, metric drift, session
`next_action`, ready portfolio jobs, project memory) but NOTHING surfaces it. The user must remember to check.
Turn cub from a tool you invoke into an agent that tells you what needs you and what it would do next.

## Mechanism
1. **`cub briefing --db [--project] [--json]`** (deterministic, pure-local) — scan state and synthesize a
   prioritized, capped briefing with three sections:
   - **needs_you** (human-judgment required, ranked by stakes): escalated jobs; pending crosscheck
     adjudications (`list_crosscheck(disagreements_only, unadjudicated_only)`); `pending_audit` dataset examples;
     reviewable iterations (`list_reviewable`); undistilled feedback (`list_feedback(only_undistilled=True)`);
     surfaced probes (`list_probes(status=surfaced)`); metric drift/regression (via `_drift`/trend on
     `list_snapshots`).
   - **could_do_next** (cub could act): portfolio `ready` jobs (`ready_jobs`/`portfolio`); session `next_action`
     (`get_session_state`); memory-suggested follow-ups.
   - **health**: agreement, audit_rate, critic value_rate, memory_count, trend direction (from
     `_compute_snapshot_metrics` + trend).
   Each item: a one-line summary + a count; sections capped (e.g. top 5 each) so the briefing stays short.
   Output json (structured) + text (a scannable "⚠ N need you · M ready · health …" block).
2. **SessionStart hook surfaces it:** extend `cub/hooks/session-start.sh` to ALSO run `cub briefing --json` and
   emit a short one-line summary ("⚠ 3 items need you, 2 ready to run — run /cub-briefing") as additionalContext
   (fail-safe: exit 0 on any error/empty, like the existing state-get path). So every session opens with awareness.
3. **`/cub-briefing` command** — runs `cub briefing` and presents the full briefing.
4. **Dashboard inbox:** add a `/inbox` route + template to the existing FastAPI dashboard
   (overseer/dashboard/routes.py + templates) showing needs_you / could_do_next / health for the db.
5. **Scheduled driving (doc):** document using the harness `/schedule` (cloud cron) or `/loop` to run
   `/cub-briefing` (or auto-drive `ready` jobs via `/cub-portfolio`) on a cadence — harness-level, so a
   documented pattern in the command, not new cub code.

## Reuse
All store reads (portfolio/ready_jobs, list_reviewable, list_crosscheck, list_feedback, list_probes,
list_snapshots, get_session_state, list_memory), `_compute_snapshot_metrics` + `_drift`; the fail-safe hook
pattern in session-start.sh; the FastAPI dashboard (routes.py + templates); the `_p(json)` + command patterns.

## Error handling / scoping
- Pure-local, deterministic (no network). Empty state → empty sections, no crash. The hook stays fail-safe
  (exit 0 silently on any error) so it can never break a session.
- Scoped per db (and per project for session/memory). The briefing is over one db (the project's cub.db).

## Testing
- `cub briefing --json`: on seeded state, needs_you/could_do_next/health populated correctly; prioritization +
  caps; empty db → empty sections, no crash. (TDD.)
- Hook: emits a briefing line, fail-safe on error. `/cub-briefing` command + manifest (14 commands).
- Dashboard `/inbox` route renders the sections.
- Live: seed varied state → `cub briefing` surfaces the right items + the hook one-liner.

## Out of scope
True background daemon (a plugin can't run one; recurring driving uses the harness scheduler). Auto-acting
without human review (briefing SURFACES + optionally drives `ready` jobs on explicit schedule; it never
auto-grades or auto-sends). Chief-of-staff cross-project triage (Tier-3, later).
