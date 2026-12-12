# tests/test_verify_nudge.py
"""
Tests for cub/hooks/verify-nudge.sh — the UserPromptSubmit grading-queue nudge hook.

The hook reads from the HOME-level REVIEW db (not per-project cub.db).
All tests pass CUB_REVIEW_DB -> tmp path; NEVER the real ~/.cub/review.db.
"""
import json, os, subprocess, sys, pathlib, shutil

import pytest

if shutil.which("cub") is None:
    pytest.skip("cub not on PATH", allow_module_level=True)

NUDGE_HOOK = str(pathlib.Path("cub/hooks/verify-nudge.sh").resolve())


def _env(review_db=None):
    e = dict(os.environ)
    # Ensure the real ~/.cub/review.db is NEVER used.
    e.pop("CUB_REVIEW_DB", None)
    if review_db is not None:
        e["CUB_REVIEW_DB"] = review_db
    # ensure `cub` resolves to the venv entry
    e["PATH"] = str(pathlib.Path(sys.executable).parent) + os.pathsep + e.get("PATH", "")
    return e


def _seed_pending_audit(review_db):
    """Seed one pending_audit row into the given review.db via review-capture."""
    env = _env(review_db)
    subprocess.run(
        ["cub", "review-capture",
         "--task-context", "test task context",
         "--artifact", "test artifact text",
         "--reviewer-state", "pass",
         "--reviewer-confidence", "0.9"],
        env=env,
        capture_output=True,
        check=True,
    )


def test_nudge_hook_emits_grading_nudge_when_pending(tmp_path):
    """With pending_audit rows in the REVIEW db, hook emits JSON with /cub-review + gold X/20."""
    review_db = str(tmp_path / "review.db")
    _seed_pending_audit(review_db)

    r = subprocess.run(["bash", NUDGE_HOOK], env=_env(review_db), capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
    assert r.stdout.strip(), "hook must emit output when pending_audit rows exist in review db"

    payload = json.loads(r.stdout.strip())
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    # Must contain the count
    assert "1" in ctx, f"context must mention the count; got: {ctx!r}"
    # Must reference /cub-review
    assert "/cub-review" in ctx, f"context must mention /cub-review; got: {ctx!r}"
    # Must mention gold X/20 (reward model progress)
    assert "/20" in ctx, f"context must mention gold X/20 progress; got: {ctx!r}"
    assert payload["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"


def test_nudge_hook_silent_when_review_db_absent(tmp_path):
    """When $CUB_REVIEW_DB points to a non-existent file, hook exits 0 with empty stdout."""
    review_db = str(tmp_path / "nonexistent_review.db")  # never created

    r = subprocess.run(["bash", NUDGE_HOOK], env=_env(review_db), capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0 when review db missing; stderr={r.stderr}"
    assert r.stdout.strip() == "", f"hook must be silent when review db missing; got: {r.stdout!r}"


def test_nudge_hook_silent_when_zero_pending(tmp_path):
    """With a review.db but zero pending_audit rows, hook exits 0 with empty stdout."""
    review_db = str(tmp_path / "review.db")

    # Create a graded row (NOT pending_audit) in review db
    from overseer.store import Store
    store = Store(review_db)
    store.add_dataset_example(
        "test-graded-001", "test task", "test artifact",
        "done", 0.9, "pass", None, "real_run", 1,
        graded_by="human", audit_status="graded",
        human_competence="backed",
    )

    r = subprocess.run(["bash", NUDGE_HOOK], env=_env(review_db), capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0 when zero pending_audit; stderr={r.stderr}"
    assert r.stdout.strip() == "", (
        f"hook must be silent when no pending_audit rows; got: {r.stdout!r}"
    )


def test_nudge_hook_reads_review_db_not_project_cub_db(tmp_path):
    """LOAD-BEARING: hook reads the REVIEW db, not the per-project cub.db.

    Seed pending_audit only in the REVIEW db (CUB_REVIEW_DB). The per-project
    cub.db is absent. Hook must still emit the nudge.
    """
    review_db = str(tmp_path / "review.db")
    _seed_pending_audit(review_db)

    # No CLAUDE_PROJECT_DIR cub.db created — only the review db has data.
    env = _env(review_db)
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)  # no cub.db here
    # Verify no cub.db exists
    assert not (tmp_path / "cub.db").exists()

    r = subprocess.run(["bash", NUDGE_HOOK], env=env, capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
    assert r.stdout.strip(), (
        "hook must emit nudge when review db has pending_audit (even without per-project cub.db)"
    )
    payload = json.loads(r.stdout.strip())
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "/cub-review" in ctx


def test_nudge_hook_no_cub_on_path_exit0(tmp_path):
    """When cub is absent from PATH, hook exits 0 with no output."""
    env = _env(str(tmp_path / "review.db"))
    env["PATH"] = "/usr/bin:/bin"  # stripped — no cub

    r = subprocess.run(["bash", NUDGE_HOOK], env=env, capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0 when cub absent; stderr={r.stderr}"
    assert r.stdout.strip() == "", f"hook must be silent when cub absent; got: {r.stdout!r}"
