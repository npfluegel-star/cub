# tests/test_cli_review_card_enrich.py
"""
Tests for the enriched review-next card (confirm-not-derive mode).

SAFETY INVARIANTS (same as other review tests):
- All tests use $CUB_REVIEW_DB -> tmp path; NEVER real ~/.cub/review.db.
- Calibrated confidence is display-only; no auto-grade from 'verified'.
- Only review-grade (explicit human verdict) creates gold — unchanged.
"""

import json
import os
import pathlib
import subprocess
import sys

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, extra_env=None):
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


def _capture(db, task_context, artifact, reviewer_state, reviewer_confidence,
             est_marginal_gain=None, extra_env=None):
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


# ---------------------------------------------------------------------------
# Test: raw + calibrated_confidence (identity when unfitted, differs when fitted)
# ---------------------------------------------------------------------------

class TestCalibratedConfidence:
    def test_both_raw_and_calibrated_present(self, tmp_path):
        """Each card must expose raw_confidence AND calibrated_confidence."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-calib", "art-calib", "done", 0.75)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        assert "raw_confidence" in card, "card must have raw_confidence"
        assert "calibrated_confidence" in card, "card must have calibrated_confidence"

    def test_identity_when_calibrator_unfitted(self, tmp_path):
        """When no calibrator is fitted, calibrated_confidence == raw_confidence (identity)."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-identity", "art-identity", "done", 0.72)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        assert card["raw_confidence"] == pytest.approx(0.72, abs=1e-6)
        assert card["calibrated_confidence"] == pytest.approx(0.72, abs=1e-6), \
            "identity calibrator: calibrated_confidence must equal raw_confidence"

    def test_calibrated_differs_when_calibrator_fitted(self, tmp_path):
        """When a Platt calibrator is seeded, calibrated_confidence differs from raw."""
        from overseer.store import Store

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-platt", "art-platt", "done", 0.75)

        # Seed a Platt calibrator with a != 1 so calibrated != raw
        store = Store(db)
        # platt: sigmoid(a*x + b); with a=2, b=-0.5 at x=0.75:
        # sigmoid(2*0.75 - 0.5) = sigmoid(1.0) ≈ 0.731, different from 0.75
        import json as _json
        store.set_confidence_calibration(
            method="platt",
            params=_json.dumps({"a": 2.0, "b": -0.5}),
            ece_before=0.1,
            ece_after=0.05,
            n=20,
        )

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        assert card["raw_confidence"] == pytest.approx(0.75, abs=1e-6)
        # calibrated must differ from raw when calibrator is active
        assert abs(card["calibrated_confidence"] - card["raw_confidence"]) > 1e-3, \
            "Fitted Platt calibrator must produce calibrated_confidence != raw_confidence"
        # calibrated must be in [0, 1]
        assert 0.0 <= card["calibrated_confidence"] <= 1.0


# ---------------------------------------------------------------------------
# Test: verification fields
# ---------------------------------------------------------------------------

