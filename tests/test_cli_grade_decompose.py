# tests/test_cli_grade_decompose.py
"""
G2: Decomposed grade tests — integrity model, axis-grade capture, backward-compat.

CRITICAL INTEGRITY INVARIANTS (load-bearing):
- correctness_disposition=machine-verified → NOT correctness gold (held_out=0, provenance=corroborated)
  EVEN WHEN human axes are backed. Machine-verified correctness NEVER becomes correctness gold.
- correctness_disposition=backed-pass/backed-fail → correctness gold (held_out=1, provenance=graded)
  Unchanged from today.
- correctness_disposition=unsure/abstain → NOT gold (today's behavior preserved).
- Human-axis backing (relevance/addressed_ask/obvious_errors/style/completeness backed=True)
  → creates a NEW human-axis gold slice (queryable via human_axis_readiness).
  Does NOT affect held_out or the correctness finetune gate.
- Backward-compat: old-style review-grade (no --correctness-disposition) still works.
- finetune-readiness correctness gate value UNCHANGED by human-axis backing.

Tests use CUB_REVIEW_DB→tmp; NEVER the real ~/.cub/review.db.
"""

import io
import json
import os
import contextlib
import subprocess
import sys
import uuid
import pytest
from overseer import cli
from overseer.store import Store


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, extra_env=None):
    """Run via module entry point, return (stdout, returncode)."""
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


def _run_json(args, extra_env=None):
    out, rc = _run(args, extra_env)
    assert rc == 0, f"Command failed (rc={rc}): stdout={out!r}"
    return json.loads(out)


def _capture(db, task_context=None, artifact=None, reviewer_state="done",
             reviewer_confidence=0.8, est_marginal_gain=None):
    """Seed a pending_audit row via review-capture, return the row id.

    Uses a unique task_context/artifact per call (by default) to avoid content-hash collision
    (review-capture generates a content-hash ID, so identical content produces the same ID).
    """
    uid = str(uuid.uuid4())
    task_context = task_context if task_context is not None else f"ctx-{uid}"
    artifact = artifact if artifact is not None else f"art-{uid}"
    env = {"CUB_REVIEW_DB": db}
    cmd = [
        "review-capture",
        "--task-context", task_context,
        "--artifact", artifact,
        "--reviewer-state", reviewer_state,
        "--reviewer-confidence", str(reviewer_confidence),
    ]
    if est_marginal_gain is not None:
        cmd += ["--est-marginal-gain", str(est_marginal_gain)]
    result = _run_json(cmd, extra_env=env)
    return result["id"]


def _finetune_n(db):
    """Return the correctness gold count (n) from finetune-readiness."""
    data = _run_json(["finetune-readiness", "--db", db])
    return data["n"]


def _get_row(db, row_id):
    """Fetch a single row by id from dataset-list."""
    rows = json.loads(_run(["dataset-list", "--db", db])[0])
    return next((r for r in rows if r["id"] == row_id), None)


def _grade(db, row_id, verdict, competence=None, correctness_disposition=None,
           axis_grades=None):
    """Call review-grade with the given options."""
    env = {"CUB_REVIEW_DB": db}
    cmd = ["review-grade", "--id", row_id, "--verdict", verdict]
    if competence:
        cmd += ["--competence", competence]
    if correctness_disposition:
        cmd += ["--correctness-disposition", correctness_disposition]
    if axis_grades:
        cmd += ["--axis-grades", json.dumps(axis_grades)]
    return _run_json(cmd, extra_env=env)


# ---------------------------------------------------------------------------
# INTEGRITY (load-bearing): machine-verified correctness NEVER becomes gold
# ---------------------------------------------------------------------------

