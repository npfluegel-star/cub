# tests/test_cli_review_flow.py
"""
Tests for cub review-next + cub review-grade (Phase 2 grading flow).

CRITICAL safety invariants (same as test_cli_review_capture.py):
- All tests use $CUB_REVIEW_DB -> tmp path; NEVER real ~/.cub/review.db.
- ONLY review-grade (human) creates gold. Reviewer/self-grade rows are NEVER gold.
- review-grade --verdict pass/fail → gold (held_out=1, graded_by=human,
  human_competence=backed, provenance=graded).
- review-grade --verdict abstain → NOT gold (held_out=0, audit_status=abstained).
"""

import json
import os
import subprocess
import sys
import pathlib

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, extra_env=None):
    """Run `cub <args>` via the module entry point, returning (stdout, returncode)."""
    env = os.environ.copy()
    # Ensure we NEVER hit the real ~/.cub/review.db
    env.pop("CUB_REVIEW_DB", None)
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
    assert rc == 0, f"Command failed (rc={rc}): stdout={out!r}"
    return json.loads(out)


def _capture(db, task_context, artifact, reviewer_state, reviewer_confidence,
             est_marginal_gain=None, extra_env=None):
    """Seed a pending_audit row via review-capture."""
    env = dict(extra_env or {})
    env["CUB_REVIEW_DB"] = db
    cmd = [
        "review-capture",
        "--task-context", task_context,
        "--artifact", artifact,
        "--reviewer-state", reviewer_state,
        "--reviewer-confidence", str(reviewer_confidence),
    ]
    if est_marginal_gain is not None:
        cmd += ["--est-marginal-gain", str(est_marginal_gain)]
    return _run_json(cmd, extra_env=env)


def _finetune_readiness(db):
    """Call finetune-readiness and return the n field (gold count)."""
    out = _run_json(["finetune-readiness", "--db", db])
    return out["n"]


# ---------------------------------------------------------------------------
# Test: review-next — ranking + card fields
# ---------------------------------------------------------------------------