class TestVerificationFields:
    def test_verification_block_always_present(self, tmp_path):
        """Every card has a verification block (even without crosscheck_round data)."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-vf", "art-vf", "done", 0.8)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        assert "verification" in card, "card must have verification block"
        v = card["verification"]
        assert "independent_n" in v
        assert "machine_anchored_n" in v
        assert "correctness_machine_verified" in v

    def test_no_crosscheck_graceful(self, tmp_path):
        """Item with no crosscheck_round data: correctness_machine_verified=False, no crash."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-nocross", "art-nocross", "done", 0.8)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]
        v = card["verification"]

        assert v["correctness_machine_verified"] is False
        assert v["independent_n"] is None
        assert v["machine_anchored_n"] is None

    def test_with_machine_anchored_crosscheck(self, tmp_path):
        """Item with canonical machine-anchored methods: independent_n, machine_anchored_n, verified=True.

        Uses the canonical allowlist methods (independent-rederivation, sensitivity-sweep)
        which independence_stats() counts as machine-anchored. Non-canonical methods like
        'rerun' or 'selfplay' do NOT count even if the column flag is set.
        """
        from overseer.store import Store
        import uuid

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        store = Store(db)

        # Capture a review item
        cap = _capture(db, "ctx-cross", "art-cross", "done", 0.8, extra_env=env)
        item_id = cap["id"]

        # Manually set crosscheck_item on the dataset_examples row
        # We do this by re-writing the row with crosscheck_item set
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows if r["id"] == item_id)

        crosscheck_id = f"cc-{uuid.uuid4().hex[:8]}"
        store.add_dataset_example(
            id=item_id,
            task_context=row["task_context"],
            artifact=row["artifact"],
            reviewer_state=row["reviewer_state"],
            reviewer_confidence=float(row["reviewer_confidence"]),
            human_label=row.get("human_label") or "",
            quality=row.get("quality"),
            source=row.get("source") or "real_run",
            held_out=int(row.get("held_out") or 0),
            est_marginal_gain=row.get("est_marginal_gain"),
            graded_by=row.get("graded_by") or "reviewer",
            audit_status=row.get("audit_status") or "pending_audit",
            human_competence=row.get("human_competence") or "backed",
            crosscheck_item=crosscheck_id,
        )

        # Seed 2 crosscheck rounds using CANONICAL machine-anchored methods
        store.add_crosscheck_round(
            id=f"round-{uuid.uuid4().hex[:8]}",
            item_id=crosscheck_id,
            round_n=1,
            method="independent-rederivation",
            verdict="pass",
            confidence=0.9,
            machine_anchored=True,
        )
        store.add_crosscheck_round(
            id=f"round-{uuid.uuid4().hex[:8]}",
            item_id=crosscheck_id,
            round_n=2,
            method="sensitivity-sweep",
            verdict="pass",
            confidence=0.85,
            machine_anchored=True,
        )

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        assert len(result["cards"]) == 1
        card = result["cards"][0]
        v = card["verification"]

        assert v["independent_n"] == 2, "2 distinct methods → independent_n=2"
        assert v["machine_anchored_n"] == 2, \
            "2 canonical machine-anchored methods → machine_anchored_n=2"
        assert v["correctness_machine_verified"] is True, \
            "canonical machine_anchored_n >= 1 → correctness_machine_verified=True"

    def test_non_canonical_method_not_machine_anchored(self, tmp_path):
        """Non-canonical methods (rerun, selfplay) with column flag set do NOT count as
        machine-anchored — correctness_machine_verified must be False.

        This asserts consistency: 'machine-verified' means the same thing in the card
        as in the trust/weight/convergence system (independence_stats canonical allowlist).
        """
        from overseer.store import Store
        import uuid

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        store = Store(db)

        cap = _capture(db, "ctx-noncanon", "art-noncanon", "done", 0.8, extra_env=env)
        item_id = cap["id"]
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows if r["id"] == item_id)

        crosscheck_id = f"cc-{uuid.uuid4().hex[:8]}"
        store.add_dataset_example(
            id=item_id,
            task_context=row["task_context"],
            artifact=row["artifact"],
            reviewer_state=row["reviewer_state"],
            reviewer_confidence=float(row["reviewer_confidence"]),
            human_label=row.get("human_label") or "",
            quality=row.get("quality"),
            source=row.get("source") or "real_run",
            held_out=int(row.get("held_out") or 0),
            est_marginal_gain=row.get("est_marginal_gain"),
            graded_by=row.get("graded_by") or "reviewer",
            audit_status=row.get("audit_status") or "pending_audit",
            human_competence=row.get("human_competence") or "backed",
            crosscheck_item=crosscheck_id,
        )

        # Non-canonical methods: column flag is True, but method not in allowlist
        store.add_crosscheck_round(
            id=f"round-{uuid.uuid4().hex[:8]}",
            item_id=crosscheck_id,
            round_n=1,
            method="rerun",
            verdict="pass",
            confidence=0.9,
            machine_anchored=True,
        )

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]
        v = card["verification"]

        # independent_n counts distinct methods regardless of allowlist
        assert v["independent_n"] == 1, "1 distinct method → independent_n=1"
        # machine_anchored_n uses canonical allowlist — 'rerun' is NOT canonical
        assert v["machine_anchored_n"] == 0, \
            "non-canonical method 'rerun' → machine_anchored_n=0 even if column flag=True"
        assert v["correctness_machine_verified"] is False, \
            "non-canonical method → correctness_machine_verified=False"

    def test_non_machine_anchored_crosscheck(self, tmp_path):
        """Item with non-machine-anchored rounds: independent_n present but verified=False."""
        from overseer.store import Store
        import uuid

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        store = Store(db)

        cap = _capture(db, "ctx-notmachine", "art-notmachine", "done", 0.8, extra_env=env)
        item_id = cap["id"]
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows if r["id"] == item_id)

        crosscheck_id = f"cc-{uuid.uuid4().hex[:8]}"
        store.add_dataset_example(
            id=item_id,
            task_context=row["task_context"],
            artifact=row["artifact"],
            reviewer_state=row["reviewer_state"],
            reviewer_confidence=float(row["reviewer_confidence"]),
            human_label=row.get("human_label") or "",
            quality=row.get("quality"),
            source=row.get("source") or "real_run",
            held_out=int(row.get("held_out") or 0),
            graded_by=row.get("graded_by") or "reviewer",
            audit_status=row.get("audit_status") or "pending_audit",
            human_competence=row.get("human_competence") or "backed",
            crosscheck_item=crosscheck_id,
        )

        # One round, NOT machine_anchored
        store.add_crosscheck_round(
            id=f"round-{uuid.uuid4().hex[:8]}",
            item_id=crosscheck_id,
            round_n=1,
            method="human_spot_check",
            verdict="pass",
            confidence=0.9,
            machine_anchored=False,
        )

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]
        v = card["verification"]

        # independent_n should be 1 (1 distinct method)
        assert v["independent_n"] == 1
        # machine_anchored_n should be 0
        assert v["machine_anchored_n"] == 0
        # correctness_machine_verified should be False
        assert v["correctness_machine_verified"] is False


