"""H4 — Single human-gold entry point acceptance tests.

INVARIANT: `review-grade` (and `review-grade --provenance adjudicated`) is the ONLY CLI path
that writes graded_by=human / held_out=1 gold. `label-add --graded-by human` is REJECTED.

Tests:
1. LOAD-BEARING: label-add --graded-by human --held-out 1 --human-competence backed → exit 1
2. review-grade (graded) → creates gold (held_out=1, graded_by=human, provenance=graded)
3. review-grade --provenance adjudicated → creates adjudicated gold (held_out=1, provenance=adjudicated)
4. label-add --graded-by reviewer (non-gold) → still works (exit 0)
5. Structural: cub-reviewer-intelligence uses review-grade (not label-add --graded-by human) in R4
6. Structural: cub-verify-loop uses review-grade --provenance adjudicated for divergence path
7. Structural: autonomous orchestrator/worker have no human-gold command (by construction)
"""
import io
import json
import os
import contextlib
import sys
import pathlib
import subprocess
import uuid

import pytest

from overseer import cli
from overseer.store import Store


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, extra_env=None):
    """Run `cub <args>` returning (stdout, returncode) with an isolated review db."""
    env = os.environ.copy()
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


def _capture(db, task_context="ctx", artifact="art", reviewer_state="done",
             reviewer_confidence=0.8, extra_env=None):
    """Seed a pending_audit row via review-capture."""
    env = dict(extra_env or {})
    env["CUB_REVIEW_DB"] = db
    out, rc = _run([
        "review-capture",
        "--task-context", task_context,
        "--artifact", artifact,
        "--reviewer-state", reviewer_state,
        "--reviewer-confidence", str(reviewer_confidence),
    ], extra_env=env)
    assert rc == 0, f"review-capture failed: {out!r}"
    return json.loads(out)


def _seed_row_id(db):
    """Seed one pending_audit row and return its id."""
    out = _capture(db)
    return out["id"]


# ---------------------------------------------------------------------------
# 1. LOAD-BEARING: label-add --graded-by human --held-out 1 is REJECTED
# ---------------------------------------------------------------------------

class TestLabelAddHumanGoldRejected:
    """H4 invariant: label-add MUST NOT create graded_by=human / held_out=1 gold."""

    def test_label_add_graded_by_human_held_out_one_backed_rejected(self, tmp_path):
        """LOAD-BEARING: explicit --graded-by human --held-out 1 --human-competence backed → exit 1."""
        db = str(tmp_path / "r.db")
        Store(db)
        _, rc = _run([
            "label-add", "--db", db,
            "--id", str(uuid.uuid4()),
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "real_run",
            "--held-out", "1",
            "--graded-by", "human",
            "--human-competence", "backed",
        ])
        assert rc == 1, "label-add --graded-by human --held-out 1 --human-competence backed must be rejected (exit 1)"

    def test_label_add_default_graded_by_human_held_out_one_rejected(self, tmp_path):
        """Default --graded-by is 'human'; --held-out 1 with default competence (backed) → exit 1."""
        db = str(tmp_path / "r.db")
        Store(db)
        _, rc = _run([
            "label-add", "--db", db,
            "--id", str(uuid.uuid4()),
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "real_run",
            "--held-out", "1",
        ])
        assert rc == 1, "label-add --held-out 1 with default human+backed must be rejected (exit 1)"

    def test_label_add_adjudicated_provenance_also_rejected(self, tmp_path):
        """label-add --provenance adjudicated --graded-by human --held-out 1 → exit 1.
        The adjudicated path MUST go through review-grade --provenance adjudicated."""
        db = str(tmp_path / "r.db")
        Store(db)
        _, rc = _run([
            "label-add", "--db", db,
            "--id", str(uuid.uuid4()),
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "real_run",
            "--held-out", "1",
            "--graded-by", "human",
            "--human-competence", "backed",
            "--provenance", "adjudicated",
        ])
        assert rc == 1, "label-add with adjudicated provenance for gold must be rejected (exit 1)"

    def test_label_add_no_gold_in_store_after_rejection(self, tmp_path):
        """After rejection, the store must contain no gold rows."""
        db = str(tmp_path / "r.db")
        Store(db)
        ex_id = str(uuid.uuid4())
        _run([
            "label-add", "--db", db,
            "--id", ex_id,
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "real_run",
            "--held-out", "1",
            "--graded-by", "human",
            "--human-competence", "backed",
        ])
        rows = Store(db).list_dataset_examples()
        gold_rows = [r for r in rows if r.get("held_out") == 1]
        assert gold_rows == [], f"No gold rows must be written after rejection; found {gold_rows}"


