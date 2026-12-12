# tests/test_goal_stop_status.py
"""
T3 + T4 tests: program-status guidance in the Stop hook + docs/CUB-GOAL.md.

T3 tests verify:
  - activity-log.sh with NO active program → empty stdout, exit 0 (regression)
  - activity-log.sh with ACTIVE program → valid JSON with hookSpecificOutput.additionalContext
    mentioning the program_id; exit 0
  - fail-safe: no cub on PATH → exit 0, empty stdout
  - emitted JSON is well-formed (parseable by json.loads) in all cases

T4 tests verify:
  - docs/CUB-GOAL.md exists and covers the required boundary/markers/guardrails sections
  - README.md links to docs/CUB-GOAL.md

Never touches real ~/.cub — uses CUB_ACTIVITY_DB + CUB_DB env overrides to tmp paths.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

from overseer.store import Store

ACTIVITY_HOOK = str(pathlib.Path("cub/hooks/activity-log.sh").resolve())
DOCS_GOAL_MD = pathlib.Path("docs/CUB-GOAL.md")
README_MD = pathlib.Path("README.md")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _env_with_cub(proj: str, activity_db: str, cub_db: str | None = None) -> dict:
    """Build subprocess env with cub on PATH + tmp DBs. Never touches ~/.cub."""
    e = dict(os.environ)
    e["CLAUDE_PROJECT_DIR"] = proj
    e["CUB_ACTIVITY_DB"] = activity_db
    # Ensure the venv cub is found first
    e["PATH"] = str(pathlib.Path(sys.executable).parent) + os.pathsep + e.get("PATH", "")
    if cub_db is not None:
        e["CUB_DB"] = cub_db
    else:
        # Point CUB_DB at a non-existent path so no program is found
        e["CUB_DB"] = str(pathlib.Path(proj) / "cub.db")
    return e


def _env_no_cub(proj: str, activity_db: str) -> dict:
    """Build subprocess env WITHOUT cub on PATH (fail-safe guard fires)."""
    e = dict(os.environ)
    cub_path = shutil.which("cub") or ""
    cub_dir = os.path.dirname(cub_path) if cub_path else ""
    # Keep only standard system dirs that definitely don't have cub
    safe_dirs = [d for d in ["/bin", "/usr/bin", "/usr/local/bin"] if d != cub_dir]
    e["PATH"] = os.pathsep.join(safe_dirs)
    e["CLAUDE_PROJECT_DIR"] = proj
    e["CUB_ACTIVITY_DB"] = activity_db
    return e


def _seed_active_program(db_path: str, program_id: str = "test-prog-stop") -> str:
    """Seed an active program in a tmp Store; return the program_id."""
    s = Store(db_path)
    s.create_program(program_id, question="Test question?", field="Testing", kind="research")
    s.update_program(program_id, open_questions=["Q1", "Q2"])
    return program_id


# ---------------------------------------------------------------------------
# T3-A: No active program → empty stdout, exit 0 (regression)
# ---------------------------------------------------------------------------

class TestStopHookNoActiveProgram:
    """When no program is active, the hook must stay silent (empty stdout, exit 0)."""

    def test_no_active_program_empty_stdout(self, tmp_path):
        """No cub.db in project dir → hook emits empty stdout (unchanged behavior)."""
        proj = str(tmp_path / "myproject")
        os.makedirs(proj, exist_ok=True)
        activity_db = str(tmp_path / "act.db")
        # CUB_DB points at a non-existent file → no program found
        e = _env_with_cub(proj, activity_db)
        # Ensure no cub.db exists
        assert not pathlib.Path(e["CUB_DB"]).exists()

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
        assert r.stdout == "", f"stdout must be empty when no active program; got: {r.stdout!r}"

    def test_no_active_program_with_empty_db_empty_stdout(self, tmp_path):
        """cub.db exists but has no active programs → empty stdout."""
        proj = str(tmp_path / "myproject")
        os.makedirs(proj, exist_ok=True)
        activity_db = str(tmp_path / "act.db")
        cub_db = str(tmp_path / "cub.db")
        # Create a store with NO programs
        Store(cub_db)  # just initializes schema, no programs

        e = _env_with_cub(proj, activity_db, cub_db=cub_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
        assert r.stdout == "", f"stdout must be empty when no active programs; got: {r.stdout!r}"

    def test_no_active_program_exit_0_always(self, tmp_path):
        """Exit code is 0 even with no db, no program."""
        proj = str(tmp_path)
        activity_db = str(tmp_path / "act2.db")
        e = _env_with_cub(proj, activity_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0


# ---------------------------------------------------------------------------
# T3-B: Active program → valid JSON with additionalContext, exit 0
# ---------------------------------------------------------------------------

class TestStopHookActiveProgram:
    """When a program is active, the hook must emit valid JSON with additionalContext."""

    def test_active_program_emits_json(self, tmp_path):
        """Active program → stdout is valid JSON with hookSpecificOutput.additionalContext."""
        proj = str(tmp_path / "proj")
        os.makedirs(proj, exist_ok=True)
        activity_db = str(tmp_path / "act.db")
        cub_db = str(tmp_path / "cub.db")
        pid = _seed_active_program(cub_db, "test-prog-emit")

        e = _env_with_cub(proj, activity_db, cub_db=cub_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
        assert r.stdout.strip() != "", "hook must emit stdout when a program is active"

        # Must be valid JSON
        try:
            data = json.loads(r.stdout.strip())
        except json.JSONDecodeError as exc:
            pytest.fail(f"emitted output is not valid JSON: {exc}\nstdout={r.stdout!r}")

        # Must have the hookSpecificOutput structure
        assert "hookSpecificOutput" in data, f"missing hookSpecificOutput in {data}"
        hs = data["hookSpecificOutput"]
        assert hs.get("hookEventName") == "Stop", f"hookEventName must be 'Stop'; got {hs}"
        assert "additionalContext" in hs, f"missing additionalContext in {hs}"

        # additionalContext must mention the program_id
        ctx = hs["additionalContext"]
        assert pid in ctx, f"additionalContext must mention program_id '{pid}'; got: {ctx!r}"

    def test_active_program_additionalContext_has_counts(self, tmp_path):
        """additionalContext must include open, escalated, data-requests, and state."""
        proj = str(tmp_path / "proj2")
        os.makedirs(proj, exist_ok=True)
        activity_db = str(tmp_path / "act.db")
        cub_db = str(tmp_path / "cub.db")
        pid = _seed_active_program(cub_db, "test-prog-counts")

        e = _env_with_cub(proj, activity_db, cub_db=cub_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0
        data = json.loads(r.stdout.strip())
        ctx = data["hookSpecificOutput"]["additionalContext"]

        # Must contain the expected tokens
        assert "open" in ctx, f"additionalContext must mention 'open'; got: {ctx!r}"
        assert "escalated" in ctx, f"additionalContext must mention 'escalated'; got: {ctx!r}"
        assert "data-requests" in ctx, f"additionalContext must mention 'data-requests'; got: {ctx!r}"
        # Must include state (either COMPLETE or in progress)
        assert "COMPLETE" in ctx or "in progress" in ctx, (
            f"additionalContext must state COMPLETE or in progress; got: {ctx!r}"
        )

    def test_active_program_in_progress_shows_state(self, tmp_path):
        """Active (non-terminal) program → additionalContext says 'in progress'."""
        proj = str(tmp_path / "proj3")
        os.makedirs(proj, exist_ok=True)
        activity_db = str(tmp_path / "act.db")
        cub_db = str(tmp_path / "cub.db")

        s = Store(cub_db)
        s.create_program("prog-in-progress", question="Q?", kind="research")
        # status defaults to "active" — terminal=False (no complete status)

        e = _env_with_cub(proj, activity_db, cub_db=cub_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip(), "must emit JSON for active program"

        data = json.loads(r.stdout.strip())
        ctx = data["hookSpecificOutput"]["additionalContext"]
        # Active non-terminal program should say "in progress"
        assert "in progress" in ctx, f"active program must say 'in progress'; got: {ctx!r}"

    def test_active_program_json_well_formed(self, tmp_path):
        """JSON emitted by hook must always be parseable (no partial output on error path)."""
        proj = str(tmp_path / "proj4")
        os.makedirs(proj, exist_ok=True)
        activity_db = str(tmp_path / "act.db")
        cub_db = str(tmp_path / "cub.db")
        _seed_active_program(cub_db, "prog-wellformed")

        e = _env_with_cub(proj, activity_db, cub_db=cub_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0
        stdout = r.stdout.strip()
        if stdout:
            # If any output is emitted it MUST be parseable JSON
            data = json.loads(stdout)
            assert isinstance(data, dict)

    def test_active_program_exit_0(self, tmp_path):
        """Hook exits 0 even when a program is active and JSON is emitted."""
        proj = str(tmp_path / "proj5")
        os.makedirs(proj, exist_ok=True)
        activity_db = str(tmp_path / "act.db")
        cub_db = str(tmp_path / "cub.db")
        _seed_active_program(cub_db, "prog-exit0")

        e = _env_with_cub(proj, activity_db, cub_db=cub_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0, f"hook must exit 0 even with active program; stderr={r.stderr}"


# ---------------------------------------------------------------------------
# T3-C: Fail-safe — no cub on PATH → exit 0, empty stdout
# ---------------------------------------------------------------------------

class TestStopHookFailSafe:
    """Fail-safe: no cub on PATH → always exits 0, always empty stdout."""

    def test_no_cub_on_path_exit_0_empty_stdout(self, tmp_path):
        """When cub is not on PATH, hook exits 0 with no stdout (regression + fail-safe)."""
        proj = str(tmp_path)
        activity_db = str(tmp_path / "act.db")
        cub_db = str(tmp_path / "cub.db")
        # Seed a program — but cub won't be found on PATH so it doesn't matter
        Store(cub_db)

        e = _env_no_cub(proj, activity_db)

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0, f"must exit 0 when cub not on PATH; stderr={r.stderr}"
        assert r.stdout == "", f"must produce no stdout; got: {r.stdout!r}"

    def test_no_output_on_error_path(self, tmp_path):
        """Even if cub.db path is invalid, hook exits 0 and emits nothing."""
        proj = str(tmp_path)
        activity_db = str(tmp_path / "act.db")
        e = _env_with_cub(proj, activity_db, cub_db="/nonexistent/path/cub.db")

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0
        # May emit empty or no output — must NOT emit partial/invalid JSON
        stdout = r.stdout.strip()
        if stdout:
            # If anything emitted, it must be valid JSON
            json.loads(stdout)  # raises on invalid JSON, fails the test

    def test_json_never_partial_on_exception(self, tmp_path):
        """Hook never emits partial JSON — python3 exception guard ensures silent fail."""
        # Simulate a scenario where program-list returns malformed output
        # by using an invalid CUB_DB path (file not found → cub errors → _programs_json="[]")
        proj = str(tmp_path)
        activity_db = str(tmp_path / "act.db")
        e = _env_with_cub(proj, activity_db, cub_db="/dev/null")

        r = subprocess.run(["bash", ACTIVITY_HOOK], env=e, capture_output=True, text=True)
        assert r.returncode == 0
        stdout = r.stdout.strip()
        if stdout:
            # Any output must be valid JSON
            json.loads(stdout)


# ---------------------------------------------------------------------------
# T4: docs/CUB-GOAL.md existence + coverage + README link
# ---------------------------------------------------------------------------

class TestCubGoalDoc:
    """T4: docs/CUB-GOAL.md must exist, cover required topics, and README must link to it."""

    def test_doc_file_exists(self):
        assert DOCS_GOAL_MD.exists(), f"docs/CUB-GOAL.md must exist; not found at {DOCS_GOAL_MD}"

    def test_doc_covers_boundary(self):
        """Doc must explain the /goal = persistence / cub = execution boundary."""
        body = DOCS_GOAL_MD.read_text()
        assert "persistence" in body.lower() or "session" in body.lower(), (
            "doc must describe /goal as session persistence layer"
        )
        assert "execution" in body.lower() or "quality" in body.lower(), (
            "doc must describe cub as execution/quality layer"
        )

    def test_doc_covers_markers(self):
        """Doc must explain COMPLETE and NEEDS-YOU markers as the bridge."""
        body = DOCS_GOAL_MD.read_text()
        assert "CUB-GOAL COMPLETE" in body or "COMPLETE" in body, (
            "doc must describe the COMPLETE marker"
        )
        assert "NEEDS YOU" in body or "NEEDS-YOU" in body, (
            "doc must describe the NEEDS-YOU marker"
        )

    def test_doc_covers_guardrails(self):
        """Doc must state the autonomy guardrails (branch-only, no push, no deploy, no send)."""
        body = DOCS_GOAL_MD.read_text()
        assert "branch" in body.lower(), "doc must mention branch-only guardrail"
        assert "push" in body.lower(), "doc must mention no push guardrail"
        assert "deploy" in body.lower(), "doc must mention no deploy guardrail"
        assert "send" in body.lower(), "doc must mention no send guardrail"

    def test_doc_covers_how_to_use(self):
        """Doc must show how to use /cub-goal with /goal."""
        body = DOCS_GOAL_MD.read_text()
        assert "/cub-goal" in body, "doc must reference /cub-goal command"
        assert "/goal" in body, "doc must reference /goal condition"

    def test_doc_covers_budgets_and_loop_bounds(self):
        """Doc must explain what bounds the loop (budgets, convergence, markers)."""
        body = DOCS_GOAL_MD.read_text()
        assert "budget" in body.lower(), "doc must mention budgets bounding the loop"

    def test_doc_covers_capture_maintain_cadence(self):
        """Doc must note that /goal loop drives cub's capture+maintain cadence."""
        body = DOCS_GOAL_MD.read_text()
        # Must mention capture, maintain, or grading/data accrual
        assert "capture" in body.lower() or "maintain" in body.lower() or "grading" in body.lower(), (
            "doc must mention capture/maintain cadence driven by the loop"
        )

    def test_doc_no_autonomous_outward_actions(self):
        """Doc must state the loop is NOT a license for autonomous outward actions."""
        body = DOCS_GOAL_MD.read_text()
        # Must explicitly state no autonomous outward actions
        assert "autonomous" in body.lower() or "outward" in body.lower(), (
            "doc must state the loop does not permit autonomous outward actions"
        )

    def test_readme_links_cub_goal_doc(self):
        """README.md must link to docs/CUB-GOAL.md."""
        body = README_MD.read_text()
        assert "CUB-GOAL" in body or "docs/CUB-GOAL" in body, (
            "README.md must link to docs/CUB-GOAL.md"
        )