# ---------------------------------------------------------------------------
# Test: reasoning field
# ---------------------------------------------------------------------------

class TestReasoningField:
    def test_reasoning_present_with_available_signals(self, tmp_path):
        """reasoning block is present when reviewer_state/confidence/est_marginal_gain are on the row."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-reason", "art-reason", "done", 0.8, est_marginal_gain=0.3)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        assert "reasoning" in card
        r = card["reasoning"]
        assert r is not None
        assert r["reviewer_state"] == "done"
        assert r["reviewer_confidence"] == pytest.approx(0.8, abs=1e-6)
        assert r["est_marginal_gain"] == pytest.approx(0.3, abs=1e-6)

    def test_reasoning_notes_gap_for_applied_principles(self, tmp_path):
        """reasoning block must note that applied_principles is not available on dataset_examples."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-gap", "art-gap", "done", 0.7)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        r = card["reasoning"]
        assert r is not None
        # applied_principles should be null (not fabricated)
        assert r["applied_principles"] is None, \
            "applied_principles must be null (not on dataset_examples row) — do not fabricate"
        # revision_instructions should be null (not fabricated)
        assert r["revision_instructions"] is None, \
            "revision_instructions must be null (not on dataset_examples row) — do not fabricate"
        # _gap must be noted
        assert "_gap" in r, "reasoning must include a _gap note explaining missing fields"
        assert "applied_principles" in r["_gap"], "_gap must mention applied_principles"

    def test_reasoning_graceful_when_all_optional_signals_absent(self, tmp_path):
        """reasoning does not crash even when est_marginal_gain is absent."""
        from overseer.store import Store
        import uuid

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        store = Store(db)

        item_id = f"bare-{uuid.uuid4().hex[:8]}"
        store.add_dataset_example(
            id=item_id,
            task_context="bare-ctx",
            artifact="bare-art",
            reviewer_state="improving",
            reviewer_confidence=0.6,
            human_label="",
            quality=None,
            source="real_run",
            held_out=0,
            est_marginal_gain=None,
            graded_by="reviewer",
            audit_status="pending_audit",
            human_competence="backed",
        )

        result = _run_json(["review-next", "--limit", "5"], extra_env=env)
        matching = [c for c in result["cards"] if c["id"] == item_id]
        assert len(matching) == 1
        card = matching[0]
        # Must not crash; reasoning is present
        assert "reasoning" in card
        r = card["reasoning"]
        assert r is not None
        assert r["est_marginal_gain"] is None


# ---------------------------------------------------------------------------
# Test: backward-compat — existing keys still present
# ---------------------------------------------------------------------------

