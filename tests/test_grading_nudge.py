# tests/test_grading_nudge.py
"""
Phase C: grading nudge wired to the REVIEW db.

Tests:
- verify-nudge.sh reads the REVIEW db (CUB_REVIEW_DB -> tmp), not $dir/cub.db
- session-start.sh emits grading line when review db has pending items (fail-safe)
- build_briefing learning_readiness includes pending_audit_count from review db
- fail-safety: both hooks exit 0 + no stdout pollution in all error cases

Safety invariant: ALL tests use CUB_REVIEW_DB -> tmp; NEVER the real ~/.cub/review.db.
"""
import json
import os
import subprocess
import sys
import pathlib
import shutil

import pytest

from overseer import cli
from overseer.store import Store

NUDGE_HOOK = str(pathlib.Path("cub/hooks/verify-nudge.sh").resolve())
SESSION_HOOK = str(pathlib.Path("cub/hooks/session-start.sh").resolve())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _hook_env(review_db=None, project_dir=None, state_db=None):
    """Build an env dict that NEVER touches the real ~/.cub/review.db."""
    e = dict(os.environ)
    e.pop("CUB_REVIEW_DB", None)
    if review_db is not None:
        e["CUB_REVIEW_DB"] = review_db
    if project_dir is not None:
        e["CLAUDE_PROJECT_DIR"] = project_dir
    if state_db is not None:
        e["CUB_STATE_DB"] = state_db
    e["PATH"] = str(pathlib.Path(sys.executable).parent) + os.pathsep + e.get("PATH", "")
    return e


def _seed_pending(review_db, n=1):
    """Seed N pending_audit rows into the review db via review-capture."""
    env = _hook_env(review_db)
    for i in range(n):
        subprocess.run(
            ["cub", "review-capture",
             "--task-context", f"task context {i}",
             "--artifact", f"artifact text {i}",
             "--reviewer-state", "pass",
             "--reviewer-confidence", "0.85"],
            env=env,
            capture_output=True,
            check=True,
        )


# ---------------------------------------------------------------------------
# verify-nudge.sh tests
# ---------------------------------------------------------------------------