class TestMachineVerifiedNotGold:
    """THE SACRED INVARIANT: machine-verified correctness must never become correctness gold."""

    def test_machine_verified_not_gold(self, tmp_path):
        """LOAD-BEARING: correctness=machine-verified → held_out=0, provenance=corroborated."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)

        # Human axes backed + correctness disposition = machine-verified
        axes = {
            "relevance": {"verdict": "pass", "backed": True},
            "addressed_ask": {"verdict": "pass", "backed": True},
            "obvious_errors": {"verdict": "pass", "backed": True},
            "style": {"verdict": "pass", "backed": True},
            "completeness": {"verdict": "pass", "backed": True},
        }
        result = _grade(db, row_id, "pass",
                        correctness_disposition="machine-verified",
                        axis_grades=axes)

        assert result["is_gold"] is False, (
            "machine-verified correctness MUST NOT be gold; got is_gold=True"
        )
        assert result["correctness_disposition"] == "machine-verified"
        assert result["human_axes_backed"] is True

        row = _get_row(db, row_id)
        assert row["held_out"] == 0, (
            f"machine-verified must have held_out=0 (not correctness gold); got {row['held_out']}"
        )
        assert row["provenance"] == "corroborated", (
            f"machine-verified must have provenance=corroborated; got {row['provenance']!r}"
        )

    def test_machine_verified_does_not_increment_correctness_n(self, tmp_path):
        """LOAD-BEARING: machine-verified correctness does NOT increment finetune-readiness n."""
        db = str(tmp_path / "r.db")
        n_before = _finetune_n(db)

        row_id = _capture(db)
        axes = {"relevance": {"verdict": "pass", "backed": True}}
        _grade(db, row_id, "pass",
               correctness_disposition="machine-verified",
               axis_grades=axes)

        n_after = _finetune_n(db)
        assert n_after == n_before, (
            f"machine-verified must NOT change finetune correctness n: "
            f"{n_before} → {n_after}"
        )

    def test_machine_verified_increments_human_axis_count(self, tmp_path):
        """LOAD-BEARING: machine-verified + human-axes-backed → human_axis slice increments."""
        db = str(tmp_path / "r.db")
        store = Store(db)
        n_ha_before = store.human_axis_readiness()["n_human_axis_backed"]

        row_id = _capture(db)
        axes = {
            "relevance": {"verdict": "pass", "backed": True},
            "addressed_ask": {"verdict": "pass", "backed": True},
        }
        _grade(db, row_id, "pass",
               correctness_disposition="machine-verified",
               axis_grades=axes)

        store2 = Store(db)
        n_ha_after = store2.human_axis_readiness()["n_human_axis_backed"]
        assert n_ha_after == n_ha_before + 1, (
            f"human_axis slice must increment after backing axes: "
            f"{n_ha_before} → {n_ha_after}"
        )

    def test_machine_verified_usable_row_not_abstain(self, tmp_path):
        """A machine-verified + human-axes-backed row is USABLE (not a wasted abstain).

        Today a hard item yields abstain (held_out=0, no data). With G2, the same
        item now yields human-axis gold + corroborated correctness — still not
        correctness gold, but the human-axis signal IS recorded.
        """
        db = str(tmp_path / "r.db")
        row_id = _capture(db, reviewer_state="done")
        axes = {
            "relevance": {"verdict": "pass", "backed": True},
            "style": {"verdict": "pass", "backed": True},
        }
        result = _grade(db, row_id, "pass",
                        correctness_disposition="machine-verified",
                        axis_grades=axes)

        # is_gold=False (not correctness gold), BUT human_axes_backed=True
        assert result["is_gold"] is False
        assert result["human_axes_backed"] is True

        # The row is recorded (not discarded)
        row = _get_row(db, row_id)
        assert row is not None
        # The row has axis_grades stored
        assert row.get("axis_grades") is not None
        assert row["axis_grades"]["relevance"]["backed"] is True


# ---------------------------------------------------------------------------
# backed-pass / backed-fail → correctness gold (unchanged from today)
# ---------------------------------------------------------------------------

class TestBackedPassFailIsGold:
    def test_backed_pass_is_correctness_gold(self, tmp_path):
        """correctness_disposition=backed-pass → held_out=1, provenance=graded."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)

        result = _grade(db, row_id, "pass", correctness_disposition="backed-pass")

        assert result["is_gold"] is True
        assert result["correctness_disposition"] == "backed-pass"

        row = _get_row(db, row_id)
        assert row["held_out"] == 1
        assert row["provenance"] == "graded"
        assert row["human_label"] == "pass"
        assert row["human_competence"] == "backed"

    def test_backed_fail_is_correctness_gold(self, tmp_path):
        """correctness_disposition=backed-fail → held_out=1, provenance=graded."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db, reviewer_state="improving")

        result = _grade(db, row_id, "fail", correctness_disposition="backed-fail")

        assert result["is_gold"] is True
        row = _get_row(db, row_id)
        assert row["held_out"] == 1
        assert row["provenance"] == "graded"
        assert row["human_label"] == "fail"

    def test_backed_pass_increments_correctness_n(self, tmp_path):
        """LOAD-BEARING: backed-pass → correctness n increments (same as today)."""
        db = str(tmp_path / "r.db")
        n_before = _finetune_n(db)

        row_id = _capture(db)
        _grade(db, row_id, "pass", correctness_disposition="backed-pass")

        n_after = _finetune_n(db)
        assert n_after == n_before + 1, (
            f"backed-pass must increment finetune correctness n: {n_before} → {n_after}"
        )

    def test_backed_fail_increments_correctness_n(self, tmp_path):
        """backed-fail → correctness n increments."""
        db = str(tmp_path / "r.db")
        n_before = _finetune_n(db)

        row_id = _capture(db)
        _grade(db, row_id, "fail", correctness_disposition="backed-fail")

        n_after = _finetune_n(db)
        assert n_after == n_before + 1


# ---------------------------------------------------------------------------
# unsure / abstain → NOT gold (today's behavior preserved)
# ---------------------------------------------------------------------------

class TestUnsureAbstainNotGold:
    def test_disposition_unsure_not_gold(self, tmp_path):
        """correctness_disposition=unsure → NOT gold (held_out=0)."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)
        result = _grade(db, row_id, "pass", correctness_disposition="unsure")

        assert result["is_gold"] is False
        row = _get_row(db, row_id)
        assert row["held_out"] == 0

    def test_disposition_abstain_not_gold(self, tmp_path):
        """correctness_disposition=abstain → NOT gold."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)
        result = _grade(db, row_id, "abstain", correctness_disposition="abstain")

        assert result["is_gold"] is False
        row = _get_row(db, row_id)
        assert row["held_out"] == 0

    def test_unsure_does_not_increment_correctness_n(self, tmp_path):
        """correctness_disposition=unsure does NOT increment finetune-readiness n."""
        db = str(tmp_path / "r.db")
        n_before = _finetune_n(db)

        row_id = _capture(db)
        _grade(db, row_id, "pass", correctness_disposition="unsure")

        assert _finetune_n(db) == n_before


# ---------------------------------------------------------------------------
# Backward-compat: legacy single-verdict review-grade still works
# ---------------------------------------------------------------------------

class TestBackwardCompat:
    def test_legacy_pass_backed_still_gold(self, tmp_path):
        """Legacy: review-grade --verdict pass (no --correctness-disposition) → gold."""
        db = str(tmp_path / "r.db")
        n_before = _finetune_n(db)
        row_id = _capture(db)

        # Old-style call — no correctness_disposition, no axis_grades
        env = {"CUB_REVIEW_DB": db}
        result = _run_json(
            ["review-grade", "--id", row_id, "--verdict", "pass"],
            extra_env=env,
        )
        assert result["is_gold"] is True
        assert result["correctness_disposition"] is None

        row = _get_row(db, row_id)
        assert row["held_out"] == 1
        assert row["provenance"] == "graded"
        assert _finetune_n(db) == n_before + 1

    def test_legacy_abstain_not_gold(self, tmp_path):
        """Legacy: review-grade --verdict abstain → NOT gold."""
        db = str(tmp_path / "r.db")
        n_before = _finetune_n(db)
        row_id = _capture(db)

        env = {"CUB_REVIEW_DB": db}
        result = _run_json(
            ["review-grade", "--id", row_id, "--verdict", "abstain"],
            extra_env=env,
        )
        assert result["is_gold"] is False
        assert _finetune_n(db) == n_before

    def test_legacy_unsure_competence_not_gold(self, tmp_path):
        """Legacy: --competence unsure → NOT gold."""
        db = str(tmp_path / "r.db")
        n_before = _finetune_n(db)
        row_id = _capture(db)

        env = {"CUB_REVIEW_DB": db}
        result = _run_json(
            ["review-grade", "--id", row_id, "--verdict", "pass",
             "--competence", "unsure"],
            extra_env=env,
        )
        assert result["is_gold"] is False
        assert _finetune_n(db) == n_before

    def test_legacy_row_axis_grades_none(self, tmp_path):
        """Legacy review-grade row has axis_grades=None (backward-compat)."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)

        env = {"CUB_REVIEW_DB": db}
        _run_json(
            ["review-grade", "--id", row_id, "--verdict", "pass"],
            extra_env=env,
        )
        row = _get_row(db, row_id)
        assert row.get("axis_grades") is None


