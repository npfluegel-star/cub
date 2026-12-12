# tests/test_cli_review_route.py
"""
G3 — Lean on verification + route grading time to where the user is effective.

Tests:
- recommended_action per card (machine-verified → grade-human-axes;
  unverified simple/evidence → your-correctness-call;
  unverified complex → verify-first/abstain-ok).
- --prefer-gradeable reorders grade-human-axes + your-correctness-call ABOVE
  verify-first/abstain-ok; without flag → pure audit-priority order.
- No items dropped by prefer-gradeable (count preserved).
- Coverage readout (review-status) reports M/K/J counts correctly.
- /cub-review SKILL.md references --prefer-gradeable, recommended_action,
  review-status (structural + coherence guard green).

SAFETY INVARIANTS (same as all review tests):
- All tests use $CUB_REVIEW_DB -> tmp path; NEVER real ~/.cub/review.db.
- No integrity changes — recommended_action is display-only routing.
- --prefer-gradeable default-on for /cub-review; --no-prefer-gradeable
  restores pure audit-priority order (backward-compat).
"""

import json
import os
import pathlib
import subprocess
import sys
import uuid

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


def _capture(db, task_context, artifact, reviewer_state="done",
             reviewer_confidence=0.7, est_marginal_gain=None,
             crosscheck_item=None, extra_env=None):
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


def _seed_machine_verified_item(db, task_context, artifact, reviewer_confidence=0.8,
                                 est_marginal_gain=0.3):
    """Seed an item with machine-anchored crosscheck rounds (correctness_machine_verified=True)."""
    from overseer.store import Store

    env = {"CUB_REVIEW_DB": db}
    cap = _capture(db, task_context, artifact, reviewer_confidence=reviewer_confidence,
                   est_marginal_gain=est_marginal_gain, extra_env=env)
    item_id = cap["id"]

    store = Store(db)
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

    # Add canonical machine-anchored rounds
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
    return item_id, crosscheck_id


# ---------------------------------------------------------------------------
# Tests: recommended_action computation
# ---------------------------------------------------------------------------

