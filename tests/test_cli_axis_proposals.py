# tests/test_cli_axis_proposals.py
"""
C1: Machine per-axis proposals — axis_proposals (v44) round-trip, review-next card
surfacing, SKILL.md structural coherence, and INTEGRITY invariants.

CRITICAL INTEGRITY INVARIANTS (load-bearing):
- axis_proposals (machine proposals stored by review-capture --axis-verdicts) are NEVER gold.
  Only review-grade --axis-grades (explicit human backing) creates human-axis gold.
- A user CONFIRMING the machine's per-axis proposals records the USER's backing (genuine
  human judgment). But the machine proposals alone, without user action, are NEVER gold.
- correctness gold rule unchanged (G2): backed-pass/backed-fail only.
- axis_proposals column is DISTINCT from axis_grades column (human backing).
- Degrade gracefully: null axis_proposals → card still works; axis_proposals absent from
  old rows → card still surfaces without axis_proposals (backward-compat).

Tests use CUB_REVIEW_DB→tmp; NEVER the real ~/.cub/review.db.
"""

import json
import os
import pathlib
import subprocess
import sys
import uuid

import pytest

from overseer.store import Store


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, extra_env=None):
    """Run `cub <args>` via module entry point, return (stdout, returncode)."""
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
             reviewer_confidence=0.85, axis_verdicts=None):
    """Seed a pending_audit row via review-capture, return the row id."""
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
    if axis_verdicts is not None:
        cmd += ["--axis-verdicts", json.dumps(axis_verdicts)]
    result = _run_json(cmd, extra_env=env)
    return result["id"]


def _get_row(db, row_id):
    """Fetch a single row by id from dataset-list."""
    rows_out, _ = _run(["dataset-list", "--db", db])
    rows = json.loads(rows_out)
    return next((r for r in rows if r["id"] == row_id), None)


def _review_next(db, limit=5):
    """Pull review-next cards from the db."""
    return _run_json(["review-next", "--limit", str(limit), "--db", db])


def _grade(db, row_id, verdict, correctness_disposition=None, axis_grades=None):
    """Call review-grade with the given options."""
    env = {"CUB_REVIEW_DB": db}
    cmd = ["review-grade", "--id", row_id, "--verdict", verdict]
    if correctness_disposition:
        cmd += ["--correctness-disposition", correctness_disposition]
    if axis_grades:
        cmd += ["--axis-grades", json.dumps(axis_grades)]
    return _run_json(cmd, extra_env=env)


# ---------------------------------------------------------------------------
# v44 migration: axis_proposals column
# ---------------------------------------------------------------------------

class TestV44MigrationAxisProposals:
    def test_store_has_axis_proposals_column(self, tmp_path):
        """v44 migration adds axis_proposals column to dataset_examples."""
        store = Store(str(tmp_path / "r.db"))
        # Add a row with axis_proposals — should not raise
        store.add_dataset_example(
            id="test-v44",
            task_context="test", artifact="art", reviewer_state="done",
            reviewer_confidence=0.8, human_label="", quality=None,
            source="real_run", held_out=0, graded_by="reviewer",
            audit_status="pending_audit", human_competence="backed",
            axis_proposals={
                "relevance": {"verdict": "pass", "confidence": 0.9},
                "addressed_ask": {"verdict": "pass", "confidence": 0.85},
            },
        )
        rows = store.list_dataset_examples()
        row = next(r for r in rows if r["id"] == "test-v44")
        assert row["axis_proposals"] is not None
        assert row["axis_proposals"]["relevance"]["verdict"] == "pass"
        assert abs(row["axis_proposals"]["addressed_ask"]["confidence"] - 0.85) < 1e-9

    def test_axis_proposals_null_when_not_set(self, tmp_path):
        """axis_proposals is None when not passed (backward-compat)."""
        store = Store(str(tmp_path / "r.db"))
        store.add_dataset_example(
            id="no-proposals",
            task_context="test", artifact="art", reviewer_state="done",
            reviewer_confidence=0.8, human_label="", quality=None,
            source="real_run", held_out=0, graded_by="reviewer",
            audit_status="pending_audit", human_competence="backed",
        )
        rows = store.list_dataset_examples()
        row = next(r for r in rows if r["id"] == "no-proposals")
        assert row.get("axis_proposals") is None

    def test_axis_proposals_distinct_from_axis_grades(self, tmp_path):
        """axis_proposals and axis_grades are stored as distinct columns."""
        store = Store(str(tmp_path / "r.db"))
        store.add_dataset_example(
            id="distinct-cols",
            task_context="test", artifact="art", reviewer_state="done",
            reviewer_confidence=0.8, human_label="pass", quality=None,
            source="real_run", held_out=0, graded_by="human",
            audit_status="human_confirmed", human_competence="backed",
            axis_grades={"relevance": {"verdict": "pass", "backed": True}},
            axis_proposals={"relevance": {"verdict": "pass", "confidence": 0.9}},
        )
        rows = store.list_dataset_examples()
        row = next(r for r in rows if r["id"] == "distinct-cols")
        # Both columns present and contain different structures
        assert row["axis_grades"] is not None
        assert row["axis_proposals"] is not None
        assert "backed" in row["axis_grades"]["relevance"]
        assert "confidence" in row["axis_proposals"]["relevance"]
        # They are independent — backed is NOT in proposals, confidence is NOT in grades
        assert "confidence" not in row["axis_grades"]["relevance"]
        assert "backed" not in row["axis_proposals"]["relevance"]