# ---------------------------------------------------------------------------
# v43 axis_grades round-trip
# ---------------------------------------------------------------------------

class TestAxisGradesRoundTrip:
    def test_axis_grades_stored_and_retrieved(self, tmp_path):
        """v43 migration: axis_grades JSON column stores and retrieves per-axis grades."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)

        axes = {
            "relevance": {"verdict": "pass", "backed": True},
            "addressed_ask": {"verdict": "pass", "backed": True},
            "obvious_errors": {"verdict": "pass", "backed": False},
            "style": {"verdict": "fail", "backed": True},
            "completeness": {"verdict": "pass", "backed": True},
        }
        _grade(db, row_id, "pass",
               correctness_disposition="machine-verified",
               axis_grades=axes)

        row = _get_row(db, row_id)
        ag = row.get("axis_grades")
        assert ag is not None, "axis_grades must be stored"
        assert ag["relevance"]["verdict"] == "pass"
        assert ag["relevance"]["backed"] is True
        assert ag["style"]["verdict"] == "fail"
        assert ag["style"]["backed"] is True
        assert ag["obvious_errors"]["backed"] is False

    def test_correctness_disposition_stored(self, tmp_path):
        """correctness_disposition is stored on the row."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)

        _grade(db, row_id, "pass", correctness_disposition="machine-verified")

        row = _get_row(db, row_id)
        assert row.get("correctness_disposition") == "machine-verified"

    def test_backed_pass_disposition_stored(self, tmp_path):
        """correctness_disposition=backed-pass is stored on the row."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)

        _grade(db, row_id, "pass", correctness_disposition="backed-pass")

        row = _get_row(db, row_id)
        assert row.get("correctness_disposition") == "backed-pass"

    def test_partial_axis_grades_stored(self, tmp_path):
        """Grading only some axes works; unset axes are absent from the JSON."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)

        axes = {"relevance": {"verdict": "pass", "backed": True}}
        _grade(db, row_id, "pass",
               correctness_disposition="machine-verified",
               axis_grades=axes)

        row = _get_row(db, row_id)
        ag = row.get("axis_grades")
        assert ag is not None
        assert "relevance" in ag
        # Other axes not set
        assert "style" not in ag