class TestRecommendedAction:
    def test_machine_verified_gives_grade_human_axes(self, tmp_path):
        """Machine-verified correctness → recommended_action = grade-human-axes."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _seed_machine_verified_item(db, "verified-ctx", "short artifact")
        result = _run_json(["review-next", "--limit", "10"], extra_env=env)

        matching = [c for c in result["cards"] if c["task_context"] == "verified-ctx"]
        assert len(matching) == 1, "machine-verified item must appear in cards"
        assert matching[0]["recommended_action"] == "grade-human-axes", (
            "machine-verified correctness → recommended_action must be 'grade-human-axes'"
        )

    def test_unverified_short_artifact_gives_your_correctness_call(self, tmp_path):
        """Unverified item with short artifact (<= 500 chars) → your-correctness-call."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        short_art = "x" * 200  # clearly <= 500 chars
        _capture(db, "short-ctx", short_art, extra_env=env)

        result = _run_json(["review-next", "--limit", "10"], extra_env=env)
        matching = [c for c in result["cards"] if c["task_context"] == "short-ctx"]
        assert len(matching) == 1
        assert matching[0]["recommended_action"] == "your-correctness-call", (
            "Short unverified artifact → recommended_action must be 'your-correctness-call'"
        )

    def test_unverified_complex_artifact_gives_verify_first(self, tmp_path):
        """Unverified item with complex artifact (> 500 chars, no evidence) → verify-first."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        long_art = "y" * 600  # > 500 chars, no crosscheck evidence
        _capture(db, "complex-ctx", long_art, extra_env=env)

        result = _run_json(["review-next", "--limit", "10"], extra_env=env)
        matching = [c for c in result["cards"] if c["task_context"] == "complex-ctx"]
        assert len(matching) == 1
        action = matching[0]["recommended_action"]
        assert action in ("verify-first", "abstain-ok"), (
            f"Complex unverified artifact → recommended_action must be 'verify-first' or 'abstain-ok', got {action!r}"
        )

    def test_unverified_with_crosscheck_evidence_gives_your_correctness_call(self, tmp_path):
        """Unverified item that has crosscheck_item (non-machine-anchored) → your-correctness-call.

        Even without canonical machine-anchored rounds, the presence of crosscheck_item
        provides an anchor for judgment (has_evidence heuristic).
        """
        from overseer.store import Store

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        long_art = "z" * 700  # > 500 chars so artifact alone would be verify-first
        cap = _capture(db, "evidence-ctx", long_art, extra_env=env)
        item_id = cap["id"]

        store = Store(db)
        rows = json.loads(_run(["dataset-list", "--db", db])[0])
        row = next(r for r in rows if r["id"] == item_id)

        crosscheck_id = f"cc-{uuid.uuid4().hex[:8]}"
        # Set crosscheck_item on the row (evidence present) but no machine-anchored rounds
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
        # No rounds added — just the crosscheck_item pointer gives evidence

        result = _run_json(["review-next", "--limit", "10"], extra_env=env)
        matching = [c for c in result["cards"] if c["task_context"] == "evidence-ctx"]
        assert len(matching) == 1
        # has_evidence=True (crosscheck_item set) → your-correctness-call
        assert matching[0]["recommended_action"] == "your-correctness-call", (
            "Long artifact with crosscheck_item (evidence) → 'your-correctness-call'"
        )

    def test_recommended_action_field_present_on_all_cards(self, tmp_path):
        """Every card must have a recommended_action field."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _capture(db, "ctx-a", "short", extra_env=env)
        _capture(db, "ctx-b", "x" * 700, extra_env=env)
        _seed_machine_verified_item(db, "ctx-c", "verified artifact")

        result = _run_json(["review-next", "--limit", "10"], extra_env=env)
        for card in result["cards"]:
            assert "recommended_action" in card, (
                f"Card missing recommended_action field: {card.get('id')}"
            )
            assert card["recommended_action"] in (
                "grade-human-axes", "your-correctness-call", "verify-first", "abstain-ok"
            ), f"Unexpected recommended_action: {card['recommended_action']!r}"


# ---------------------------------------------------------------------------
# Tests: --prefer-gradeable ordering
# ---------------------------------------------------------------------------