class TestReviewNext:
    def test_returns_ranked_cards(self, tmp_path):
        """review-next returns cards ranked by info-gain (low-confidence first)."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        # High confidence item (low info-gain)
        _capture(db, "task-high-conf", "artifact-high-conf", "done", 0.95,
                 est_marginal_gain=0.1)
        # Low confidence item (high info-gain) — should rank first
        _capture(db, "task-low-conf", "artifact-low-conf", "improving", 0.55,
                 est_marginal_gain=0.8)
        # Medium confidence
        _capture(db, "task-mid-conf", "artifact-mid-conf", "stuck", 0.75,
                 est_marginal_gain=0.3)

        result = _run_json(["review-next", "--limit", "3"], extra_env=env)
        assert "cards" in result
        assert "progress" in result
        cards = result["cards"]
        assert len(cards) == 3

        # Low-confidence item (conf=0.55, gain=0.8) should rank first
        assert cards[0]["task_context"] == "task-low-conf"
        # High-confidence (conf=0.95, gain=0.1) should rank last
        assert cards[2]["task_context"] == "task-high-conf"

    def test_card_has_required_fields(self, tmp_path):
        """Each card must have all required fields."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "task-ctx", "artifact-text", "done", 0.7, est_marginal_gain=0.5)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        cards = result["cards"]
        assert len(cards) == 1
        card = cards[0]

        required = ["id", "task_context", "artifact", "reviewer_state",
                    "reviewer_confidence", "est_marginal_gain", "suggested_verdict"]
        for field in required:
            assert field in card, f"Missing field: {field}"

        # suggested_verdict == reviewer_state
        assert card["suggested_verdict"] == card["reviewer_state"]

    def test_artifact_capped_at_1500(self, tmp_path):
        """Artifacts longer than 1500 chars are capped."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        long_artifact = "x" * 3000
        _capture(db, "task-long", long_artifact, "done", 0.8)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        cards = result["cards"]
        assert len(cards) == 1
        assert len(cards[0]["artifact"]) <= 1500

    def test_short_artifact_not_truncated(self, tmp_path):
        """Artifacts <= 1500 chars are returned verbatim."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        short_artifact = "short artifact text"
        _capture(db, "task-short", short_artifact, "done", 0.8)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        assert result["cards"][0]["artifact"] == short_artifact

    def test_limit_respected(self, tmp_path):
        """--limit N returns at most N cards."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        for i in range(5):
            _capture(db, f"task-{i}", f"artifact-{i}", "done", 0.7 + i * 0.01)

        result = _run_json(["review-next", "--limit", "2"], extra_env=env)
        assert len(result["cards"]) == 2

    def test_default_limit_10(self, tmp_path):
        """Default limit is 10."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        for i in range(15):
            _capture(db, f"task-{i}", f"artifact-{i}", "done", 0.5 + i * 0.01)

        result = _run_json(["review-next"], extra_env=env)
        assert len(result["cards"]) <= 10

    def test_empty_queue_returns_empty_cards(self, tmp_path):
        """No pending_audit rows → cards is empty list."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        from overseer.store import Store
        Store(db)  # Initialise db

        result = _run_json(["review-next"], extra_env=env)
        assert result["cards"] == []
        assert "progress" in result

    def test_progress_block_present(self, tmp_path):
        """review-next includes a progress block with required fields."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "task", "artifact", "done", 0.7)

        result = _run_json(["review-next"], extra_env=env)
        prog = result["progress"]
        assert "gold_n" in prog
        assert "calibrator_at" in prog
        assert "reward_at" in prog
        assert "calibrator_ready" in prog
        assert "reward_ready" in prog

    def test_only_pending_audit_returned(self, tmp_path):
        """review-next only returns pending_audit rows — human-graded rows are excluded."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "pending-task", "pending-artifact", "done", 0.6)

        # First grade it (moves it out of pending_audit)
        rows, _ = _run(["dataset-list", "--db", db, "--audit-status", "pending_audit"])
        row_id = json.loads(rows)[0]["id"]
        _run_json(["review-grade", "--id", row_id, "--verdict", "pass"], extra_env=env)

        # Capture a new pending row
        _capture(db, "new-pending", "new-artifact", "improving", 0.55)

        result = _run_json(["review-next", "--limit", "10"], extra_env=env)
        # Only the new pending row should appear
        assert len(result["cards"]) == 1
        assert result["cards"][0]["task_context"] == "new-pending"


# ---------------------------------------------------------------------------
# Test: review-grade — gold promotion (LOAD-BEARING)
# ---------------------------------------------------------------------------

class TestReviewGradePassFail:
    def test_pass_creates_gold(self, tmp_path):
        """LOAD-BEARING: review-grade --verdict pass → held_out=1, graded_by=human, backed."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _capture(db, "gold task", "gold artifact", "done", 0.8)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]

        result = _run_json(["review-grade", "--id", row_id, "--verdict", "pass"],
                           extra_env=env)
        assert result["id"] == row_id
        assert result["graded"] is True
        assert result["verdict"] == "pass"
        assert result["is_gold"] is True

        # Verify the row in the DB
        rows_after = json.loads(_run(["dataset-list", "--db", db])[0])
        gold_row = next(r for r in rows_after if r["id"] == row_id)
        assert gold_row["held_out"] == 1, "held_out must be 1 for gold"
        assert gold_row["graded_by"] == "human"
        assert gold_row["human_competence"] == "backed"
        assert gold_row["human_label"] == "pass"
        assert gold_row["audit_status"] == "human_confirmed"
        assert gold_row["provenance"] == "graded"

    def test_fail_creates_gold(self, tmp_path):
        """review-grade --verdict fail → gold eligible."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _capture(db, "fail task", "fail artifact", "improving", 0.6)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]

        result = _run_json(["review-grade", "--id", row_id, "--verdict", "fail"],
                           extra_env=env)
        assert result["is_gold"] is True
        rows_after = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows_after if r["id"] == row_id)
        assert row["held_out"] == 1
        assert row["human_label"] == "fail"

    def test_pass_increments_finetune_count(self, tmp_path):
        """LOAD-BEARING: review-grade --verdict pass increments finetune-readiness n."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        n_before = _finetune_readiness(db)

        _capture(db, "ft task", "ft artifact", "done", 0.75)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]
        _run_json(["review-grade", "--id", row_id, "--verdict", "pass"], extra_env=env)

        n_after = _finetune_readiness(db)
        assert n_after == n_before + 1, f"finetune count must increment: {n_before} → {n_after}"

    def test_fail_increments_finetune_count(self, tmp_path):
        """review-grade --verdict fail also increments finetune-readiness n."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        n_before = _finetune_readiness(db)
        _capture(db, "ft-fail task", "ft-fail artifact", "stuck", 0.6)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]
        _run_json(["review-grade", "--id", row_id, "--verdict", "fail"], extra_env=env)

        n_after = _finetune_readiness(db)
        assert n_after == n_before + 1


# ---------------------------------------------------------------------------
# Test: review-grade — abstain path (NOT gold)
# ---------------------------------------------------------------------------

class TestReviewGradeAbstain:
    def test_abstain_not_gold(self, tmp_path):
        """review-grade --verdict abstain → NOT gold (held_out=0, audit_status=abstained)."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _capture(db, "abs task", "abs artifact", "done", 0.65)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]

        result = _run_json(["review-grade", "--id", row_id, "--verdict", "abstain"],
                           extra_env=env)
        assert result["is_gold"] is False
        assert result["verdict"] == "abstain"

        rows_after = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows_after if r["id"] == row_id)
        assert row["held_out"] == 0, "abstain must NOT be gold (held_out=0)"
        assert row["audit_status"] == "abstained"
        assert row["graded_by"] == "human"

    def test_abstain_does_not_increment_finetune_count(self, tmp_path):
        """review-grade --verdict abstain does NOT increment finetune-readiness n."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        n_before = _finetune_readiness(db)
        _capture(db, "abs-ft task", "abs-ft artifact", "improving", 0.7)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]
        _run_json(["review-grade", "--id", row_id, "--verdict", "abstain"], extra_env=env)

        n_after = _finetune_readiness(db)
        assert n_after == n_before, "abstain must NOT change finetune count"

    def test_unsure_competence_not_gold(self, tmp_path):
        """--competence unsure → NOT gold regardless of verdict."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _capture(db, "unsure task", "unsure artifact", "done", 0.7)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]

        result = _run_json(
            ["review-grade", "--id", row_id, "--verdict", "pass",
             "--competence", "unsure"],
            extra_env=env,
        )
        assert result["is_gold"] is False
        rows_after = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows_after if r["id"] == row_id)
        assert row["held_out"] == 0