# ---------------------------------------------------------------------------
# review-capture --axis-verdicts round-trip
# ---------------------------------------------------------------------------

class TestReviewCaptureAxisVerdicts:
    def test_axis_verdicts_stored_as_axis_proposals(self, tmp_path):
        """review-capture --axis-verdicts stores data in axis_proposals column."""
        db = str(tmp_path / "r.db")
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "addressed_ask": {"verdict": "pass", "confidence": 0.85},
            "obvious_errors": {"verdict": "pass", "confidence": 0.9},
            "style": {"verdict": "na", "confidence": None},
            "completeness": {"verdict": "pass", "confidence": 0.8},
            "correctness": {"verdict": "pass", "confidence": 0.85},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)
        row = _get_row(db, row_id)

        assert row is not None
        ap = row.get("axis_proposals")
        assert ap is not None, "axis_proposals must be stored from --axis-verdicts"
        assert ap["relevance"]["verdict"] == "pass"
        assert abs(ap["relevance"]["confidence"] - 0.9) < 1e-9
        assert ap["style"]["verdict"] == "na"
        assert ap["style"]["confidence"] is None

    def test_axis_verdicts_absent_axis_proposals_null(self, tmp_path):
        """review-capture without --axis-verdicts → axis_proposals null (backward-compat)."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)  # no axis_verdicts
        row = _get_row(db, row_id)
        assert row.get("axis_proposals") is None

    def test_axis_verdicts_partial_axes(self, tmp_path):
        """Partial axis_verdicts (not all axes) are stored correctly."""
        db = str(tmp_path / "r.db")
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "correctness": {"verdict": "fail", "confidence": 0.7},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)
        row = _get_row(db, row_id)
        ap = row.get("axis_proposals")
        assert ap is not None
        assert ap["relevance"]["verdict"] == "pass"
        assert ap["correctness"]["verdict"] == "fail"
        # Other axes not present in the partial proposals
        assert "style" not in ap

    def test_axis_verdicts_invalid_json_returns_error(self, tmp_path):
        """Invalid --axis-verdicts JSON → non-zero exit code."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}
        out, rc = _run([
            "review-capture",
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "done",
            "--reviewer-confidence", "0.8",
            "--axis-verdicts", "{not valid json",
        ], extra_env=env)
        assert rc != 0, "Invalid JSON should return non-zero exit code"

    def test_axis_proposals_is_self_grade_never_gold(self, tmp_path):
        """LOAD-BEARING: rows with axis_proposals are still self-grades (graded_by=reviewer, held_out=0)."""
        db = str(tmp_path / "r.db")
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "correctness": {"verdict": "pass", "confidence": 0.85},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)
        row = _get_row(db, row_id)
        assert row["held_out"] == 0, "GUARDRAIL: review-capture rows with axis_proposals are NEVER gold"
        assert row["graded_by"] == "reviewer", "GUARDRAIL: graded_by must remain 'reviewer'"
        assert row["human_label"] == "", "GUARDRAIL: human_label must be empty string"


# ---------------------------------------------------------------------------
# review-next card surfaces axis_proposals
# ---------------------------------------------------------------------------