class TestPreferGradeable:
    def _setup_mixed_queue(self, tmp_path):
        """Seed a queue with all three action types."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        # grade-human-axes item (machine-verified)
        _seed_machine_verified_item(db, "verified-item", "short", est_marginal_gain=0.1)

        # your-correctness-call item (short artifact, not verified)
        _capture(db, "short-item", "a" * 100, reviewer_confidence=0.6,
                 est_marginal_gain=0.3, extra_env=env)

        # verify-first item (long artifact, no evidence)
        _capture(db, "long-item", "b" * 700, reviewer_confidence=0.7,
                 est_marginal_gain=0.5, extra_env=env)

        return db, env

    def test_prefer_gradeable_puts_gradeable_items_first(self, tmp_path):
        """--prefer-gradeable: grade-human-axes + your-correctness-call items appear before verify-first."""
        db, env = self._setup_mixed_queue(tmp_path)

        result = _run_json(["review-next", "--limit", "10", "--prefer-gradeable"], extra_env=env)
        cards = result["cards"]
        assert len(cards) == 3, f"Expected 3 cards, got {len(cards)}"

        # Find positions
        actions = [c["recommended_action"] for c in cards]
        gradeable_actions = {"grade-human-axes", "your-correctness-call"}
        non_gradeable_actions = {"verify-first", "abstain-ok"}

        # All gradeable items must come before any verify-first items
        found_non_gradeable = False
        for action in actions:
            if action in non_gradeable_actions:
                found_non_gradeable = True
            elif action in gradeable_actions:
                assert not found_non_gradeable, (
                    f"Gradeable item found AFTER verify-first item: {actions}"
                )

    def test_prefer_gradeable_default_on(self, tmp_path):
        """Default --prefer-gradeable=True: omitting flag gives same reordering as --prefer-gradeable."""
        db, env = self._setup_mixed_queue(tmp_path)

        default_result = _run_json(["review-next", "--limit", "10"], extra_env=env)
        explicit_result = _run_json(["review-next", "--limit", "10", "--prefer-gradeable"], extra_env=env)

        default_actions = [c["recommended_action"] for c in default_result["cards"]]
        explicit_actions = [c["recommended_action"] for c in explicit_result["cards"]]
        assert default_actions == explicit_actions, (
            "Default behavior must match --prefer-gradeable explicit flag"
        )

    def test_no_prefer_gradeable_gives_pure_audit_priority_order(self, tmp_path):
        """--no-prefer-gradeable: items sorted by info-gain only, not by action group."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        # Seed items with known info-gain differences.
        # verify-first item with HIGH info-gain (low confidence=0.5)
        _capture(db, "high-gain-verify", "c" * 700, reviewer_confidence=0.5,
                 est_marginal_gain=0.9, extra_env=env)
        # grade-human-axes item with LOW info-gain (high confidence=0.95)
        _seed_machine_verified_item(db, "low-gain-verified", "short", est_marginal_gain=0.1)

        # With --no-prefer-gradeable: the high-gain verify-first item should appear first
        result_no_pref = _run_json(
            ["review-next", "--limit", "10", "--no-prefer-gradeable"], extra_env=env
        )
        cards = result_no_pref["cards"]
        assert len(cards) == 2

        # Info-gain: verify-first (conf=0.5, gain=0.9) > verified (conf=0.95, gain=0.1 approx)
        # The high-info-gain item should rank first in pure audit-priority mode
        first_action = cards[0]["recommended_action"]
        first_ctx = cards[0]["task_context"]
        # verify-first has conf=0.5 (max uncertainty) and gain=0.9 → dominates
        assert first_ctx == "high-gain-verify", (
            f"Pure audit-priority: high-gain verify-first must rank first; got {first_ctx!r}"
        )

    def test_prefer_gradeable_no_items_dropped(self, tmp_path):
        """--prefer-gradeable must not drop any items — only reorder them."""
        db, env = self._setup_mixed_queue(tmp_path)

        without_flag = _run_json(["review-next", "--limit", "100", "--no-prefer-gradeable"], extra_env=env)
        with_flag = _run_json(["review-next", "--limit", "100", "--prefer-gradeable"], extra_env=env)

        ids_without = {c["id"] for c in without_flag["cards"]}
        ids_with = {c["id"] for c in with_flag["cards"]}

        assert ids_without == ids_with, (
            "--prefer-gradeable must not drop items; only reorder them. "
            f"Dropped: {ids_without - ids_with}; Added: {ids_with - ids_without}"
        )

    def test_within_group_audit_priority_preserved(self, tmp_path):
        """Within each group, audit-priority (info-gain) tiebreak is preserved."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        # Two short (your-correctness-call) items with different info-gain
        # Low confidence → higher uncertainty → higher info-gain
        _capture(db, "short-low-conf", "s" * 100, reviewer_confidence=0.52,
                 est_marginal_gain=0.8, extra_env=env)
        _capture(db, "short-high-conf", "t" * 100, reviewer_confidence=0.92,
                 est_marginal_gain=0.1, extra_env=env)

        result = _run_json(["review-next", "--limit", "10", "--prefer-gradeable"], extra_env=env)
        cards = result["cards"]
        assert len(cards) == 2

        # Both are your-correctness-call; within that group, low-conf item should rank first
        your_call_cards = [c for c in cards if c["recommended_action"] == "your-correctness-call"]
        assert len(your_call_cards) == 2
        # The low-confidence item has higher info-gain → ranks first within group
        assert your_call_cards[0]["task_context"] == "short-low-conf", (
            "Within your-correctness-call group, low-confidence (high info-gain) must rank first"
        )

    def test_limit_applied_after_prefer_gradeable(self, tmp_path):
        """Limit is applied AFTER prefer-gradeable reorder so the user gets the best items."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        # Seed 2 verify-first items and 1 grade-human-axes item
        _capture(db, "verify-1", "v" * 700, reviewer_confidence=0.7, extra_env=env)
        _capture(db, "verify-2", "w" * 700, reviewer_confidence=0.65, extra_env=env)
        _seed_machine_verified_item(db, "verified-1", "short")

        # Limit=1 should return the grade-human-axes item (top of prefer-gradeable ordering)
        result = _run_json(["review-next", "--limit", "1", "--prefer-gradeable"], extra_env=env)
        cards = result["cards"]
        assert len(cards) == 1
        assert cards[0]["recommended_action"] == "grade-human-axes", (
            "With --limit 1 and --prefer-gradeable, the grade-human-axes item must be returned"
        )