# ---------------------------------------------------------------------------
# Test: GUARDRAIL — reviewer/self-grade rows never become gold without review-grade
# ---------------------------------------------------------------------------

class TestGuardrailNoSelfGradeGold:
    def test_reviewer_row_not_gold(self, tmp_path):
        """GUARDRAIL: A raw review-capture (graded_by=reviewer) row is never held_out=1."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _capture(db, "self-grade task", "self-grade artifact", "done", 0.9)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        assert len(rows) == 1
        row = rows[0]
        assert row["graded_by"] == "reviewer"
        assert row["held_out"] == 0, "Self-grade must never be gold"

    def test_finetune_count_zero_before_any_grade(self, tmp_path):
        """finetune-readiness n=0 when only pending_audit (self-grade) rows exist."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        # Seed 3 self-grade rows
        for i in range(3):
            _capture(db, f"task-{i}", f"artifact-{i}", "done", 0.8)

        n = _finetune_readiness(db)
        assert n == 0, f"Self-grades must not count as gold; got n={n}"

    def test_gold_only_via_review_grade(self, tmp_path):
        """Gold is created ONLY after calling review-grade, not by review-capture."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _capture(db, "task-A", "artifact-A", "done", 0.8)
        _capture(db, "task-B", "artifact-B", "improving", 0.6)

        # Only grade the first one
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        id_a = next(r["id"] for r in rows if r["task_context"] == "task-A")
        _run_json(["review-grade", "--id", id_a, "--verdict", "pass"], extra_env=env)

        n = _finetune_readiness(db)
        assert n == 1, f"Exactly 1 gold after grading 1 row; got n={n}"


# ---------------------------------------------------------------------------
# Test: progress block values
# ---------------------------------------------------------------------------

class TestProgressBlock:
    def test_gold_n_reflects_graded_count(self, tmp_path):
        """progress.gold_n increments as rows are graded pass."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        for i in range(3):
            _capture(db, f"prog-task-{i}", f"prog-artifact-{i}", "done", 0.7)

        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        ids = [r["id"] for r in rows]

        # Grade 2 out of 3
        for rid in ids[:2]:
            result = _run_json(
                ["review-grade", "--id", rid, "--verdict", "pass"], extra_env=env
            )

        # Check final state
        result = _run_json(["review-grade", "--id", ids[2], "--verdict", "pass"],
                           extra_env=env)
        assert result["progress"]["gold_n"] == 3

    def test_calibrator_ready_flips_at_10(self, tmp_path):
        """calibrator_ready becomes True when gold_n reaches 10."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        for i in range(10):
            _capture(db, f"calib-task-{i}", f"calib-artifact-{i}", "done", 0.7 + i * 0.01)

        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        ids = [r["id"] for r in rows]

        # Grade first 9 — calibrator not yet ready
        for rid in ids[:9]:
            result = _run_json(
                ["review-grade", "--id", rid, "--verdict", "pass"], extra_env=env
            )
        assert result["progress"]["calibrator_ready"] is False

        # Grade 10th — calibrator_ready flips
        result = _run_json(
            ["review-grade", "--id", ids[9], "--verdict", "pass"], extra_env=env
        )
        assert result["progress"]["calibrator_ready"] is True

    def test_reward_ready_flips_at_20(self, tmp_path):
        """reward_ready becomes True when gold_n reaches 20."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        for i in range(20):
            _capture(db, f"rew-task-{i}", f"rew-artifact-{i}", "done",
                     0.6 + (i % 4) * 0.05)

        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        ids = [r["id"] for r in rows]

        for rid in ids[:19]:
            _run_json(["review-grade", "--id", rid, "--verdict", "pass"], extra_env=env)

        result = _run_json(
            ["review-grade", "--id", ids[19], "--verdict", "pass"], extra_env=env
        )
        assert result["progress"]["reward_ready"] is True

    def test_progress_format(self, tmp_path):
        """progress block has correct format strings."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "fmt-task", "fmt-artifact", "done", 0.7)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]
        result = _run_json(
            ["review-grade", "--id", row_id, "--verdict", "pass"], extra_env=env
        )
        prog = result["progress"]
        assert prog["calibrator_at"] == f"{prog['gold_n']}/10"
        assert prog["reward_at"] == f"{prog['gold_n']}/20"

    def test_review_next_progress_block(self, tmp_path):
        """review-next also returns a progress block."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "prog-next-task", "prog-next-artifact", "done", 0.7)

        result = _run_json(["review-next", "--limit", "5"], extra_env=env)
        prog = result["progress"]
        assert "gold_n" in prog
        assert "calibrator_at" in prog
        assert "reward_at" in prog
        assert "calibrator_ready" in prog
        assert "reward_ready" in prog
        assert isinstance(prog["gold_n"], int)