class TestVerifyNudgeHook:
    """verify-nudge.sh reads the REVIEW db, emits grading nudge, fail-safe."""

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_emits_nudge_when_pending_in_review_db(self, tmp_path):
        """With pending_audit rows in REVIEW db, hook emits JSON mentioning /cub-review + gold X/20."""
        review_db = str(tmp_path / "review.db")
        _seed_pending(review_db, n=2)

        r = subprocess.run(["bash", NUDGE_HOOK], env=_hook_env(review_db),
                           capture_output=True, text=True)
        assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
        assert r.stdout.strip(), "hook must emit output when pending items in review db"

        payload = json.loads(r.stdout.strip())
        hs = payload["hookSpecificOutput"]
        assert hs["hookEventName"] == "UserPromptSubmit"
        ctx = hs["additionalContext"]
        assert "2" in ctx, f"nudge must mention count 2; got: {ctx!r}"
        assert "/cub-review" in ctx, f"nudge must reference /cub-review; got: {ctx!r}"
        assert "/20" in ctx, f"nudge must show gold X/20 progress; got: {ctx!r}"

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_silent_when_review_db_missing(self, tmp_path):
        """CUB_REVIEW_DB points to non-existent file → exit 0, empty stdout."""
        review_db = str(tmp_path / "does_not_exist.db")

        r = subprocess.run(["bash", NUDGE_HOOK], env=_hook_env(review_db),
                           capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip() == "", f"must be silent; got: {r.stdout!r}"

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_silent_when_review_db_empty(self, tmp_path):
        """Empty review db (schema only, no pending_audit) → exit 0, empty stdout."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)  # create schema only

        r = subprocess.run(["bash", NUDGE_HOOK], env=_hook_env(review_db),
                           capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip() == "", f"must be silent with empty review db; got: {r.stdout!r}"

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_reads_review_db_not_project_cub_db(self, tmp_path):
        """LOAD-BEARING: nudge fires from review db even without a per-project cub.db."""
        review_db = str(tmp_path / "review.db")
        _seed_pending(review_db)

        # No cub.db in project dir
        env = _hook_env(review_db, project_dir=str(tmp_path))
        assert not (tmp_path / "cub.db").exists()

        r = subprocess.run(["bash", NUDGE_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip(), "must nudge from review db without per-project cub.db"
        ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        assert "/cub-review" in ctx

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_valid_json_output(self, tmp_path):
        """When the nudge fires, output must be valid JSON (no extra tokens)."""
        review_db = str(tmp_path / "review.db")
        _seed_pending(review_db)

        r = subprocess.run(["bash", NUDGE_HOOK], env=_hook_env(review_db),
                           capture_output=True, text=True)
        assert r.returncode == 0
        # Must parse cleanly as a single JSON object
        payload = json.loads(r.stdout.strip())
        assert isinstance(payload, dict)
        assert "hookSpecificOutput" in payload

    def test_nudge_hook_no_cub_exit0(self, tmp_path):
        """No cub on PATH → exit 0, empty stdout (fail-safe)."""
        env = _hook_env(str(tmp_path / "review.db"))
        env["PATH"] = "/usr/bin:/bin"  # stripped

        r = subprocess.run(["bash", NUDGE_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip() == "", f"must be silent when cub absent; got: {r.stdout!r}"


# ---------------------------------------------------------------------------
# session-start.sh grading line tests
# ---------------------------------------------------------------------------

class TestSessionStartGradingLine:
    """session-start.sh appends a grading line when the review db has pending items."""

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_emits_grading_line_when_pending(self, tmp_path):
        """With pending_audit items in review db + active session → output includes grading line."""
        state_db = str(tmp_path / "s.db")
        review_db = str(tmp_path / "review.db")
        proj = "/proj/grading-test"

        os.environ["CUB_STATE_DB"] = state_db
        cli.main(["state-set", "--project", proj, "--goal", "ship X", "--next-action", "do Y"])

        _seed_pending(review_db, n=3)

        env = _hook_env(review_db=review_db, project_dir=proj, state_db=state_db)
        r = subprocess.run(["bash", SESSION_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
        assert r.stdout.strip(), "hook must emit output when session state exists"

        payload = json.loads(r.stdout.strip())
        ctx = payload["hookSpecificOutput"]["additionalContext"]
        # Grading line must be present
        assert "/cub-review" in ctx, f"expected /cub-review grading line; got: {ctx!r}"
        assert "3" in ctx, f"expected count 3 in grading line; got: {ctx!r}"
        assert "gold" in ctx.lower(), f"expected gold progress in grading line; got: {ctx!r}"

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_no_grading_line_when_review_db_absent(self, tmp_path):
        """No grading line when review db doesn't exist (fail-safe)."""
        state_db = str(tmp_path / "s.db")
        proj = "/proj/no-review-db"

        os.environ["CUB_STATE_DB"] = state_db
        cli.main(["state-set", "--project", proj, "--goal", "ship X", "--next-action", "do Y"])

        review_db = str(tmp_path / "nonexistent.db")  # does not exist
        env = _hook_env(review_db=review_db, project_dir=proj, state_db=state_db)

        r = subprocess.run(["bash", SESSION_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"
        if r.stdout.strip():
            ctx = json.loads(r.stdout.strip())["hookSpecificOutput"]["additionalContext"]
            assert "/cub-review" not in ctx, "no grading line expected when review db absent"

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_no_grading_line_when_queue_empty(self, tmp_path):
        """No grading line when review db exists but has no pending items."""
        state_db = str(tmp_path / "s.db")
        review_db = str(tmp_path / "review.db")
        proj = "/proj/empty-queue"

        os.environ["CUB_STATE_DB"] = state_db
        cli.main(["state-set", "--project", proj, "--goal", "ship Y", "--next-action", "do Z"])

        # Create review db with schema only (no pending rows)
        Store(review_db)

        env = _hook_env(review_db=review_db, project_dir=proj, state_db=state_db)
        r = subprocess.run(["bash", SESSION_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0
        if r.stdout.strip():
            ctx = json.loads(r.stdout.strip())["hookSpecificOutput"]["additionalContext"]
            assert "/cub-review" not in ctx, "no grading line expected when queue empty"

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_grading_line_format(self, tmp_path):
        """Grading line format: '⚖ N to grade — /cub-review; gold X/20; calibrator <...>'."""
        state_db = str(tmp_path / "s.db")
        review_db = str(tmp_path / "review.db")
        proj = "/proj/format-test"

        os.environ["CUB_STATE_DB"] = state_db
        cli.main(["state-set", "--project", proj, "--goal", "fmt", "--next-action", "check"])

        _seed_pending(review_db, n=1)

        env = _hook_env(review_db=review_db, project_dir=proj, state_db=state_db)
        r = subprocess.run(["bash", SESSION_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip()

        ctx = json.loads(r.stdout.strip())["hookSpecificOutput"]["additionalContext"]
        # Check the grading line contains the key components
        assert "to grade" in ctx, f"expected 'to grade' in grading line; got: {ctx!r}"
        assert "/cub-review" in ctx
        assert "gold" in ctx.lower()
        assert "calibrator" in ctx.lower()


# ---------------------------------------------------------------------------
# build_briefing learning_readiness tests
# ---------------------------------------------------------------------------

class TestBuildBriefingLearningReadiness:
    """build_briefing learning_readiness block includes pending_audit_count from review db."""

    def test_learning_readiness_has_pending_audit_count(self, tmp_path, monkeypatch):
        """When review db has pending items, learning_readiness.pending_audit_count is populated."""
        import io
        import contextlib
        from overseer.cli import build_briefing

        ops_db = str(tmp_path / "cub.db")
        review_db = str(tmp_path / "review.db")
        store = Store(ops_db)

        # Seed pending_audit rows into the review db
        monkeypatch.setenv("CUB_REVIEW_DB", review_db)
        _seed_pending(review_db, n=5)

        review_store = Store(review_db)
        result = build_briefing(store, review_store=review_store)

        lr = result.get("learning_readiness", {})
        assert "pending_audit_count" in lr, (
            f"learning_readiness must have pending_audit_count; keys={list(lr.keys())}"
        )
        assert lr["pending_audit_count"] == 5, (
            f"pending_audit_count must be 5; got: {lr['pending_audit_count']}"
        )

    def test_learning_readiness_empty_when_no_review_store(self, tmp_path):
        """When review_store is None, learning_readiness is empty dict (backward-compat)."""
        from overseer.cli import build_briefing

        store = Store(str(tmp_path / "cub.db"))
        result = build_briefing(store, review_store=None)

        lr = result.get("learning_readiness", {})
        assert lr == {}, f"learning_readiness must be empty when review_store is None; got: {lr}"

    def test_learning_readiness_pending_audit_count_zero_when_none_pending(self, tmp_path):
        """When review db has no pending_audit rows, pending_audit_count is 0."""
        from overseer.cli import build_briefing

        store = Store(str(tmp_path / "cub.db"))
        review_store = Store(str(tmp_path / "review.db"))  # empty

        result = build_briefing(store, review_store=review_store)
        lr = result.get("learning_readiness", {})
        assert "pending_audit_count" in lr
        assert lr["pending_audit_count"] == 0

    def test_learning_readiness_has_existing_keys_plus_pending(self, tmp_path):
        """pending_audit_count is additive: existing keys (gold_n, calibrator_active, etc.) still present."""
        from overseer.cli import build_briefing

        store = Store(str(tmp_path / "cub.db"))
        review_store = Store(str(tmp_path / "review.db"))

        result = build_briefing(store, review_store=review_store)
        lr = result.get("learning_readiness", {})
        assert "gold_n" in lr
        assert "calibrator_active" in lr
        assert "reward_ready" in lr
        assert "policy_value_n" in lr
        assert "pending_audit_count" in lr

    def test_cub_briefing_json_includes_pending_audit_count(self, tmp_path, monkeypatch):
        """End-to-end: `cub briefing --json` includes learning_readiness.pending_audit_count."""
        import io
        import contextlib

        ops_db = str(tmp_path / "cub.db")
        review_db = str(tmp_path / "review.db")
        Store(ops_db)

        monkeypatch.setenv("CUB_REVIEW_DB", review_db)
        _seed_pending(review_db, n=3)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["briefing", "--db", ops_db, "--json"])
        assert rc == 0
        data = json.loads(buf.getvalue().strip())

        lr = data.get("learning_readiness", {})
        assert "pending_audit_count" in lr, (
            f"learning_readiness.pending_audit_count missing from cub briefing --json; "
            f"keys={list(lr.keys())}"
        )
        assert lr["pending_audit_count"] == 3


# ---------------------------------------------------------------------------
# Fail-safety: hooks never break on unexpected inputs
# ---------------------------------------------------------------------------

class TestHookFailSafety:
    """Both hooks must exit 0 and produce no stdout pollution in error conditions."""

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_nudge_hook_exit0_always_no_review_db(self, tmp_path):
        """verify-nudge.sh exits 0 with no stdout when review db is absent."""
        env = _hook_env(str(tmp_path / "no-review.db"))
        r = subprocess.run(["bash", NUDGE_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip() == ""

    @pytest.mark.skipif(shutil.which("cub") is None, reason="cub not on PATH")
    def test_session_hook_exit0_always_no_state(self, tmp_path):
        """session-start.sh exits 0 and produces empty stdout when no session state."""
        env = _hook_env(
            review_db=str(tmp_path / "review.db"),
            project_dir=str(tmp_path),
            state_db=str(tmp_path / "s.db"),
        )
        r = subprocess.run(["bash", SESSION_HOOK], env=env, capture_output=True, text=True)
        assert r.returncode == 0
        assert r.stdout.strip() == ""

    def test_nudge_hook_is_userpromptsubmit_type(self, tmp_path):
        """verify-nudge.sh script must be a UserPromptSubmit hook (hooks.json check)."""
        j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
        assert "UserPromptSubmit" in j["hooks"]
        cmds = [h["command"] for h in j["hooks"]["UserPromptSubmit"][0]["hooks"]]
        assert any("verify-nudge.sh" in c for c in cmds)

    def test_nudge_hook_references_review_db(self):
        """verify-nudge.sh must NOT reference the old per-project cub.db pattern."""
        body = pathlib.Path("cub/hooks/verify-nudge.sh").read_text()
        # Must reference CUB_REVIEW_DB or review-db-path
        assert "CUB_REVIEW_DB" in body or "review-db-path" in body, (
            "verify-nudge.sh must resolve the REVIEW db (CUB_REVIEW_DB or review-db-path)"
        )
        # Must NOT use per-project cub.db as the primary db source
        # (the old pattern was: db="$dir/cub.db")
        assert 'db="$dir/cub.db"' not in body, (
            "verify-nudge.sh must not use per-project cub.db — use the review db"
        )

    def test_session_hook_references_review_db(self):
        """session-start.sh must reference review db for the grading line."""
        body = pathlib.Path("cub/hooks/session-start.sh").read_text()
        assert "CUB_REVIEW_DB" in body or "review-db-path" in body, (
            "session-start.sh must resolve the REVIEW db for the grading line"
        )
        assert "/cub-review" in body, (
            "session-start.sh must reference /cub-review in the grading line"
        )