# ---------------------------------------------------------------------------
# finetune-readiness: correctness gate unchanged; human_axis sub-block added
# ---------------------------------------------------------------------------

class TestFinetuneReadinessHumanAxis:
    def test_human_axis_backing_does_not_change_correctness_n(self, tmp_path):
        """LOAD-BEARING: human-axis backing must NOT change finetune-readiness correctness n.

        The correctness gate is only fed by held_out=1 provenance=graded/adjudicated rows.
        Human-axis-only backing (machine-verified correctness) must leave n unchanged.
        """
        db = str(tmp_path / "r.db")

        # Seed some real correctness gold first
        for _ in range(3):
            rid = _capture(db)
            _grade(db, rid, "pass", correctness_disposition="backed-pass")

        n_correctness_before = _finetune_n(db)
        assert n_correctness_before == 3

        # Now grade a hard item: human axes backed + correctness=machine-verified
        axes = {
            "relevance": {"verdict": "pass", "backed": True},
            "addressed_ask": {"verdict": "pass", "backed": True},
        }
        rid2 = _capture(db)
        _grade(db, rid2, "pass",
               correctness_disposition="machine-verified",
               axis_grades=axes)

        n_correctness_after = _finetune_n(db)
        assert n_correctness_after == n_correctness_before, (
            f"Human-axis backing must NOT change correctness n: "
            f"{n_correctness_before} → {n_correctness_after}"
        )

    def test_finetune_readiness_has_human_axis_subblock(self, tmp_path):
        """finetune-readiness response includes human_axis sub-block (additive)."""
        db = str(tmp_path / "r.db")
        data = _run_json(["finetune-readiness", "--db", db])

        assert "human_axis" in data, "finetune-readiness must include human_axis sub-block"
        ha = data["human_axis"]
        assert "n_human_axis_backed" in ha
        assert "per_axis" in ha
        assert "certified" in ha
        assert ha["certified"] is False

    def test_human_axis_subblock_increments(self, tmp_path):
        """After grading with backed axes, human_axis n_human_axis_backed increments."""
        db = str(tmp_path / "r.db")

        data_before = _run_json(["finetune-readiness", "--db", db])
        n_ha_before = data_before["human_axis"]["n_human_axis_backed"]

        # Grade with backed axes
        axes = {"relevance": {"verdict": "pass", "backed": True}}
        rid = _capture(db)
        _grade(db, rid, "pass",
               correctness_disposition="machine-verified",
               axis_grades=axes)

        data_after = _run_json(["finetune-readiness", "--db", db])
        n_ha_after = data_after["human_axis"]["n_human_axis_backed"]

        assert n_ha_after == n_ha_before + 1, (
            f"human_axis n_human_axis_backed must increment: "
            f"{n_ha_before} → {n_ha_after}"
        )

    def test_correctness_gate_unchanged_by_human_axis_gold(self, tmp_path):
        """Correctness gate (ready/n/agreement) is NOT changed by human-axis backing."""
        db = str(tmp_path / "r.db")

        # Fill correctness gold above threshold
        for _ in range(20):
            rid = _capture(db)
            _grade(db, rid, "pass", correctness_disposition="backed-pass")

        data_before = _run_json(["finetune-readiness", "--db", db])
        n_before = data_before["n"]
        agreement_before = data_before["agreement"]
        ready_before = data_before["ready"]

        # Now add many human-axis-only rows (machine-verified)
        for _ in range(10):
            axes = {"relevance": {"verdict": "pass", "backed": True}}
            rid = _capture(db)
            _grade(db, rid, "pass",
                   correctness_disposition="machine-verified",
                   axis_grades=axes)

        data_after = _run_json(["finetune-readiness", "--db", db])
        assert data_after["n"] == n_before, (
            "Correctness n must be unchanged by human-axis backing"
        )
        assert data_after["agreement"] == agreement_before, (
            "Correctness agreement must be unchanged by human-axis backing"
        )
        assert data_after["ready"] == ready_before, (
            "Correctness ready must be unchanged by human-axis backing"
        )

    def test_human_axis_per_axis_present(self, tmp_path):
        """human_axis sub-block contains per-axis breakdown for all 5 axes."""
        db = str(tmp_path / "r.db")

        axes = {
            "relevance": {"verdict": "pass", "backed": True},
            "style": {"verdict": "fail", "backed": True},
        }
        rid = _capture(db)
        _grade(db, rid, "pass",
               correctness_disposition="machine-verified",
               axis_grades=axes)

        data = _run_json(["finetune-readiness", "--db", db])
        per_axis = data["human_axis"]["per_axis"]
        for ax in ("relevance", "addressed_ask", "obvious_errors", "style", "completeness"):
            assert ax in per_axis, f"per_axis missing {ax}"
            assert "n_backed" in per_axis[ax]
            assert "agreement" in per_axis[ax]