class TestReviewNextAxisProposals:
    def test_card_includes_axis_proposals_when_present(self, tmp_path):
        """review-next card includes axis_proposals when stored on the row."""
        db = str(tmp_path / "r.db")
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "addressed_ask": {"verdict": "pass", "confidence": 0.85},
            "obvious_errors": {"verdict": "pass", "confidence": 0.9},
            "style": {"verdict": "na", "confidence": None},
            "completeness": {"verdict": "pass", "confidence": 0.8},
            "correctness": {"verdict": "pass", "confidence": 0.85},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)
        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)

        assert card is not None
        ap = card.get("axis_proposals")
        assert ap is not None, "review-next card must include axis_proposals when stored"

        # Each axis has proposed_verdict, confidence, applicable
        for ax in ("relevance", "addressed_ask", "obvious_errors", "style", "completeness", "correctness"):
            assert ax in ap, f"axis_proposals card missing axis: {ax}"
            assert "proposed_verdict" in ap[ax]
            assert "confidence" in ap[ax]
            assert "applicable" in ap[ax]

        # na → applicable=False
        assert ap["style"]["applicable"] is False
        assert ap["style"]["proposed_verdict"] == "na"

        # pass → applicable=True
        assert ap["relevance"]["applicable"] is True
        assert ap["relevance"]["proposed_verdict"] == "pass"

    def test_card_axis_proposals_null_when_not_stored(self, tmp_path):
        """review-next card has axis_proposals=None when not stored (old row, backward-compat)."""
        db = str(tmp_path / "r.db")
        row_id = _capture(db)  # no axis_verdicts
        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        assert card is not None
        assert card.get("axis_proposals") is None

    def test_card_applicable_false_for_na_axes(self, tmp_path):
        """na verdict in axis_proposals → applicable=False on the card."""
        db = str(tmp_path / "r.db")
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "style": {"verdict": "na", "confidence": None},
            "correctness": {"verdict": "na", "confidence": None},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)
        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        assert card is not None
        ap = card["axis_proposals"]
        assert ap["style"]["applicable"] is False
        assert ap["correctness"]["applicable"] is False
        assert ap["relevance"]["applicable"] is True

    def test_card_missing_axis_in_proposals_marked_not_applicable(self, tmp_path):
        """Axes not present in stored proposals appear in card with applicable=False."""
        db = str(tmp_path / "r.db")
        # Only store 2 axes
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "correctness": {"verdict": "pass", "confidence": 0.85},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)
        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        assert card is not None
        ap = card["axis_proposals"]
        # All 6 axes present in the card output
        for ax in ("relevance", "addressed_ask", "obvious_errors", "style", "completeness", "correctness"):
            assert ax in ap
        # Only stored axes are applicable
        assert ap["relevance"]["applicable"] is True
        assert ap["correctness"]["applicable"] is True
        # Unstored axes → applicable=False
        assert ap["addressed_ask"]["applicable"] is False
        assert ap["style"]["applicable"] is False

    def test_card_axis_proposals_confidence_is_float_or_none(self, tmp_path):
        """Confidence values in card axis_proposals are float or None (not string)."""
        db = str(tmp_path / "r.db")
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "style": {"verdict": "na", "confidence": None},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)
        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        ap = card["axis_proposals"]
        conf = ap["relevance"]["confidence"]
        assert conf is None or isinstance(conf, float), \
            f"confidence must be float or None, got {type(conf)}"
        assert ap["style"]["confidence"] is None


# ---------------------------------------------------------------------------
# INTEGRITY: axis_proposals alone NEVER create gold
# ---------------------------------------------------------------------------

