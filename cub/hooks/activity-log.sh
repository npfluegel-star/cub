#!/usr/bin/env bash
# activity-log.sh — FAIL-SAFE hook: logs a work-activity event to the home-level
# activity DB on Stop (session/turn end), then runs `cub maintain` (autonomous
# cadence: bandit refit + confidence calibrator).
#
# FAIL-SAFE contract (mirrors session-start.sh + verify-nudge.sh):
#   - `command -v cub` guard: if cub is not on PATH, exit 0 silently
#   - Any error → exit 0 (never breaks the session)
#   - stdout is EITHER empty (default / no active program / any error) OR a single
#     well-formed non-blocking {"hookSpecificOutput":{"hookEventName":"Stop",
#     "additionalContext":...}} payload (T3 program-status guidance) built via
#     python3 json.dumps — never partial/invalid JSON, never a blocking decision
#   - If capture-level is "off", cub activity-add handles that and returns captured=false
#   - `cub maintain` is FAIL-SAFE: all output to /dev/null; exit 0 always;
#     never blocks the session; may no-op when too few new outcomes
#
# T3 EXTENSION — optional program-status guidance (CONSERVATIVE + FAIL-SAFE):
#   When a cub program is ACTIVE for the cwd (detectable via program-list on
#   cub.db in the project dir), emits a SHORT non-blocking additionalContext
#   line like:
#     cub program <id>: <N> open, <M> escalated, <K> data-requests — COMPLETE|in progress
#   as VALID JSON: {"hookSpecificOutput":{"hookEventName":"Stop","additionalContext":"..."}}
#
#   HARD REQUIREMENTS:
#   - exit 0 ALWAYS (even on any error)
#   - if cub absent / no cub.db / no active program / ANY error → emit EMPTY stdout
#   - JSON built with python3 json.dumps, never string interpolation
#   - must NOT block
#   - coexists with /goal Stop hook (both exit 0, /goal hook does its own output)
#   - silent unless a program is active (no per-turn context bloat)
#
# Usage: invoked by Claude Code on Stop.
# Env:
#   CLAUDE_PROJECT_DIR — the project directory (supplied by Claude Code)
#   CUB_ACTIVITY_DB   — override the home-level activity DB path (optional)
#   CUB_REVIEW_DB     — override the home-level review DB path (optional)
#   CUB_DB            — override the per-project cub.db path (optional)

command -v cub >/dev/null 2>&1 || exit 0

dir="${CLAUDE_PROJECT_DIR:-$PWD}"
session_id="${CLAUDE_SESSION_ID:-}"

# Log the session stop event; redirect stderr so no noise leaks out.
# --event-type session marks this as a session lifecycle event.
# --project and --session-id let the watcher correlate events to a project/session.
# --summary is a brief human-readable marker.
# exit 0 on any failure so the hook never breaks the session.
cub activity-add \
  --event-type session \
  --project "${dir}" \
  ${session_id:+--session-id "${session_id}"} \
  --summary "session stop" \
  >/dev/null 2>&1 || true

# Run autonomous maintenance (bandit refit + confidence calibrator).
# FAIL-SAFE: all output to /dev/null; exit 0 always; may no-op when too few new outcomes.
# GUARDRAILS: never trains reward model; never promotes; never writes gold.
cub maintain >/dev/null 2>&1 || true

# ── T3: optional program-status guidance ────────────────────────────────────
# Only emits when a cub program is ACTIVE for the cwd. Silent otherwise.
# Entirely fail-safe: any error → no output, exit 0.

_db="${CUB_DB:-${dir}/cub.db}"
if [ -f "$_db" ] && command -v cub >/dev/null 2>&1; then
  # Get first active program (fail-safe: empty/error → no output)
  _programs_json="$(cub program-list --db "$_db" --status active 2>/dev/null)" || _programs_json="[]"
  _pid="$(python3 -c '
import json, sys
try:
    progs = json.loads(sys.argv[1])
    if progs:
        print(progs[0]["program_id"])
except Exception:
    pass
' "$_programs_json" 2>/dev/null)" || _pid=""

  if [ -n "$_pid" ]; then
    # Get program status (fail-safe: error → no output)
    _status_json="$(cub program-status --db "$_db" --id "$_pid" 2>/dev/null)" || _status_json=""
    if [ -n "$_status_json" ]; then
      # Build well-formed JSON with python3 json.dumps (never string interpolation)
      _out="$(python3 -c '
import json, sys
try:
    s = json.loads(sys.argv[1])
    pid = s.get("program_id", "")
    open_q = len(s.get("open_questions") or [])
    esc = s.get("escalated_unresolved", 0)
    dr = s.get("data_requests_pending", 0)
    terminal = s.get("terminal", False)
    state = "COMPLETE" if terminal else "in progress"
    msg = f"cub program {pid}: {open_q} open, {esc} escalated, {dr} data-requests — {state}"
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": msg}}))
except Exception:
    pass
' "$_status_json" 2>/dev/null)" || _out=""
      if [ -n "$_out" ]; then
        printf '%s\n' "$_out"
      fi
    fi
  fi
fi

exit 0