# ---------------------------------------------------------------------------
# /cub-review SKILL.md: structural coherence guard
# ---------------------------------------------------------------------------

class TestSkillMdDecomposedGrade:
    """Structural guard: SKILL.md must reference the decomposed grade flow."""

    def _skill_body(self):
        import pathlib
        return pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    def test_skill_references_correctness_disposition(self):
        """SKILL.md must reference correctness-disposition or decomposed grade."""
        body = self._skill_body()
        assert (
            "correctness-disposition" in body or
            "correctness_disposition" in body or
            "decomposed" in body.lower()
        ), "SKILL.md must mention correctness-disposition or decomposed grade"

    def test_skill_references_machine_verified(self):
        """SKILL.md must explain machine-verified correctness disposition."""
        body = self._skill_body()
        assert "machine-verified" in body, (
            "SKILL.md must document the machine-verified correctness disposition"
        )

    def test_skill_machine_verified_not_gold_explanation(self):
        """SKILL.md must make clear machine-verified is NOT correctness gold."""
        body = self._skill_body()
        # Must explicitly state machine-verified is not gold (in some form)
        assert (
            "NOT certifying" in body or
            "not correctness gold" in body.lower() or
            "never correctness gold" in body.lower() or
            "not gold" in body.lower()
        ), (
            "SKILL.md must explain that machine-verified correctness is NOT correctness gold"
        )

    def test_skill_references_human_judgeable_axes(self):
        """SKILL.md must reference the human-judgeable axes."""
        body = self._skill_body()
        # At least some of the axes must be mentioned
        axes = ["relevance", "addressed_ask", "style", "completeness"]
        found = [ax for ax in axes if ax in body]
        assert len(found) >= 2, (
            f"SKILL.md must reference human-judgeable axes; found: {found}"
        )

    def test_skill_coherence_guard_green(self):
        """Full coherence guard: no phantom flags in the updated SKILL.md."""
        import pathlib
        import re
        body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

        # Plain substring phantom flags (none of these appear legitimately)
        PHANTOM_FLAGS = [
            "--polarity",
            "--expected-verdict",
            "--autograded-verdict",
            "--autograded-confidence",
            "--needs-review",
        ]
        # Word-boundary phantom flags: --correct is phantom but --correctness-disposition is real (G2)
        PHANTOM_FLAGS_WORD = [
            (re.compile(r"--correct(?!ness-)"), "--correct"),
        ]
        violations = []
        for flag in PHANTOM_FLAGS:
            for lineno, line in enumerate(body.splitlines(), 1):
                if flag in line:
                    violations.append(f"  line {lineno}: phantom flag '{flag}': {line.strip()}")
        for pattern, label in PHANTOM_FLAGS_WORD:
            for lineno, line in enumerate(body.splitlines(), 1):
                if pattern.search(line):
                    violations.append(f"  line {lineno}: phantom flag '{label}': {line.strip()}")

        PHANTOM_COMBINATIONS = [
            ("feedback-add", "--text"),
            ("probe-grade", "--human-verdict"),
            ("baseline-guard", '"command"'),
        ]
        for context_kw, flag in PHANTOM_COMBINATIONS:
            for lineno, line in enumerate(body.splitlines(), 1):
                if context_kw in line and flag in line:
                    violations.append(
                        f"  line {lineno}: phantom flag '{flag}' with '{context_kw}': {line.strip()}"
                    )

        assert not violations, "Phantom flags in SKILL.md:\n" + "\n".join(violations)