class TestAxisProposalsNeverGold:
    def test_axis_proposals_alone_never_gold(self, tmp_path):
        """LOAD-BEARING: capturing with axis_verdicts does NOT create gold.

        Machines proposals stored in axis_proposals column NEVER create
        human-axis gold or correctness gold. Only review-grade --axis-grades
        (explicit human backing) creates human-axis gold.
        """
        db = str(tmp_path / "r.db")
        store = Store(db)

        n_before = store.human_axis_readiness()["n_human_axis_backed"]

        # Capture with rich axis_verdicts (machine proposals for all axes)
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.95},
            "addressed_ask": {"verdict": "pass", "confidence": 0.9},
            "obvious_errors": {"verdict": "pass", "confidence": 0.95},
            "style": {"verdict": "pass", "confidence": 0.8},
            "completeness": {"verdict": "pass", "confidence": 0.85},
            "correctness": {"verdict": "pass", "confidence": 0.9},
        }
        _capture(db, axis_verdicts=axis_verdicts)

        store2 = Store(db)
        n_after = store2.human_axis_readiness()["n_human_axis_backed"]

        assert n_after == n_before, (
            f"INTEGRITY VIOLATION: axis_proposals (machine proposals) must NEVER create "
            f"human-axis gold: n_human_axis_backed went {n_before} → {n_after}"
        )

    def test_axis_proposals_do_not_affect_correctness_gold(self, tmp_path):
        """axis_proposals (machine) do NOT affect finetune-readiness correctness n."""
        db = str(tmp_path / "r.db")

        n_before_out = _run_json(["finetune-readiness", "--db", db])
        n_before = n_before_out["n"]

        # Capture with axis_verdicts
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "correctness": {"verdict": "pass", "confidence": 0.9},
        }
        _capture(db, axis_verdicts=axis_verdicts)

        n_after_out = _run_json(["finetune-readiness", "--db", db])
        n_after = n_after_out["n"]

        assert n_after == n_before, (
            f"axis_proposals must NOT affect correctness n: {n_before} → {n_after}"
        )

    def test_human_backing_via_review_grade_creates_gold(self, tmp_path):
        """POSITIVE: review-grade --axis-grades (human backing) DOES create human-axis gold.

        The user confirming the machine's per-axis proposals is genuine human judgment.
        This records human-axis gold (distinct from correctness gold).
        """
        db = str(tmp_path / "r.db")
        store = Store(db)
        n_before = store.human_axis_readiness()["n_human_axis_backed"]

        # Capture with axis_verdicts (machine proposals)
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "completeness": {"verdict": "pass", "confidence": 0.8},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)

        # Human CONFIRMS the machine's proposals via review-grade --axis-grades
        # This is the user's explicit backing (genuine human judgment)
        axis_grades = {
            "relevance": {"verdict": "pass", "backed": True},
            "completeness": {"verdict": "pass", "backed": True},
        }
        result = _grade(db, row_id, "pass",
                        correctness_disposition="machine-verified",
                        axis_grades=axis_grades)
        assert result["human_axes_backed"] is True

        store2 = Store(db)
        n_after = store2.human_axis_readiness()["n_human_axis_backed"]
        assert n_after == n_before + 1, (
            f"Human backing (confirming machine proposals) must create human-axis gold: "
            f"{n_before} → {n_after}"
        )

    def test_machine_proposals_preserved_through_review_grade(self, tmp_path):
        """axis_proposals are preserved on the row after review-grade (informational only)."""
        db = str(tmp_path / "r.db")
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)

        # Grade the row
        _grade(db, row_id, "pass", correctness_disposition="backed-pass")

        row = _get_row(db, row_id)
        # axis_proposals must still be present on the graded row
        ap = row.get("axis_proposals")
        assert ap is not None, "axis_proposals must be preserved through review-grade"
        assert ap["relevance"]["verdict"] == "pass"

    def test_correctness_gold_rule_unchanged(self, tmp_path):
        """LOAD-BEARING: correctness gold rule unchanged (G2) — backed-pass only.

        axis_proposals do not change correctness gold eligibility in any way.
        """
        db = str(tmp_path / "r.db")

        n_before_out = _run_json(["finetune-readiness", "--db", db])
        n_before = n_before_out["n"]

        # Capture with axis_verdicts (machine proposals)
        axis_verdicts = {
            "relevance": {"verdict": "pass", "confidence": 0.9},
            "correctness": {"verdict": "pass", "confidence": 0.9},
        }
        row_id = _capture(db, axis_verdicts=axis_verdicts)

        # Grade with backed-pass → correctness gold (unchanged from today)
        _grade(db, row_id, "pass", correctness_disposition="backed-pass")

        n_after_out = _run_json(["finetune-readiness", "--db", db])
        n_after = n_after_out["n"]
        assert n_after == n_before + 1, (
            f"backed-pass must still create correctness gold (n: {n_before} → {n_after})"
        )

        # Now capture with axis_verdicts and grade with machine-verified → NOT gold
        row_id2 = _capture(db, axis_verdicts=axis_verdicts)
        _grade(db, row_id2, "pass", correctness_disposition="machine-verified",
               axis_grades={"relevance": {"verdict": "pass", "backed": True}})

        n_final_out = _run_json(["finetune-readiness", "--db", db])
        n_final = n_final_out["n"]
        assert n_final == n_after, (
            f"machine-verified + axis_proposals must NOT create correctness gold: "
            f"{n_after} → {n_final}"
        )


# ---------------------------------------------------------------------------
# cub-reviewer.md schema: axis_verdicts documented, composite verdict present
# ---------------------------------------------------------------------------