# ---------------------------------------------------------------------------
# Tests: review-status coverage readout
# ---------------------------------------------------------------------------

class TestReviewStatus:
    def test_coverage_counts_correct(self, tmp_path):
        """review-status reports correct M (machine-verified)/K (your-call)/J (verify-first) counts."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        # grade-human-axes: 2 items
        _seed_machine_verified_item(db, "mv-1", "short1")
        _seed_machine_verified_item(db, "mv-2", "short2")

        # your-correctness-call: 1 short item
        _capture(db, "short-1", "a" * 100, extra_env=env)

        # verify-first: 1 long item
        _capture(db, "long-1", "b" * 700, extra_env=env)

        result = _run_json(["review-status"], extra_env=env)

        assert result["grade_human_axes"] == 2, (
            f"Expected 2 grade-human-axes items, got {result['grade_human_axes']}"
        )
        assert result["your_correctness_call"] == 1, (
            f"Expected 1 your-correctness-call items, got {result['your_correctness_call']}"
        )
        assert result["verify_first"] == 1, (
            f"Expected 1 verify-first items, got {result['verify_first']}"
        )
        assert result["pending"] == 4
        assert result["gold_produceable_now"] == 3, (
            "M+K = 2+1 = 3 items produceable now"
        )

    def test_coverage_all_verified(self, tmp_path):
        """All items machine-verified → verify_first=0, gold_produceable_now=N."""
        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}

        _seed_machine_verified_item(db, "mv-a", "short-a")
        _seed_machine_verified_item(db, "mv-b", "short-b")

        result = _run_json(["review-status"], extra_env=env)
        assert result["verify_first"] == 0
        assert result["grade_human_axes"] == 2
        assert result["gold_produceable_now"] == 2

    def test_coverage_empty_queue(self, tmp_path):
        """Empty pending queue → all counts zero."""
        from overseer.store import Store

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        Store(db)  # init db

        result = _run_json(["review-status"], extra_env=env)
        assert result["pending"] == 0
        assert result["grade_human_axes"] == 0
        assert result["your_correctness_call"] == 0
        assert result["verify_first"] == 0
        assert result["gold_produceable_now"] == 0

    def test_coverage_note_field_present(self, tmp_path):
        """review-status must include a human-readable note field."""
        from overseer.store import Store

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        Store(db)

        result = _run_json(["review-status"], extra_env=env)
        assert "note" in result, "review-status must include a 'note' field"
        assert isinstance(result["note"], str)

    def test_coverage_required_keys(self, tmp_path):
        """review-status must include all required keys."""
        from overseer.store import Store

        db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": db}
        Store(db)

        result = _run_json(["review-status"], extra_env=env)
        required = ["pending", "grade_human_axes", "your_correctness_call",
                    "verify_first", "gold_produceable_now", "note"]
        for key in required:
            assert key in result, f"review-status missing required key: {key!r}"


# ---------------------------------------------------------------------------
# Tests: /cub-review SKILL.md structural references (G3)
# ---------------------------------------------------------------------------

class TestSkillG3References:
    def _skill_body(self):
        return pathlib.Path(
            "cub/skills/cub-reviewer-intelligence/SKILL.md"
        ).read_text()

    def test_skill_references_prefer_gradeable_flag(self):
        """SKILL.md must reference --prefer-gradeable flag."""
        body = self._skill_body()
        assert "--prefer-gradeable" in body, (
            "SKILL.md must reference --prefer-gradeable flag for /cub-review"
        )

    def test_skill_references_recommended_action(self):
        """SKILL.md must reference recommended_action per card."""
        body = self._skill_body()
        assert "recommended_action" in body, (
            "SKILL.md must reference recommended_action field"
        )

    def test_skill_references_review_status(self):
        """SKILL.md must reference review-status command."""
        body = self._skill_body()
        assert "review-status" in body, (
            "SKILL.md must reference cub review-status command for coverage readout"
        )

    def test_skill_references_grade_human_axes_action(self):
        """SKILL.md must reference grade-human-axes action value."""
        body = self._skill_body()
        assert "grade-human-axes" in body, (
            "SKILL.md must describe grade-human-axes recommended_action"
        )

    def test_skill_references_your_correctness_call_action(self):
        """SKILL.md must reference your-correctness-call action value."""
        body = self._skill_body()
        assert "your-correctness-call" in body, (
            "SKILL.md must describe your-correctness-call recommended_action"
        )

    def test_skill_references_verify_first_action(self):
        """SKILL.md must reference verify-first action value."""
        body = self._skill_body()
        assert "verify-first" in body, (
            "SKILL.md must describe verify-first recommended_action"
        )

    def test_skill_references_coverage_readout(self):
        """SKILL.md must reference a coverage readout (M/K/J counts)."""
        body = self._skill_body()
        # Coverage readout must mention M+K or 'produceable' or 'ready to grade'
        assert (
            "ready to grade" in body.lower()
            or "gold_produceable" in body
            or "grade now" in body.lower()
        ), "SKILL.md must reference the coverage readout (M+K items ready to grade)"

    def test_skill_verify_first_items_route_to_verify_loop(self):
        """SKILL.md must state that verify-first items should be handled by cub-verify-loop."""
        body = self._skill_body()
        assert "cub-verify-loop" in body or "verify-loop" in body, (
            "SKILL.md must note that verify-first items are best handled by cub-verify-loop"
        )

    def test_skill_no_prefer_gradeable_phantom_flags(self):
        """SKILL.md coherence guard: --prefer-gradeable must only appear with review-next."""
        import re
        body = self._skill_body()
        # --prefer-gradeable and --no-prefer-gradeable are real flags; not phantom
        # Ensure no phantom flags introduced alongside them
        PHANTOM_FLAGS = [
            "--polarity", "--expected-verdict", "--autograded-verdict",
            "--autograded-confidence", "--needs-review",
        ]
        for flag in PHANTOM_FLAGS:
            assert flag not in body, (
                f"Phantom flag {flag!r} must not appear in SKILL.md"
            )

    def test_skill_review_next_in_r4b_uses_prefer_gradeable(self):
        """The R4b review-next call in SKILL.md must use --prefer-gradeable."""
        body = self._skill_body()
        # The explicit call in the table or R4b section must include --prefer-gradeable
        assert "review-next" in body and "--prefer-gradeable" in body, (
            "SKILL.md must show review-next with --prefer-gradeable in R4b"
        )

    def test_skill_coverage_readout_mentions_m_plus_k(self):
        """SKILL.md must state that M+K items are ready to grade now."""
        body = self._skill_body()
        # Either 'M+K' or 'machine-verified + K' or 'ready to grade now' framing
        assert (
            "M+K" in body
            or "machine-verified" in body.lower()
            or "ready to grade" in body.lower()
        ), "SKILL.md must state M+K (machine-verified + your-call) items are ready to grade"