# ---------------------------------------------------------------------------
# Store-level unit tests: human_axis_readiness + list_human_axis_backed_examples
# ---------------------------------------------------------------------------

class TestStoreHumanAxisMethods:
    def test_empty_db_human_axis_readiness(self, tmp_path):
        """Empty DB → n_human_axis_backed=0, per_axis all 0."""
        store = Store(str(tmp_path / "r.db"))
        result = store.human_axis_readiness()
        assert result["n_human_axis_backed"] == 0
        assert result["certified"] is False
        for ax in ("relevance", "addressed_ask", "obvious_errors", "style", "completeness"):
            assert result["per_axis"][ax]["n_backed"] == 0
            assert result["per_axis"][ax]["agreement"] is None

    def test_list_human_axis_backed_empty(self, tmp_path):
        """list_human_axis_backed_examples returns [] for empty DB."""
        store = Store(str(tmp_path / "r.db"))
        assert store.list_human_axis_backed_examples() == []

    def test_list_human_axis_backed_counts_backed_only(self, tmp_path):
        """list_human_axis_backed_examples only counts rows where at least one axis is backed."""
        store = Store(str(tmp_path / "r.db"))

        # Row with backed axis
        store.add_dataset_example(
            id="r1", task_context="tc", artifact="a", reviewer_state="done",
            reviewer_confidence=0.8, human_label="pass", quality=None, source="real_run",
            held_out=0, graded_by="human", audit_status="abstained",
            human_competence="unsure", provenance="corroborated",
            axis_grades={"relevance": {"verdict": "pass", "backed": True}},
            correctness_disposition="machine-verified",
        )
        # Row with no backed axis
        store.add_dataset_example(
            id="r2", task_context="tc", artifact="a", reviewer_state="done",
            reviewer_confidence=0.8, human_label="pass", quality=None, source="real_run",
            held_out=0, graded_by="human", audit_status="abstained",
            human_competence="unsure", provenance="corroborated",
            axis_grades={"relevance": {"verdict": "pass", "backed": False}},
            correctness_disposition="machine-verified",
        )
        # Old-style row (no axis_grades)
        store.add_dataset_example(
            id="r3", task_context="tc", artifact="a", reviewer_state="done",
            reviewer_confidence=0.8, human_label="pass", quality=None, source="real_run",
            held_out=1, graded_by="human", audit_status="human_confirmed",
            human_competence="backed", provenance="graded",
        )

        backed = store.list_human_axis_backed_examples()
        assert len(backed) == 1
        assert backed[0]["id"] == "r1"

    def test_correctness_gold_corroboration_defense_in_depth(self, tmp_path):
        """Defense in depth: corroborated rows forced held_out=0 by store."""
        store = Store(str(tmp_path / "r.db"))
        store.add_dataset_example(
            id="c1", task_context="tc", artifact="a", reviewer_state="done",
            reviewer_confidence=0.8, human_label="pass", quality=None, source="real_run",
            held_out=1,  # caller tries to set held_out=1
            graded_by="human", audit_status="human_confirmed",
            human_competence="backed",
            provenance="corroborated",  # but provenance=corroborated overrides to held_out=0
        )
        rows = store.list_dataset_examples()
        row = next(r for r in rows if r["id"] == "c1")
        assert row["held_out"] == 0, (
            "corroborated provenance must force held_out=0 (defense in depth)"
        )