# ---------------------------------------------------------------------------
# 2. review-grade (graded) creates gold
# ---------------------------------------------------------------------------

class TestReviewGradeCreatesGold:
    """review-grade is the ONLY writer of graded_by=human / held_out=1 gold."""

    def test_review_grade_pass_creates_gold_graded_provenance(self, tmp_path):
        """review-grade --verdict pass → held_out=1, graded_by=human, provenance=graded."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        row_id = _seed_row_id(db)

        out, rc = _run(["review-grade", "--id", row_id, "--verdict", "pass"], extra_env=env)
        assert rc == 0, f"review-grade failed: {out!r}"
        result = json.loads(out)
        assert result["is_gold"] is True
        assert result["provenance"] == "graded"

        rows = Store(db).list_dataset_examples()
        row = next((r for r in rows if r["id"] == row_id), None)
        assert row is not None
        assert row["held_out"] == 1
        assert row["graded_by"] == "human"
        assert row["human_competence"] == "backed"
        assert row["audit_status"] == "human_confirmed"
        assert row["provenance"] == "graded"

    def test_review_grade_fail_creates_gold_graded_provenance(self, tmp_path):
        """review-grade --verdict fail → held_out=1, provenance=graded."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        row_id = _seed_row_id(db)

        out, rc = _run(["review-grade", "--id", row_id, "--verdict", "fail"], extra_env=env)
        assert rc == 0, f"review-grade failed: {out!r}"
        result = json.loads(out)
        assert result["is_gold"] is True
        assert result["provenance"] == "graded"

        row = next(r for r in Store(db).list_dataset_examples() if r["id"] == row_id)
        assert row["held_out"] == 1
        assert row["graded_by"] == "human"

    def test_review_grade_default_provenance_is_graded(self, tmp_path):
        """review-grade without --provenance defaults to provenance=graded."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        row_id = _seed_row_id(db)

        out, rc = _run(["review-grade", "--id", row_id, "--verdict", "pass"], extra_env=env)
        result = json.loads(out)
        assert result["provenance"] == "graded"


# ---------------------------------------------------------------------------
# 3. review-grade --provenance adjudicated creates adjudicated gold
# ---------------------------------------------------------------------------

class TestReviewGradeAdjudicatedGold:
    """review-grade --provenance adjudicated is the verify-loop divergence path."""

    def test_review_grade_adjudicated_creates_gold_adjudicated_provenance(self, tmp_path):
        """review-grade --provenance adjudicated → held_out=1, provenance=adjudicated."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        row_id = _seed_row_id(db)

        out, rc = _run(
            ["review-grade", "--id", row_id, "--verdict", "pass", "--provenance", "adjudicated"],
            extra_env=env,
        )
        assert rc == 0, f"review-grade --provenance adjudicated failed: {out!r}"
        result = json.loads(out)
        assert result["is_gold"] is True
        assert result["provenance"] == "adjudicated"

        row = next(r for r in Store(db).list_dataset_examples() if r["id"] == row_id)
        assert row["held_out"] == 1
        assert row["graded_by"] == "human"
        assert row["human_competence"] == "backed"
        assert row["provenance"] == "adjudicated"

    def test_review_grade_adjudicated_fail_creates_gold(self, tmp_path):
        """review-grade --provenance adjudicated --verdict fail → held_out=1, adjudicated."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        row_id = _seed_row_id(db)

        out, rc = _run(
            ["review-grade", "--id", row_id, "--verdict", "fail", "--provenance", "adjudicated"],
            extra_env=env,
        )
        assert rc == 0
        result = json.loads(out)
        assert result["is_gold"] is True
        assert result["provenance"] == "adjudicated"

        row = next(r for r in Store(db).list_dataset_examples() if r["id"] == row_id)
        assert row["held_out"] == 1
        assert row["provenance"] == "adjudicated"

    def test_review_grade_adjudicated_vs_graded_are_both_gold(self, tmp_path):
        """Both graded and adjudicated provenance rows count as gold (held_out=1)."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}

        # Use distinct ctx/artifact to avoid content-hash deduplication
        cap_graded = _capture(db, task_context="graded-ctx", artifact="graded-art", extra_env=env)
        cap_adjudicated = _capture(
            db, task_context="adjudicated-ctx", artifact="adjudicated-art", extra_env=env
        )
        id_graded = cap_graded["id"]
        id_adjudicated = cap_adjudicated["id"]

        _run(["review-grade", "--id", id_graded, "--verdict", "pass"], extra_env=env)
        _run(
            ["review-grade", "--id", id_adjudicated, "--verdict", "pass",
             "--provenance", "adjudicated"],
            extra_env=env,
        )

        rows = Store(db).list_dataset_examples()
        gold_rows = [r for r in rows if r.get("held_out") == 1]
        assert len(gold_rows) == 2, (
            f"Expected 2 gold rows; got {len(gold_rows)}. Rows: {gold_rows}"
        )
        provenances = {r["provenance"] for r in gold_rows}
        assert "graded" in provenances
        assert "adjudicated" in provenances


