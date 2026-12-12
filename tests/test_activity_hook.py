# tests/test_activity_hook.py
"""
Tests for cub/hooks/activity-log.sh — the Stop activity-logging hook.

Mirrors the subprocess invocation pattern from test_session_hook.py and
test_verify_nudge.py. Uses $CUB_ACTIVITY_DB pointed at a tmp path so the
real ~/.cub is NEVER touched.
"""
import json, os, subprocess, sys, pathlib, shutil

import pytest

if shutil.which("cub") is None:
    pytest.skip("cub not on PATH", allow_module_level=True)

ACTIVITY_HOOK = str(pathlib.Path("cub/hooks/activity-log.sh").resolve())


def _env(proj, activity_db):
    """Build a subprocess env with cub on PATH, tmp activity DB, and a project dir."""
    e = dict(os.environ)
    e["CLAUDE_PROJECT_DIR"] = proj
    e["CUB_ACTIVITY_DB"] = activity_db
    # Ensure the venv cub is found first
    e["PATH"] = str(pathlib.Path(sys.executable).parent) + os.pathsep + e.get("PATH", "")
    return e


# ---------------------------------------------------------------------------
# Fail-safe: cub not on PATH → exit 0, no output
# ---------------------------------------------------------------------------

def test_activity_hook_no_cub_on_path_exits_0(tmp_path):
    """When cub is not on PATH, hook exits 0 with no stdout (fail-safe guard)."""
    activity_db = str(tmp_path / "activity.db")
    e = dict(os.environ)
    # Build a PATH that has system dirs (for bash/sh/python) but NOT the directory
    # containing the `cub` binary — so the `command -v cub` guard fires.
    cub_path = shutil.which("cub") or ""
    cub_dir = os.path.dirname(cub_path) if cub_path else ""
    # Keep only standard system PATH entries that do not contain cub
    safe_dirs = [d for d in ["/bin", "/usr/bin", "/usr/local/bin"] if d != cub_dir]
    e["PATH"] = os.pathsep.join(safe_dirs)
    e["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    e["CUB_ACTIVITY_DB"] = activity_db

    r = subprocess.run(
        ["bash", ACTIVITY_HOOK],
        env=e,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"hook must exit 0 when cub not on PATH; stderr={r.stderr}"
    assert r.stdout == "", f"hook must produce no stdout; got: {r.stdout!r}"


# ---------------------------------------------------------------------------
# With cub + tmp activity DB → logs a session event, exit 0
# ---------------------------------------------------------------------------

def test_activity_hook_logs_session_event(tmp_path):
    """With cub on PATH and a tmp CUB_ACTIVITY_DB, hook logs a session event and exits 0."""
    activity_db = str(tmp_path / "activity.db")
    proj = str(tmp_path / "myproject")

    r = subprocess.run(
        ["bash", ACTIVITY_HOOK],
        env=_env(proj, activity_db),
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"

    # Activity DB should have been created and contain a session event
    from overseer.store import Store
    s = Store(activity_db)
    rows = s.list_activity_events(event_type="session")
    assert len(rows) >= 1, "hook must have logged at least one session event"
    row = rows[0]
    assert row["event_type"] == "session"
    assert row["project"] == proj


# ---------------------------------------------------------------------------
# Stdout is empty (Stop hooks must not produce hook-protocol JSON)
# ---------------------------------------------------------------------------

def test_activity_hook_stdout_empty_or_benign(tmp_path):
    """Stop hook must produce empty stdout (no output that would break the session)."""
    activity_db = str(tmp_path / "activity.db")
    proj = str(tmp_path)

    r = subprocess.run(
        ["bash", ACTIVITY_HOOK],
        env=_env(proj, activity_db),
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
    # Stdout must be empty for Stop hooks (they must not emit hook protocol JSON)
    assert r.stdout == "", f"Stop hook must produce empty stdout; got: {r.stdout!r}"


# ---------------------------------------------------------------------------
# Capture-level off → cub activity-add returns captured=false, hook still exits 0
# ---------------------------------------------------------------------------

def test_activity_hook_capture_off_exits_0(tmp_path):
    """When capture-level is off, cub activity-add is a no-op; hook still exits 0 silently."""
    activity_db = str(tmp_path / "activity.db")
    proj = str(tmp_path)

    # Set capture level to off using the CLI
    from tests.test_cli_core import _run
    old = os.environ.get("CUB_ACTIVITY_DB")
    try:
        os.environ["CUB_ACTIVITY_DB"] = activity_db
        _run(["activity-config", "--db", activity_db, "--set", "off"])
    finally:
        if old is not None:
            os.environ["CUB_ACTIVITY_DB"] = old
        elif "CUB_ACTIVITY_DB" in os.environ:
            del os.environ["CUB_ACTIVITY_DB"]

    r = subprocess.run(
        ["bash", ACTIVITY_HOOK],
        env=_env(proj, activity_db),
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"hook must exit 0 even when capture is off; stderr={r.stderr}"
    assert r.stdout == "", f"hook must produce no stdout; got: {r.stdout!r}"

    # No events captured when level is off
    from overseer.store import Store
    s = Store(activity_db)
    rows = s.list_activity_events()
    assert rows == [], "no events should be stored when capture-level is off"


# ---------------------------------------------------------------------------
# hooks.json structural tests
# ---------------------------------------------------------------------------

def test_hooks_json_registers_stop_activity_log():
    """hooks.json must register Stop → activity-log.sh."""
    j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
    assert "Stop" in j["hooks"], "hooks.json must have a Stop key"
    cmds = [h["command"] for h in j["hooks"]["Stop"][0]["hooks"]]
    assert any("activity-log.sh" in c for c in cmds), (
        "Stop hook must reference activity-log.sh"
    )


def test_hooks_json_keeps_session_start(tmp_path):
    """hooks.json must still have SessionStart → session-start.sh."""
    j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
    assert "SessionStart" in j["hooks"], "hooks.json must still have SessionStart"
    cmds = [h["command"] for h in j["hooks"]["SessionStart"][0]["hooks"]]
    assert any("session-start.sh" in c for c in cmds), (
        "SessionStart hook must still reference session-start.sh"
    )


def test_hooks_json_keeps_user_prompt_submit(tmp_path):
    """hooks.json must still have UserPromptSubmit → verify-nudge.sh."""
    j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
    assert "UserPromptSubmit" in j["hooks"], "hooks.json must still have UserPromptSubmit"
    cmds = [h["command"] for h in j["hooks"]["UserPromptSubmit"][0]["hooks"]]
    assert any("verify-nudge.sh" in c for c in cmds), (
        "UserPromptSubmit hook must still reference verify-nudge.sh"
    )


# ---------------------------------------------------------------------------
# activity-log.sh structural / fail-safe text checks
# ---------------------------------------------------------------------------

def test_activity_hook_has_cub_command_guard():
    """activity-log.sh must have the fail-safe 'command -v cub' guard."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    assert "command -v cub >/dev/null 2>&1 || exit 0" in body, (
        "activity-log.sh must have fail-safe: command -v cub >/dev/null 2>&1 || exit 0"
    )


def test_activity_hook_has_exit_0():
    """activity-log.sh must always end with exit 0."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    assert "exit 0" in body, "activity-log.sh must have exit 0"


def test_activity_hook_calls_activity_add():
    """activity-log.sh must call 'cub activity-add'."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    assert "cub activity-add" in body, "activity-log.sh must call cub activity-add"


def test_activity_hook_event_type_session():
    """activity-log.sh must log event_type=session."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    assert "--event-type session" in body, (
        "activity-log.sh must use --event-type session"
    )


def test_activity_hook_uses_claude_project_dir():
    """activity-log.sh must use CLAUDE_PROJECT_DIR as --project."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    assert "CLAUDE_PROJECT_DIR" in body, (
        "activity-log.sh must reference CLAUDE_PROJECT_DIR for --project"
    )


def test_activity_hook_redirects_cub_output():
    """activity-log.sh must redirect cub activity-add stdout/stderr so it cannot pollute the session."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    # Must redirect at least stdout (>/dev/null) to keep Stop hook output clean
    assert ">/dev/null" in body, (
        "activity-log.sh must redirect cub activity-add output to /dev/null"
    )


# ---------------------------------------------------------------------------
# orchestrator SKILL.md structural checks
# ---------------------------------------------------------------------------

def test_orchestrator_skill_logs_job_done_on_pass():
    """cub-orchestrator SKILL.md done block must call cub activity-add --event-type job_done
    with --outcome passed."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "cub activity-add" in body, (
        "cub-orchestrator SKILL.md must call cub activity-add"
    )
    assert "--event-type job_done" in body, (
        "cub-orchestrator SKILL.md must use --event-type job_done"
    )
    assert "--outcome passed" in body, (
        "cub-orchestrator SKILL.md must include --outcome passed"
    )


def test_orchestrator_skill_logs_job_done_on_escalate():
    """cub-orchestrator SKILL.md escalation blocks must call cub activity-add --outcome escalated."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "--outcome escalated" in body, (
        "cub-orchestrator SKILL.md must include --outcome escalated"
    )


def test_orchestrator_skill_activity_add_uses_task_type():
    """cub-orchestrator SKILL.md activity-add calls must pass --task-type."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    import re
    # Find a cub activity-add block and confirm --task-type is present
    assert "--task-type" in body, (
        "cub-orchestrator SKILL.md activity-add must use --task-type"
    )


def test_orchestrator_skill_activity_add_uses_project():
    """cub-orchestrator SKILL.md activity-add calls must pass --project."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # Find activity-add blocks and check --project is present
    import re
    blocks = list(re.finditer(r"cub activity-add(.*?)```", body, re.DOTALL))
    assert blocks, "must have at least one cub activity-add block"
    combined = " ".join(m.group(0) for m in blocks)
    assert "--project" in combined, (
        "cub-orchestrator SKILL.md activity-add must pass --project"
    )


# ---------------------------------------------------------------------------
# program-orchestrator SKILL.md structural checks
# ---------------------------------------------------------------------------

def test_program_orchestrator_skill_logs_program_done():
    """cub-program-orchestrator SKILL.md must call cub activity-add --event-type program_done
    on program completion."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert "cub activity-add" in body, (
        "cub-program-orchestrator SKILL.md must call cub activity-add"
    )
    assert "--event-type program_done" in body, (
        "cub-program-orchestrator SKILL.md must use --event-type program_done"
    )


def test_program_orchestrator_cowork_activity_note():
    """cub-program-orchestrator SKILL.md must document that Cowork activity capture
    comes from the cub command completions (not the Stop hook)."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    # Must mention that hooks are Claude-Code-only AND that activity comes from skill completions
    assert "Claude-Code-only" in body or "Claude Code" in body, (
        "program-orchestrator SKILL.md must note that Stop hook is Claude-Code-only"
    )
    assert "activity" in body.lower(), (
        "program-orchestrator SKILL.md must mention activity capture context for Cowork"
    )