class TestReviewerMdAxisVerdictsSchema:
    def _reviewer_body(self):
        return pathlib.Path("cub/agents/cub-reviewer.md").read_text()

    def test_reviewer_md_documents_axis_verdicts(self):
        """cub-reviewer.md must document the axis_verdicts field."""
        body = self._reviewer_body()
        assert "axis_verdicts" in body, \
            "cub-reviewer.md must document the axis_verdicts field"

    def test_reviewer_md_axis_verdicts_additive_optional(self):
        """cub-reviewer.md must say axis_verdicts is ADDITIVE/optional."""
        body = self._reviewer_body()
        assert (
            "additive" in body.lower() or
            "optional" in body.lower() or
            "OPTIONAL" in body or
            "ADDITIVE" in body
        ), "cub-reviewer.md must document axis_verdicts as additive/optional"

    def test_reviewer_md_composite_verdict_still_required(self):
        """cub-reviewer.md must state composite verdict/state/confidence are always present."""
        body = self._reviewer_body()
        # The example JSON must still have the composite fields
        assert '"verdict"' in body
        assert '"state"' in body
        assert '"confidence"' in body

    def test_reviewer_md_axis_verdicts_never_gold(self):
        """cub-reviewer.md must state axis_proposals are NEVER auto-gold."""
        body = self._reviewer_body()
        assert (
            "NEVER gold" in body or
            "never gold" in body.lower() or
            "never auto-gold" in body.lower() or
            "are NEVER gold" in body or
            "NEVER become gold" in body.lower()
        ), "cub-reviewer.md must state that axis_proposals are NEVER gold"

    def test_reviewer_md_human_axes_listed(self):
        """cub-reviewer.md must list the human-judgeable axes."""
        body = self._reviewer_body()
        for ax in ("relevance", "addressed_ask", "style", "completeness"):
            assert ax in body, f"cub-reviewer.md must list axis: {ax}"

    def test_reviewer_md_orchestrator_parse_backward_compat(self):
        """cub-reviewer.md must state orchestrator parsing is backward-compat.

        The orchestrator parses only the composite fields; axis_verdicts absence
        must not break orchestrator parsing.
        """
        body = self._reviewer_body()
        assert (
            "backward-compat" in body.lower() or
            "backward compat" in body.lower() or
            "backward_compat" in body.lower() or
            "orchestrator" in body.lower()
        ), "cub-reviewer.md must reference orchestrator backward-compat"


# ---------------------------------------------------------------------------
# SKILL.md: per-axis pre-fill + one-key confirm + override path + coherence guard
# ---------------------------------------------------------------------------

class TestSkillMdAxisProposals:
    def _skill_body(self):
        return pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    def test_skill_references_axis_proposals_prefill(self):
        """SKILL.md must reference axis_proposals pre-fill for /cub-review."""
        body = self._skill_body()
        assert (
            "axis_proposals" in body or
            "pre-fill" in body.lower() or
            "pre-filled" in body.lower() or
            "prefill" in body.lower()
        ), "SKILL.md must reference axis_proposals pre-fill"

    def test_skill_references_one_key_confirm(self):
        """SKILL.md must reference confirm-all-axes or one-key confirm path."""
        body = self._skill_body()
        assert (
            "confirm-all-axes" in body or
            "confirm all" in body.lower() or
            "one-key" in body.lower() or
            "one key" in body.lower()
        ), "SKILL.md must reference the one-key confirm path for axis proposals"

    def test_skill_references_override_path(self):
        """SKILL.md must reference the override path for individual axes."""
        body = self._skill_body()
        assert "override" in body.lower(), \
            "SKILL.md must reference the override path for per-axis confirmation"

    def test_skill_axis_proposals_never_gold_stated(self):
        """SKILL.md must state axis_proposals (machine) alone are NEVER gold."""
        body = self._skill_body()
        assert (
            "NEVER gold" in body or
            "never gold" in body.lower() or
            "machine proposals alone" in body.lower() or
            "zero gold value" in body.lower() or
            "are NEVER gold" in body
        ), "SKILL.md must state machine proposals alone are NEVER gold"

    def test_skill_confirming_is_genuine_human_judgment(self):
        """SKILL.md must state that user CONFIRMING machine proposals is genuine human judgment."""
        body = self._skill_body()
        assert (
            "genuine human judgment" in body.lower() or
            "user chose to" in body.lower() or
            "human judgment" in body.lower()
        ), "SKILL.md must state that confirming machine proposals is genuine human judgment"

    def test_skill_references_review_grade_axis_grades(self):
        """SKILL.md must reference review-grade --axis-grades as the gold path."""
        body = self._skill_body()
        assert "--axis-grades" in body, \
            "SKILL.md must reference review-grade --axis-grades"

    def test_skill_coherence_guard_green(self):
        """Full coherence guard: no phantom flags in the updated SKILL.md."""
        import re
        body = self._skill_body()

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