# ---------------------------------------------------------------------------
# 4. label-add --graded-by reviewer (non-gold) still works
# ---------------------------------------------------------------------------

class TestLabelAddReviewerStillWorks:
    """H4 backward-compat: reviewer rows and synthetic rows still work via label-add."""

    def test_label_add_graded_by_reviewer_succeeds(self, tmp_path):
        """label-add --graded-by reviewer → succeeds (reviewer rows are never gold)."""
        db = str(tmp_path / "r.db")
        Store(db)
        ex_id = str(uuid.uuid4())
        _, rc = _run([
            "label-add", "--db", db,
            "--id", ex_id,
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "real_run",
            "--graded-by", "reviewer",
        ])
        assert rc == 0, "label-add --graded-by reviewer must succeed"
        rows = Store(db).list_dataset_examples()
        row = next((r for r in rows if r["id"] == ex_id), None)
        assert row is not None
        assert row["graded_by"] == "reviewer"
        assert row["held_out"] == 0  # reviewer rows are never held-out gold

    def test_label_add_synthetic_source_contrast_probe_succeeds(self, tmp_path):
        """label-add --source contrast_probe is a synthetic source and never becomes gold."""
        db = str(tmp_path / "r.db")
        Store(db)
        ex_id = str(uuid.uuid4())
        _, rc = _run([
            "label-add", "--db", db,
            "--id", ex_id,
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "contrast_probe",
            "--held-out", "1",
            "--graded-by", "human",
            "--human-competence", "backed",
        ])
        assert rc == 0, "label-add --source contrast_probe must succeed (synthetic, not gold)"
        rows = Store(db).list_dataset_examples()
        row = next((r for r in rows if r["id"] == ex_id), None)
        assert row is not None
        # Synthetic source forces held_out=0 regardless of --held-out 1
        assert row["held_out"] == 0

    def test_label_add_human_unsure_competence_held_out_zero_succeeds(self, tmp_path):
        """label-add --graded-by human --human-competence unsure → not gold, not rejected."""
        db = str(tmp_path / "r.db")
        Store(db)
        ex_id = str(uuid.uuid4())
        _, rc = _run([
            "label-add", "--db", db,
            "--id", ex_id,
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "real_run",
            "--graded-by", "human",
            "--human-competence", "unsure",
        ])
        assert rc == 0, "label-add --human-competence unsure must not be rejected"

    def test_label_add_corroboration_source_succeeds(self, tmp_path):
        """label-add --source corroboration --provenance corroborated → succeeds, held_out=0.
        Corroboration label-add is the legitimate verify-loop convergence write path."""
        db = str(tmp_path / "r.db")
        Store(db)
        ex_id = str(uuid.uuid4())
        out, rc = _run([
            "label-add", "--db", db,
            "--id", ex_id,
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "corroboration",
            "--provenance", "corroborated",
            "--graded-by", "reviewer",
        ])
        assert rc == 0, "label-add --source corroboration must succeed"
        result = json.loads(out)
        assert result["held_out"] == 0  # corroborated is never gold


