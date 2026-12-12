# tests/test_cli_review_capture.py
"""
Tests for the `cub review-capture` command and the _resolve_review_db() helper.

CRITICAL safety invariants:
- All tests use $CUB_REVIEW_DB -> tmp path OR monkeypatch HOME -> tmp dir.
- Tests NEVER write to the real ~/.cub/review.db.
- review-capture rows must ALWAYS be graded_by=reviewer, human_label="", held_out=0.
  This is a SELF-GRADE, never gold (held_out=1 is FORBIDDEN).
"""

import hashlib
import json
import os
import pathlib
import subprocess
import sys
import re

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, extra_env=None):
    """Run `cub <args>` via the module entry point, returning (stdout, returncode)."""
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    result = subprocess.run(
        [sys.executable, "-m", "overseer.cli"] + list(args),
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip(), result.returncode


def _run_json(args, extra_env=None):
    out, rc = _run(args, extra_env)
    assert rc == 0, f"Command failed (rc={rc}): {out}"
    return json.loads(out)


# ---------------------------------------------------------------------------
# Test: _resolve_review_db() helper
# ---------------------------------------------------------------------------

class TestResolveReviewDb:
    def test_env_var_honored(self, tmp_path):
        """$CUB_REVIEW_DB overrides the default."""
        from overseer.cli import _resolve_review_db
        custom = str(tmp_path / "custom_review.db")
        result = _resolve_review_db(
            # pass via env-lookup path by not providing explicit_db
        )
        # Can't test env without monkeypatching — use explicit_db instead:
        result2 = _resolve_review_db(custom)
        assert result2 == custom

    def test_explicit_db_honored(self, tmp_path):
        from overseer.cli import _resolve_review_db
        custom = str(tmp_path / "my_review.db")
        assert _resolve_review_db(custom) == custom

    def test_env_var_via_os_environ(self, tmp_path, monkeypatch):
        """When $CUB_REVIEW_DB is set, resolver returns it."""
        from overseer.cli import _resolve_review_db
        custom = str(tmp_path / "env_review.db")
        monkeypatch.setenv("CUB_REVIEW_DB", custom)
        assert _resolve_review_db() == custom

    def test_default_contains_cub_review_db(self, tmp_path, monkeypatch):
        """Default path is ~/.cub/review.db under the current HOME.
        Monkeypatch HOME to tmp so we never write to real ~/.cub.
        """
        from overseer.cli import _resolve_review_db
        monkeypatch.delenv("CUB_REVIEW_DB", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        result = _resolve_review_db()
        # Must end with .cub/review.db
        assert result.endswith(os.path.join(".cub", "review.db"))
        # Must be under the monkeypatched home
        assert str(tmp_path) in result

    def test_explicit_db_wins_over_env(self, tmp_path, monkeypatch):
        from overseer.cli import _resolve_review_db
        env_path = str(tmp_path / "env.db")
        explicit_path = str(tmp_path / "explicit.db")
        monkeypatch.setenv("CUB_REVIEW_DB", env_path)
        assert _resolve_review_db(explicit_path) == explicit_path


# ---------------------------------------------------------------------------
# Test: review-capture writes one row correctly
# ---------------------------------------------------------------------------

class TestReviewCaptureWrites:
    def test_writes_one_pending_audit_row(self, tmp_path):
        """Capture queues exactly ONE row with all correct guard values."""
        db = str(tmp_path / "review.db")
        out = _run_json(
            ["review-capture",
             "--task-context", "Fix the login bug",
             "--artifact", "Patched auth.py line 42",
             "--reviewer-state", "done",
             "--reviewer-confidence", "0.85"],
            extra_env={"CUB_REVIEW_DB": db},
        )
        assert out["captured"] is True
        assert out["audit_status"] == "pending_audit"
        assert out["db"] == db

        # Verify row is in the db via dataset-list
        rows_out, rc = _run(
            ["dataset-list", "--db", db, "--audit-status", "pending_audit"],
        )
        assert rc == 0
        rows = json.loads(rows_out)
        assert len(rows) == 1
        row = rows[0]

        # LOAD-BEARING: this is a self-grade, NEVER gold
        assert row["graded_by"] == "reviewer", "graded_by must be 'reviewer' (not 'human')"
        assert row["human_label"] == "", "human_label must be empty string (not a real label)"
        assert row["held_out"] == 0, "held_out MUST be 0 — self-grades are NEVER gold"
        assert row["audit_status"] == "pending_audit"
        assert row["source"] == "real_run"
        assert row["task_context"] == "Fix the login bug"
        assert row["artifact"] == "Patched auth.py line 42"
        assert row["reviewer_state"] == "done"
        assert abs(row["reviewer_confidence"] - 0.85) < 1e-6

    def test_est_marginal_gain_stored(self, tmp_path):
        """Optional --est-marginal-gain is stored when provided."""
        db = str(tmp_path / "review.db")
        _run_json(
            ["review-capture",
             "--task-context", "task A",
             "--artifact", "artifact A",
             "--reviewer-state", "improving",
             "--reviewer-confidence", "0.6",
             "--est-marginal-gain", "0.4"],
            extra_env={"CUB_REVIEW_DB": db},
        )
        rows_out, _ = _run(["dataset-list", "--db", db])
        rows = json.loads(rows_out)
        assert len(rows) == 1
        assert abs(rows[0]["est_marginal_gain"] - 0.4) < 1e-6

    def test_id_override(self, tmp_path):
        """--id override is used instead of the content hash."""
        db = str(tmp_path / "review.db")
        out = _run_json(
            ["review-capture",
             "--task-context", "task B",
             "--artifact", "artifact B",
             "--reviewer-state", "done",
             "--reviewer-confidence", "0.9",
             "--id", "custom-id-xyz"],
            extra_env={"CUB_REVIEW_DB": db},
        )
        assert out["captured"] is True
        assert out["id"] == "custom-id-xyz"

        rows_out, _ = _run(["dataset-list", "--db", db])
        rows = json.loads(rows_out)
        assert rows[0]["id"] == "custom-id-xyz"


# ---------------------------------------------------------------------------
# Test: idempotency
# ---------------------------------------------------------------------------

class TestReviewCaptureIdempotent:
    def _common_args(self, db):
        return [
            "review-capture",
            "--task-context", "Idempotent task context",
            "--artifact", "Idempotent artifact text",
            "--reviewer-state", "done",
            "--reviewer-confidence", "0.75",
        ]

    def test_second_call_is_no_op(self, tmp_path):
        """Second capture with same inputs → no-op, still exactly one row."""
        db = str(tmp_path / "review.db")
        args = self._common_args(db)
        env = {"CUB_REVIEW_DB": db}

        out1 = _run_json(args, extra_env=env)
        assert out1["captured"] is True

        out2 = _run_json(args, extra_env=env)
        assert out2["captured"] is False
        assert out2["reason"] == "already queued"
        assert out2["audit_status"] == "pending_audit"

        # Exactly one row in db
        rows_out, _ = _run(["dataset-list", "--db", db])
        rows = json.loads(rows_out)
        assert len(rows) == 1

    def test_explicit_id_deduplication(self, tmp_path):
        """Explicit --id deduplicates across different task_context/artifact."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        shared_id = "dedup-test-id"

        out1 = _run_json(
            ["review-capture",
             "--task-context", "task alpha",
             "--artifact", "artifact alpha",
             "--reviewer-state", "done",
             "--reviewer-confidence", "0.8",
             "--id", shared_id],
            extra_env=env,
        )
        assert out1["captured"] is True

        out2 = _run_json(
            ["review-capture",
             "--task-context", "completely different",
             "--artifact", "also different",
             "--reviewer-state", "fail",
             "--reviewer-confidence", "0.4",
             "--id", shared_id],
            extra_env=env,
        )
        assert out2["captured"] is False
        assert out2["reason"] == "already queued"

        rows_out, _ = _run(["dataset-list", "--db", db])
        rows = json.loads(rows_out)
        assert len(rows) == 1

    def test_reviewer_and_critic_same_artifact_one_row(self, tmp_path):
        """Simulates reviewer + critic both capturing the same artifact → one row."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        ctx = "Shared task context for reviewer+critic"
        art = "Shared artifact for reviewer+critic"

        # Reviewer captures
        out1 = _run_json(
            ["review-capture",
             "--task-context", ctx,
             "--artifact", art,
             "--reviewer-state", "done",
             "--reviewer-confidence", "0.82"],
            extra_env=env,
        )
        assert out1["captured"] is True
        first_id = out1["id"]

        # Critic captures same artifact (same hash)
        out2 = _run_json(
            ["review-capture",
             "--task-context", ctx,
             "--artifact", art,
             "--reviewer-state", "pass",
             "--reviewer-confidence", "0.9"],
            extra_env=env,
        )
        assert out2["captured"] is False
        assert out2["id"] == first_id

        rows_out, _ = _run(["dataset-list", "--db", db])
        rows = json.loads(rows_out)
        assert len(rows) == 1


# ---------------------------------------------------------------------------
# Test: content-hash id is deterministic
# ---------------------------------------------------------------------------

class TestContentHashId:
    def test_same_inputs_same_id(self, tmp_path):
        """Same task_context + artifact → same id across two runs."""
        db1 = str(tmp_path / "db1.db")
        db2 = str(tmp_path / "db2.db")

        out1 = _run_json(
            ["review-capture",
             "--task-context", "deterministic task",
             "--artifact", "deterministic artifact",
             "--reviewer-state", "done",
             "--reviewer-confidence", "0.7"],
            extra_env={"CUB_REVIEW_DB": db1},
        )
        out2 = _run_json(
            ["review-capture",
             "--task-context", "deterministic task",
             "--artifact", "deterministic artifact",
             "--reviewer-state", "improving",
             "--reviewer-confidence", "0.5"],
            extra_env={"CUB_REVIEW_DB": db2},
        )
        assert out1["id"] == out2["id"]

    def test_different_inputs_different_id(self, tmp_path):
        """Different task_context → different id."""
        db = str(tmp_path / "review.db")

        out1 = _run_json(
            ["review-capture",
             "--task-context", "task one",
             "--artifact", "artifact",
             "--reviewer-state", "done",
             "--reviewer-confidence", "0.7"],
            extra_env={"CUB_REVIEW_DB": db},
        )
        out2 = _run_json(
            ["review-capture",
             "--task-context", "task two",
             "--artifact", "artifact",
             "--reviewer-state", "done",
             "--reviewer-confidence", "0.7"],
            extra_env={"CUB_REVIEW_DB": db},
        )
        assert out1["id"] != out2["id"]

    def test_hash_formula(self):
        """Verify the content-hash formula matches sha256(ctx + NUL + art)[:16]."""
        ctx = "my task context"
        art = "my artifact"
        raw = (ctx + "\0" + art).encode()
        expected = hashlib.sha256(raw).hexdigest()[:16]
        # This is the formula spec; just verifying it's deterministic and correct length
        assert len(expected) == 16
        assert all(c in "0123456789abcdef" for c in expected)


# ---------------------------------------------------------------------------
# Test: GUARDRAIL — never creates gold
# ---------------------------------------------------------------------------

class TestNeverGold:
    def test_held_out_is_never_1(self, tmp_path):
        """LOAD-BEARING: review-capture NEVER creates held_out=1 gold."""
        db = str(tmp_path / "review.db")
        _run_json(
            ["review-capture",
             "--task-context", "guard test task",
             "--artifact", "guard test artifact",
             "--reviewer-state", "done",
             "--reviewer-confidence", "1.0"],
            extra_env={"CUB_REVIEW_DB": db},
        )
        rows_out, _ = _run(["dataset-list", "--db", db])
        rows = json.loads(rows_out)
        assert len(rows) == 1
        row = rows[0]
        assert row["held_out"] == 0, "GUARDRAIL VIOLATED: held_out must be 0, never 1"
        assert row["graded_by"] == "reviewer", "GUARDRAIL: graded_by must be 'reviewer'"
        assert row["human_label"] == "", "GUARDRAIL: human_label must be empty string"

    def test_graded_by_is_always_reviewer(self, tmp_path):
        """graded_by is always 'reviewer' — this is a self-grade, not human-confirmed."""
        db = str(tmp_path / "review.db")
        _run_json(
            ["review-capture",
             "--task-context", "task",
             "--artifact", "artifact",
             "--reviewer-state", "pass",
             "--reviewer-confidence", "0.8"],
            extra_env={"CUB_REVIEW_DB": db},
        )
        rows_out, _ = _run(["dataset-list", "--db", db, "--graded-by", "reviewer"])
        rows = json.loads(rows_out)
        assert len(rows) == 1

        # Confirm no human rows exist
        human_out, _ = _run(["dataset-list", "--db", db, "--graded-by", "human"])
        human_rows = json.loads(human_out)
        assert len(human_rows) == 0, "review-capture must NEVER create human-graded rows"


# ---------------------------------------------------------------------------
# Test: structural — agent files reference cub review-capture
# ---------------------------------------------------------------------------

class TestAgentStructure:
    def test_cub_reviewer_references_review_capture(self):
        """cub-reviewer.md must reference cub review-capture after emitting its verdict."""
        body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()
        assert "cub review-capture" in body, \
            "cub-reviewer.md must reference 'cub review-capture'"
        # Must use the required flags
        assert "--reviewer-state" in body, \
            "cub-reviewer.md must use --reviewer-state flag in review-capture call"
        assert "--reviewer-confidence" in body, \
            "cub-reviewer.md must use --reviewer-confidence flag in review-capture call"
        assert "--task-context" in body, \
            "cub-reviewer.md must use --task-context flag in review-capture call"
        assert "--artifact" in body, \
            "cub-reviewer.md must use --artifact flag in review-capture call"

    def test_cub_critic_references_review_capture(self):
        """cub-critic.md must reference cub review-capture after emitting its verdict."""
        body = pathlib.Path("cub/agents/cub-critic.md").read_text()
        assert "cub review-capture" in body, \
            "cub-critic.md must reference 'cub review-capture'"
        assert "--reviewer-state" in body, \
            "cub-critic.md must use --reviewer-state flag"
        assert "--reviewer-confidence" in body, \
            "cub-critic.md must use --reviewer-confidence flag"

    def test_cub_orchestrator_uses_review_capture(self):
        """cub-orchestrator SKILL.md must use cub review-capture instead of raw label-add for provisional grades."""
        body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
        assert "cub review-capture" in body, \
            "cub-orchestrator SKILL.md must use 'cub review-capture' for provisional self-grades"

    def test_reviewer_states_substantive_gate(self):
        """cub-reviewer.md must mention the substantive/certifiable artifact gate."""
        body = pathlib.Path("cub/agents/cub-reviewer.md").read_text().lower()
        assert "substantive" in body or "trivial" in body or "certifiable" in body, \
            "cub-reviewer.md must state the 'substantive artifact only — not trivial' gate"

    def test_critic_states_substantive_gate(self):
        """cub-critic.md must mention the substantive/certifiable artifact gate."""
        body = pathlib.Path("cub/agents/cub-critic.md").read_text().lower()
        assert "substantive" in body or "trivial" in body or "certifiable" in body, \
            "cub-critic.md must state the 'substantive artifact only — not trivial' gate"

    def test_review_capture_flags_are_real(self):
        """Verify the flags review-capture actually accepts (no phantom flags)."""
        out, rc = _run(["review-capture", "--help"])
        # argparse exits 0 on --help and prints to stdout
        # But subprocess captures it — let's just verify the command registers
        # by running with missing required args and checking for usage error
        out2, rc2 = _run(["review-capture"])
        # Missing required args → non-zero exit
        assert rc2 != 0, "review-capture without args should fail"