class TestBackwardCompat:
    def test_existing_keys_preserved(self, tmp_path):
        """All pre-existing card keys must still be present (backward-compat)."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-compat", "art-compat", "done", 0.8, est_marginal_gain=0.5)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        legacy_keys = [
            "id",
            "task_context",
            "artifact",
            "reviewer_state",
            "reviewer_confidence",
            "est_marginal_gain",
            "suggested_verdict",
        ]
        for key in legacy_keys:
            assert key in card, f"Backward-compat: card must still have key '{key}'"

    def test_suggested_verdict_still_equals_reviewer_state(self, tmp_path):
        """suggested_verdict must still equal reviewer_state (backward-compat)."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-sv", "art-sv", "improving", 0.65)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        assert card["suggested_verdict"] == card["reviewer_state"]

    def test_proposed_verdict_present(self, tmp_path):
        """proposed_verdict (new field) is present and equals reviewer_state."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-pv", "art-pv", "done", 0.9)

        result = _run_json(["review-next", "--limit", "1"], extra_env=env)
        card = result["cards"][0]

        assert "proposed_verdict" in card
        assert card["proposed_verdict"] == card["reviewer_state"]

    def test_review_grade_still_creates_gold(self, tmp_path):
        """INTEGRITY: review-grade pass still creates gold — no change to write path."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        _capture(db, "ctx-gold", "art-gold", "done", 0.8)

        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row_id = rows[0]["id"]
        result = _run_json(["review-grade", "--id", row_id, "--verdict", "pass"],
                           extra_env=env)
        assert result["is_gold"] is True
        assert result["verdict"] == "pass"

    def test_correctness_machine_verified_does_not_auto_grade(self, tmp_path):
        """INTEGRITY: Even a verified card (correctness_machine_verified=True) is NOT auto-graded."""
        from overseer.store import Store
        import uuid

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        store = Store(db)

        cap = _capture(db, "ctx-nonauto", "art-nonauto", "done", 0.9, extra_env=env)
        item_id = cap["id"]
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows if r["id"] == item_id)

        crosscheck_id = f"cc-{uuid.uuid4().hex[:8]}"
        store.add_dataset_example(
            id=item_id,
            task_context=row["task_context"],
            artifact=row["artifact"],
            reviewer_state=row["reviewer_state"],
            reviewer_confidence=float(row["reviewer_confidence"]),
            human_label=row.get("human_label") or "",
            quality=row.get("quality"),
            source=row.get("source") or "real_run",
            held_out=0,
            graded_by="reviewer",
            audit_status="pending_audit",
            human_competence="backed",
            crosscheck_item=crosscheck_id,
        )
        store.add_crosscheck_round(
            id=f"round-{uuid.uuid4().hex[:8]}",
            item_id=crosscheck_id,
            round_n=1,
            method="independent-rederivation",
            verdict="pass",
            confidence=0.9,
            machine_anchored=True,
        )

        # Pull the card — it should show correctness_machine_verified=True
        # (canonical method 'independent-rederivation' is in the allowlist)
        result = _run_json(["review-next", "--limit", "10"], extra_env=env)
        cards = [c for c in result["cards"] if c["id"] == item_id]
        assert len(cards) == 1
        assert cards[0]["verification"]["correctness_machine_verified"] is True

        # But the item must still be pending_audit (NOT auto-graded)
        rows_after = json.loads(_run(["dataset-list", "--db", db])[0])
        row_after = next(r for r in rows_after if r["id"] == item_id)
        assert row_after["audit_status"] == "pending_audit", \
            "INTEGRITY: verified card must still be pending_audit — no auto-grade"
        assert row_after["held_out"] == 0, \
            "INTEGRITY: verified card must still have held_out=0 — no auto-gold"
        assert row_after["graded_by"] == "reviewer", \
            "INTEGRITY: graded_by must still be 'reviewer' — only review-grade changes this"


# ---------------------------------------------------------------------------
# Test: /cub-review SKILL.md confirm-style presentation (structural)
# ---------------------------------------------------------------------------