# ---------------------------------------------------------------------------
# 5. Structural: cub-reviewer-intelligence R4 uses review-grade (not label-add --graded-by human)
# ---------------------------------------------------------------------------

class TestReviewerIntelligenceSkillH4:
    """H4 documentation: cub-reviewer-intelligence SKILL.md must use review-grade for R4."""

    def setup_method(self):
        self.body = pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()

    def test_ri_skill_r4_uses_review_grade(self):
        """R4 must use cub review-grade (not label-add) as the gold-promotion command."""
        assert "cub review-grade" in self.body, (
            "cub-reviewer-intelligence R4 must document 'cub review-grade' as gold-promotion path"
        )

    def test_ri_skill_h4_single_entry_point_documented(self):
        """H4 SINGLE ENTRY POINT must be documented in the SKILL.md."""
        body_lower = self.body.lower()
        assert "single entry point" in body_lower or "h4" in self.body, (
            "H4 single entry point invariant must be documented in cub-reviewer-intelligence SKILL.md"
        )

    def test_ri_skill_label_add_graded_by_human_rejected_documented(self):
        """SKILL.md must document that label-add --graded-by human is REJECTED."""
        assert "label-add" in self.body and "REJECTED" in self.body, (
            "SKILL.md must document that label-add --graded-by human is REJECTED for gold writes"
        )

    def test_ri_skill_review_grade_has_graded_by_human_semantics(self):
        """SKILL.md must document that review-grade writes graded_by=human semantics."""
        assert "--graded-by human" in self.body, (
            "SKILL.md must mention '--graded-by human' semantics written by review-grade"
        )

    def test_ri_skill_review_grade_has_held_out_1_for_gold(self):
        """SKILL.md must document that review-grade writes held_out=1 (gold)."""
        assert "--held-out 1" in self.body or "held_out=1" in self.body, (
            "SKILL.md must document '--held-out 1' (gold) written by review-grade"
        )

    def test_ri_skill_review_grade_has_human_confirmed_audit_status(self):
        """SKILL.md must document that review-grade writes --audit-status human_confirmed."""
        assert "--audit-status human_confirmed" in self.body or "audit_status=human_confirmed" in self.body, (
            "SKILL.md must document '--audit-status human_confirmed' written by review-grade"
        )


# ---------------------------------------------------------------------------
# 6. Structural: cub-verify-loop uses review-grade --provenance adjudicated for divergence
# ---------------------------------------------------------------------------

class TestVerifyLoopSkillH4:
    """H4 documentation: cub-verify-loop SKILL.md must use review-grade for adjudication."""

    def setup_method(self):
        self.body = pathlib.Path(
            "cub/skills/cub-verify-loop/SKILL.md"
        ).read_text()

    def test_vl_skill_divergence_uses_review_grade_adjudicated(self):
        """L4 DIVERGENCE path must use review-grade --provenance adjudicated."""
        assert "review-grade" in self.body, (
            "cub-verify-loop must document 'review-grade' for divergence path"
        )
        assert "--provenance adjudicated" in self.body, (
            "cub-verify-loop must document '--provenance adjudicated' for divergence path"
        )

    def test_vl_skill_h4_invariant_documented(self):
        """H4 single entry point must be documented in cub-verify-loop SKILL.md."""
        assert "H4" in self.body or "single entry point" in self.body.lower(), (
            "H4 invariant must be documented in cub-verify-loop SKILL.md"
        )

    def test_vl_skill_label_add_db_not_used_for_adjudication(self):
        """cub-verify-loop must NOT use 'label-add --db' in code blocks (routes to wrong db)."""
        # Only check inside code blocks (``` fenced sections) to avoid false positives from
        # explanatory prose that references the old label-add path.
        in_code_block = False
        for line in self.body.splitlines():
            if line.strip().startswith("```"):
                in_code_block = not in_code_block
                continue
            if in_code_block and "label-add" in line and "--db" in line:
                pytest.fail(
                    f"cub-verify-loop must not use 'label-add --db' in a code block "
                    f"(routes to wrong per-project db); found: {line!r}"
                )