# ---------------------------------------------------------------------------
# Test: error cases
# ---------------------------------------------------------------------------

class TestReviewGradeErrors:
    def test_invalid_id_returns_error(self, tmp_path):
        """review-grade on a non-existent id returns non-zero exit code."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        from overseer.store import Store
        Store(db)  # init
        out, rc = _run(["review-grade", "--id", "nonexistent-id", "--verdict", "pass"],
                       extra_env=env)
        assert rc != 0, "Should fail on unknown id"

    def test_missing_required_args(self, tmp_path):
        """review-grade without required --id fails."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _, rc = _run(["review-grade", "--verdict", "pass"], extra_env=env)
        assert rc != 0


# ---------------------------------------------------------------------------
# Test: /cub-review SKILL.md references review-next and review-grade
# ---------------------------------------------------------------------------

class TestSkillReferences:
    def test_skill_references_review_next(self):
        """SKILL.md must reference review-next command."""
        body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()
        assert "review-next" in body, \
            "SKILL.md must reference 'review-next' command"

    def test_skill_references_review_grade(self):
        """SKILL.md must reference review-grade command."""
        body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()
        assert "review-grade" in body, \
            "SKILL.md must reference 'review-grade' command"

    def test_skill_review_next_uses_limit_flag(self):
        """SKILL.md must use --limit flag with review-next."""
        body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()
        assert "--limit" in body, \
            "SKILL.md must show --limit flag for review-next"

    def test_skill_review_grade_uses_verdict_flag(self):
        """SKILL.md must use --verdict flag with review-grade."""
        body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()
        assert "--verdict" in body, \
            "SKILL.md must show --verdict flag for review-grade"

    def test_skill_states_human_only_gold_guardrail(self):
        """SKILL.md must state the guardrail: only human verdict creates gold."""
        body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()
        # Either the word "guardrail" or "only human" + gold context
        assert "guardrail" in body.lower() or (
            "human" in body and "gold" in body
        ), "SKILL.md must state the guardrail that only human grades create gold"

    def test_skill_references_progress_display(self):
        """SKILL.md must mention progress (calibrator or reward model)."""
        body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()
        assert "progress" in body.lower() or "calibrat" in body.lower(), \
            "SKILL.md must reference progress tracking"

    def test_skill_review_next_real_flags_no_phantom(self):
        """review-next must use real flags only (--limit, --db)."""
        body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()
        # These are the REAL flags for review-next — no phantom flags like --status
        lines_with_review_next = [
            line for line in body.splitlines()
            if "review-next" in line and line.strip().startswith("cub ")
        ]
        for line in lines_with_review_next:
            assert "--status" not in line, \
                f"review-next does not accept --status (phantom flag): {line}"