class TestSkillConfirmPresentation:
    def _skill_body(self):
        return pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()

    def test_skill_r4b_references_confirm_framing(self):
        """SKILL.md R4b must frame the interaction as CONFIRM/OVERRIDE, not derive."""
        body = self._skill_body()
        assert "confirm" in body.lower() or "override" in body.lower(), \
            "SKILL.md R4b must use 'confirm' or 'override' framing"

    def test_skill_r4b_references_calibrated_confidence(self):
        """SKILL.md R4b must reference calibrated_confidence in the card format."""
        body = self._skill_body()
        assert "calibrated" in body, \
            "SKILL.md R4b must reference calibrated confidence in the confirm line"

    def test_skill_r4b_references_verification_status(self):
        """SKILL.md R4b must reference verification/verified in the confirm line."""
        body = self._skill_body()
        assert "verif" in body.lower(), \
            "SKILL.md R4b must reference verification status in the confirm line"

    def test_skill_r4b_states_no_auto_grade_from_verified(self):
        """SKILL.md must state that correctness_machine_verified does NOT cause auto-grade."""
        body = self._skill_body()
        # Must state the integrity invariant — human presses the key
        assert "review-grade" in body and "only" in body.lower(), \
            "SKILL.md must state only review-grade creates gold (no auto-grade from verified)"

    def test_skill_r4b_one_key_prompt_present(self):
        """SKILL.md R4b must describe a one-key prompt (p/f/a/s)."""
        body = self._skill_body()
        # p=confirm-pass or p=pass, f=fail, a=abstain, s=skip
        assert "p=" in body and "f=" in body and "a=" in body and "s=" in body, \
            "SKILL.md R4b must describe the one-key prompt (p/f/a/s)"

    def test_skill_r4b_enriched_fields_mentioned(self):
        """SKILL.md must mention the enriched card fields (proposed_verdict, calibrated_confidence)."""
        body = self._skill_body()
        assert "proposed_verdict" in body, \
            "SKILL.md must mention proposed_verdict in enriched card description"
        assert "calibrated_confidence" in body, \
            "SKILL.md must mention calibrated_confidence in enriched card description"

    def test_coherence_no_phantom_flags(self):
        """SKILL.md must not introduce phantom flags (coherence guard).

        NOTE: '--correct' is checked as a word-boundary pattern to avoid false
        positives on '--correctness-disposition' (a real flag added in G2).
        """
        import re
        body = self._skill_body()
        PHANTOM_FLAGS = [
            "--polarity", "--expected-verdict", "--autograded-verdict",
            "--autograded-confidence", "--needs-review",
        ]
        for flag in PHANTOM_FLAGS:
            assert flag not in body, f"Phantom flag '{flag}' must not appear in SKILL.md"
        # Word-boundary check: --correct is phantom but --correctness-disposition is real (G2)
        phantom_correct = re.compile(r"--correct(?!ness-)")
        lines = body.splitlines()
        violations = [
            f"  line {i+1}: {line.strip()}"
            for i, line in enumerate(lines) if phantom_correct.search(line)
        ]
        assert not violations, (
            "Phantom flag '--correct' (not '--correctness-disposition') in SKILL.md:\n"
            + "\n".join(violations)
        )

    def test_skill_no_rubber_stamp_permission_slip(self):
        """SKILL.md must NOT contain the bare 'confirm without certifying' rubber-stamp text.

        The old text 'you can confirm without independently certifying the work' gave users
        permission to blindly approve machine-verified items with no judgment. This is removed.
        """
        body = self._skill_body()
        assert "confirm without independently certifying" not in body, \
            "SKILL.md must not contain rubber-stamp 'confirm without independently certifying'"
        assert "confirm without certifying" not in body, \
            "SKILL.md must not contain rubber-stamp 'confirm without certifying'"

    def test_skill_human_judgeable_axes_always_required(self):
        """SKILL.md must prompt human-judgeable axes even on machine-verified items.

        Machine verification only relieves the correctness axis — never judgment entirely.
        The card must always prompt: relevance, addressed-the-ask, obvious-errors, style/voice.
        """
        body = self._skill_body()
        # The reframed text must mention the human-judgeable axes
        assert "address" in body.lower() or "addressed" in body.lower(), \
            "SKILL.md must prompt 'did it address the ask' judgment axis"
        assert "relevant" in body.lower() or "relevance" in body.lower(), \
            "SKILL.md must prompt relevance judgment axis"
        assert "obvious error" in body.lower() or "obvious errors" in body.lower(), \
            "SKILL.md must prompt 'obvious errors' judgment axis"
        assert "style" in body.lower() or "voice" in body.lower(), \
            "SKILL.md must prompt style/voice judgment axis"

    def test_skill_machine_verified_still_requires_human_judgment(self):
        """SKILL.md must explicitly state human judgment is STILL REQUIRED even when verified.

        'DO still judge' or equivalent must appear so users know correctness verification
        only relieves the math axis — not judgment entirely.
        """
        body = self._skill_body()
        # Must use "still judge" or "DO still judge" framing
        assert "still judge" in body.lower(), \
            "SKILL.md must say human must STILL JUDGE even when correctness is machine-verified"