# ---------------------------------------------------------------------------
# 7. Structural: autonomous orchestrator/worker have no human-gold command (by construction)
# ---------------------------------------------------------------------------

class TestAutonomousLoopNoHumanGold:
    """By construction: the autonomous loop (orchestrator/worker) NEVER writes human gold.

    The orchestrator uses review-capture (always graded_by=reviewer, held_out=0).
    The worker produces artifacts; it does not label them as human gold.
    Only /cub-review (the human interactive path) calls review-grade.
    """

    def test_orchestrator_skill_uses_review_capture_not_review_grade(self):
        """cub-orchestrator SKILL.md uses review-capture (autonomous), not review-grade (human)."""
        body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
        assert "review-capture" in body, (
            "cub-orchestrator must use review-capture for autonomous provisional grade"
        )

    def test_orchestrator_skill_review_capture_not_graded_by_human(self):
        """cub-orchestrator SKILL.md must document that review-capture writes graded_by=reviewer."""
        body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
        assert "graded_by=reviewer" in body, (
            "cub-orchestrator must document that review-capture writes graded_by=reviewer"
        )

    def test_orchestrator_skill_no_human_gold_command(self):
        """cub-orchestrator SKILL.md must not contain a review-grade call.

        The human promotes rows to gold via /cub-review; the orchestrator never calls review-grade.
        """
        body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
        # The orchestrator documents that 'review-grade' is done by the HUMAN via /cub-review,
        # but the orchestrator itself does not issue review-grade calls.
        # Check: if 'cub review-grade' (the executable command) appears in the body,
        # it must only appear in descriptions, not as an action the orchestrator takes.
        # We test this by checking the orchestrator only references review-grade as what the HUMAN does.
        lines_with_review_grade = [
            line for line in body.splitlines()
            if "review-grade" in line and not line.strip().startswith("#") and not line.strip().startswith(">")
            and "human" in line.lower() or "/cub-review" in line
        ]
        # If review-grade appears as a command in the orchestrator (not in a note about human path),
        # that would be a violation. The test checks the skill doesn't issue it autonomously.
        # A softer structural check: the skill must NOT contain a bare `cub review-grade` as a command
        # the orchestrator calls in its operational flow (it can mention it as the human step).
        import re
        # Find code block lines with `cub review-grade`
        in_code_block = False
        for line in body.splitlines():
            if line.strip().startswith("```"):
                in_code_block = not in_code_block
            if in_code_block and "review-grade" in line and "cub review-grade" in line:
                pytest.fail(
                    f"cub-orchestrator must not call review-grade autonomously (that is the human path); "
                    f"found in code block: {line!r}"
                )

    def test_review_capture_always_reviewer_not_human(self, tmp_path):
        """review-capture always writes graded_by=reviewer, held_out=0 (enforced by CLI)."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        out = _capture(db, extra_env=env)

        row = next(r for r in Store(db).list_dataset_examples() if r["id"] == out["id"])
        assert row["graded_by"] == "reviewer", "review-capture must write graded_by=reviewer"
        assert row["held_out"] == 0, "review-capture must write held_out=0 (not gold)"
        assert row["audit_status"] == "pending_audit"


# ---------------------------------------------------------------------------
# 8. LOAD-BEARING: replay-label CANNOT mint human gold (H4 completeness fix)
# ---------------------------------------------------------------------------

def _setup_job_for_replay(db):
    """Seed one job + iteration in the given DB for replay-label tests."""
    s = Store(db)
    s.create_job("j1", "brief.yaml", "goal X", "/wt/j1", "branch/j1", "sha1", 3)
    s.add_iteration("j1", 0, "report", "done", "looks good", "abc123",
                    confidence=0.9, diff="diff content")
    return "j1"


class TestReplayLabelCannotMintHumanGold:
    """H4 completeness fix: replay-label replays the REVIEWER, not a human judgment.

    Before this fix (critic objection 0.95), replay-label could produce
    held_out=1 + graded_by=human by not specifying graded_by= (defaulting to 'human')
    and computing held=1 when --held-out 1 + --human-competence backed.

    After the fix: replay-label ALWAYS writes graded_by='reviewer' and held_out=0.
    Human gold MUST go through review-grade (+ --provenance adjudicated).
    """

    def test_replay_label_backed_held_out_one_does_not_create_gold(self, tmp_path):
        """LOAD-BEARING: replay-label --held-out 1 --human-label pass --human-competence backed
        must NOT create held_out=1/graded_by=human gold. Was the H4 escape before the fix."""
        db = str(tmp_path / "o.db")
        _setup_job_for_replay(db)

        out, rc = _run([
            "replay-label", "--db", db, "--job-id", "j1",
            "--human-label", "pass", "--held-out", "1",
            "--human-competence", "backed",
        ])
        assert rc == 0, f"replay-label must succeed (exit 0): {out!r}"

        result = json.loads(out)
        assert result["held_out"] == 0, (
            "replay-label must NEVER write held_out=1: reviewer replays are not human gold"
        )
        assert result.get("graded_by") == "reviewer", (
            "replay-label must write graded_by='reviewer': it is a reviewer replay, not a human judgment"
        )

        # Confirm the DB row: no gold created
        rows = Store(db).list_dataset_examples()
        gold = [r for r in rows if r.get("held_out") == 1 and r.get("graded_by") == "human"]
        assert gold == [], (
            f"replay-label must create no graded_by=human held_out=1 gold; found: {gold}"
        )

    def test_replay_label_default_args_does_not_create_gold(self, tmp_path):
        """replay-label with defaults (human-competence=backed implicit) + --held-out 1
        must not create gold. This was the default escape path."""
        db = str(tmp_path / "o.db")
        _setup_job_for_replay(db)

        out, rc = _run([
            "replay-label", "--db", db, "--job-id", "j1",
            "--human-label", "pass", "--held-out", "1",
        ])
        assert rc == 0
        result = json.loads(out)
        assert result["held_out"] == 0, "replay-label default args must not produce held_out=1"
        assert result.get("graded_by") == "reviewer"

        rows = Store(db).list_dataset_examples()
        gold = [r for r in rows if r.get("held_out") == 1 and r.get("graded_by") == "human"]
        assert gold == [], f"No gold rows must exist after replay-label; found: {gold}"

    def test_replay_label_finetune_readiness_gold_n_stays_zero(self, tmp_path):
        """After replay-label --held-out 1 --human-label pass --human-competence backed,
        finetune-readiness gold n must remain 0 (the row is a reviewer replay, not gold)."""
        db = str(tmp_path / "o.db")
        _setup_job_for_replay(db)

        _run([
            "replay-label", "--db", db, "--job-id", "j1",
            "--human-label", "pass", "--held-out", "1",
            "--human-competence", "backed",
        ])

        rows = Store(db).list_dataset_examples()
        gold_n = sum(
            1 for r in rows
            if r.get("held_out") == 1
            and r.get("graded_by") == "human"
            and r.get("human_competence") == "backed"
        )
        assert gold_n == 0, (
            f"finetune-readiness gold n must be 0 after replay-label; got {gold_n}"
        )

    def test_replay_label_writes_reviewer_graded_by_in_db(self, tmp_path):
        """replay-label row in DB must have graded_by='reviewer' (not 'human')."""
        db = str(tmp_path / "o.db")
        _setup_job_for_replay(db)

        out, rc = _run([
            "replay-label", "--db", db, "--job-id", "j1",
            "--human-label", "pass", "--held-out", "1",
            "--human-competence", "backed",
        ])
        assert rc == 0
        ex_id = json.loads(out)["id"]

        rows = Store(db).list_dataset_examples()
        row = next((r for r in rows if r["id"] == ex_id), None)
        assert row is not None
        assert row["graded_by"] == "reviewer", (
            f"replay-label DB row must have graded_by='reviewer', got {row['graded_by']!r}"
        )
        assert row["held_out"] == 0, (
            f"replay-label DB row must have held_out=0, got {row['held_out']!r}"
        )


# ---------------------------------------------------------------------------
# 9. COMPLETENESS: enumerate all add_dataset_example callers; only review-grade mints gold
# ---------------------------------------------------------------------------

class TestCompleteness_AddDatasetExampleCallers:
    """Completeness test: assert that ONLY review-grade can produce held_out=1+graded_by=human.

    This test audits the known callers of store.add_dataset_example and verifies by
    exercising each caller that the only one producing human gold is review-grade.

    Audit results (as of H4 fix):
      - review-capture   (cli.py ~3049): hardcodes graded_by='reviewer', held_out=0. SAFE.
      - review-grade     (cli.py ~3462): the ONE legitimate human-gold writer. INTENTIONAL.
      - label-add        (cli.py ~4058): guarded — rejects graded_by=human+held_out=1+backed. SAFE.
      - replay-label     (cli.py ~4204): H4 fix — now hardcodes graded_by='reviewer', held_out=0. SAFE.
    """

    def test_review_capture_never_human_gold(self, tmp_path):
        """review-capture always produces graded_by=reviewer, held_out=0. Cannot be overridden."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        out = _capture(db, extra_env=env)

        row = next(r for r in Store(db).list_dataset_examples() if r["id"] == out["id"])
        assert row["graded_by"] == "reviewer"
        assert row["held_out"] == 0

    def test_label_add_human_gold_is_rejected(self, tmp_path):
        """label-add --graded-by human --held-out 1 --human-competence backed → exit 1 (rejected)."""
        db = str(tmp_path / "r.db")
        Store(db)
        _, rc = _run([
            "label-add", "--db", db,
            "--id", str(uuid.uuid4()),
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "pass",
            "--source", "real_run",
            "--held-out", "1",
            "--graded-by", "human",
            "--human-competence", "backed",
        ])
        assert rc == 1, "label-add must reject human gold (exit 1)"

    def test_replay_label_never_human_gold(self, tmp_path):
        """replay-label always produces graded_by=reviewer, held_out=0. Cannot mint gold."""
        db = str(tmp_path / "o.db")
        _setup_job_for_replay(db)

        out, rc = _run([
            "replay-label", "--db", db, "--job-id", "j1",
            "--human-label", "pass", "--held-out", "1",
            "--human-competence", "backed",
        ])
        assert rc == 0
        result = json.loads(out)
        assert result["held_out"] == 0
        assert result.get("graded_by") == "reviewer"

        rows = Store(db).list_dataset_examples()
        human_gold = [
            r for r in rows
            if r.get("held_out") == 1 and r.get("graded_by") == "human"
        ]
        assert human_gold == [], f"replay-label must not write human gold; found {human_gold}"

    def test_review_grade_is_only_human_gold_writer(self, tmp_path):
        """Positive control: review-grade CAN write held_out=1+graded_by=human.
        All other callers cannot. Confirms the single entry point invariant."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        row_id = _seed_row_id(db)

        out, rc = _run(["review-grade", "--id", row_id, "--verdict", "pass"], extra_env=env)
        assert rc == 0
        result = json.loads(out)
        assert result["is_gold"] is True

        rows = Store(db).list_dataset_examples()
        gold = [r for r in rows if r.get("held_out") == 1 and r.get("graded_by") == "human"]
        assert len(gold) == 1, f"Exactly one human-gold row should exist; got {len(gold)}"
        assert gold[0]["id"] == row_id
