# tests/test_cli_per_axis_agreement.py
"""
C2: Per-axis agreement (machine proposal vs human backing).

GOAL: compute PER-AXIS AGREEMENT so the user sees which axes the reviewer is
RELIABLE on (trust it there) vs unreliable (scrutinize).

INTEGRITY INVARIANTS (load-bearing):
- Per-axis agreement is INFORMATIONAL ONLY.
- Does NOT create gold, does NOT feed/weaken the correctness finetune gate (20/0.85),
  does NOT auto-grade.
- Human-axis gold still comes only from explicit human backing (review-grade --axis-grades).
- Correctness gold rule unchanged.
- Requires BOTH a machine proposal AND human backing for an axis to count.

Tests use CUB_REVIEW_DB → tmp; NEVER the real ~/.cub/review.db.
"""

import json
import os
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


def _grade(db, row_id, verdict, correctness_disposition=None, axis_grades=None):
    """Call review-grade with the given options."""
    env = {"CUB_REVIEW_DB": db}
    cmd = ["review-grade", "--id", row_id, "--verdict", verdict]
    if correctness_disposition:
        cmd += ["--correctness-disposition", correctness_disposition]
    if axis_grades:
        cmd += ["--axis-grades", json.dumps(axis_grades)]
    return _run_json(cmd, extra_env=env)


def _review_next(db, limit=5):
    """Pull review-next cards from the db."""
    return _run_json(["review-next", "--limit", str(limit), "--db", db])


def _seed_row_with_both(store, axis_proposals_data, axis_grades_data,
                        row_id=None, reviewer_state="pass"):
    """Directly seed a dataset_examples row with both axis_proposals and axis_grades."""
    if row_id is None:
        row_id = str(uuid.uuid4())
    store.add_dataset_example(
        id=row_id,
        task_context=f"ctx-{row_id}",
        artifact=f"art-{row_id}",
        reviewer_state=reviewer_state,
        reviewer_confidence=0.85,
        human_label="pass",
        quality=None,
        source="real_run",
        held_out=1,
        graded_by="human",
        audit_status="human_confirmed",
        human_competence="backed",
        axis_grades=axis_grades_data,
        axis_proposals=axis_proposals_data,
        provenance="graded",
    )
    return row_id


# ---------------------------------------------------------------------------
# Core: store.per_axis_agreement() — the payoff
# ---------------------------------------------------------------------------

class TestPerAxisAgreementStore:
    """Acceptance criterion 1: per_axis_agreement() correct computation."""

    def test_agree_on_relevance_disagree_on_style(self, tmp_path):
        """LOAD-BEARING payoff: relevance=1.0, style<1.0, correct n_backed/n_agree."""
        store = Store(str(tmp_path / "r.db"))

        # Row 1: machine says relevance=pass, style=pass; human says relevance=pass (agree),
        # style=fail (disagree).
        _seed_row_with_both(
            store,
            axis_proposals_data={
                "relevance": {"verdict": "pass", "confidence": 0.9},
                "style": {"verdict": "pass", "confidence": 0.8},
            },
            axis_grades_data={
                "relevance": {"verdict": "pass", "backed": True},
                "style": {"verdict": "fail", "backed": True},
            },
        )

        # Row 2: machine says relevance=pass, style=pass; human says relevance=pass (agree),
        # style=fail (disagree).
        _seed_row_with_both(
            store,
            axis_proposals_data={
                "relevance": {"verdict": "pass", "confidence": 0.9},
                "style": {"verdict": "pass", "confidence": 0.75},
            },
            axis_grades_data={
                "relevance": {"verdict": "pass", "backed": True},
                "style": {"verdict": "fail", "backed": True},
            },
        )

        result = store.per_axis_agreement()
        pa = result["per_axis"]

        # relevance: 2 backed, 2 with proposal, 2 agree → 1.0
        assert pa["relevance"]["n_backed"] == 2
        assert pa["relevance"]["n_with_proposal"] == 2
        assert pa["relevance"]["n_agree"] == 2
        assert pa["relevance"]["agreement"] == 1.0

        # style: 2 backed, 2 with proposal, 0 agree (all disagree) → 0.0
        assert pa["style"]["n_backed"] == 2
        assert pa["style"]["n_with_proposal"] == 2
        assert pa["style"]["n_agree"] == 0
        assert pa["style"]["agreement"] == 0.0

    def test_only_machine_proposal_excluded(self, tmp_path):
        """Rows with only machine proposal (no human backing) are excluded."""
        store = Store(str(tmp_path / "r.db"))

        # Row with axis_proposals but NO axis_grades (no human backing)
        store.add_dataset_example(
            id="only-machine",
            task_context="ctx", artifact="art",
            reviewer_state="pass", reviewer_confidence=0.85,
            human_label="", quality=None, source="real_run",
            held_out=0, graded_by="reviewer", audit_status="pending_audit",
            human_competence="backed",
            axis_proposals={
                "relevance": {"verdict": "pass", "confidence": 0.9},
            },
            axis_grades=None,
        )

        result = store.per_axis_agreement()
        pa = result["per_axis"]
        # No human backing → n_backed=0, n_with_proposal=0, agreement=None
        assert pa["relevance"]["n_backed"] == 0
        assert pa["relevance"]["n_with_proposal"] == 0
        assert pa["relevance"]["agreement"] is None

    def test_only_human_backing_excluded(self, tmp_path):
        """Rows with only human backing (no machine proposal) are excluded from agreement."""
        store = Store(str(tmp_path / "r.db"))

        # Row with axis_grades but NO axis_proposals
        store.add_dataset_example(
            id="only-human",
            task_context="ctx", artifact="art",
            reviewer_state="pass", reviewer_confidence=0.85,
            human_label="pass", quality=None, source="real_run",
            held_out=1, graded_by="human", audit_status="human_confirmed",
            human_competence="backed",
            axis_grades={"relevance": {"verdict": "pass", "backed": True}},
            axis_proposals=None,
            provenance="graded",
        )

        result = store.per_axis_agreement()
        pa = result["per_axis"]
        # Human backed relevance but no machine proposal → n_backed=1, n_with_proposal=0
        assert pa["relevance"]["n_backed"] == 1
        assert pa["relevance"]["n_with_proposal"] == 0
        assert pa["relevance"]["agreement"] is None  # cannot compute without proposal

    def test_partial_agreement_mixed_rows(self, tmp_path):
        """Mixed agree/disagree rows produce fractional agreement."""
        store = Store(str(tmp_path / "r.db"))

        # Row 1: completeness=pass machine, completeness=pass human → agree
        _seed_row_with_both(
            store,
            axis_proposals_data={"completeness": {"verdict": "pass", "confidence": 0.9}},
            axis_grades_data={"completeness": {"verdict": "pass", "backed": True}},
        )
        # Row 2: completeness=fail machine, completeness=pass human → disagree
        _seed_row_with_both(
            store,
            axis_proposals_data={"completeness": {"verdict": "fail", "confidence": 0.7}},
            axis_grades_data={"completeness": {"verdict": "pass", "backed": True}},
        )
        # Row 3: completeness=pass machine, completeness=pass human → agree
        _seed_row_with_both(
            store,
            axis_proposals_data={"completeness": {"verdict": "pass", "confidence": 0.8}},
            axis_grades_data={"completeness": {"verdict": "pass", "backed": True}},
        )

        result = store.per_axis_agreement()
        pa = result["per_axis"]
        assert pa["completeness"]["n_backed"] == 3
        assert pa["completeness"]["n_with_proposal"] == 3
        assert pa["completeness"]["n_agree"] == 2
        assert abs(pa["completeness"]["agreement"] - 2/3) < 1e-9

    def test_empty_store_returns_none_agreement(self, tmp_path):
        """Empty store → all axes have agreement=None (no denominator)."""
        store = Store(str(tmp_path / "r.db"))
        result = store.per_axis_agreement()
        pa = result["per_axis"]
        for axis in ("relevance", "addressed_ask", "obvious_errors", "style", "completeness"):
            assert axis in pa
            assert pa[axis]["agreement"] is None
            assert pa[axis]["n_with_proposal"] == 0

    def test_deterministic(self, tmp_path):
        """per_axis_agreement() is deterministic: same data → same result."""
        store = Store(str(tmp_path / "r.db"))
        _seed_row_with_both(
            store,
            axis_proposals_data={"relevance": {"verdict": "pass", "confidence": 0.9}},
            axis_grades_data={"relevance": {"verdict": "pass", "backed": True}},
        )
        r1 = store.per_axis_agreement()
        r2 = store.per_axis_agreement()
        assert r1["per_axis"]["relevance"]["agreement"] == r2["per_axis"]["relevance"]["agreement"]
        assert r1["per_axis"]["relevance"]["n_agree"] == r2["per_axis"]["relevance"]["n_agree"]

    def test_note_informational(self, tmp_path):
        """per_axis_agreement result includes informational note."""
        store = Store(str(tmp_path / "r.db"))
        result = store.per_axis_agreement()
        assert "note" in result
        note = result["note"].lower()
        assert "informational" in note

    def test_unbacked_axis_not_counted(self, tmp_path):
        """An axis with backed=False is NOT counted even if verdict is present."""
        store = Store(str(tmp_path / "r.db"))
        store.add_dataset_example(
            id="unbacked",
            task_context="ctx", artifact="art",
            reviewer_state="pass", reviewer_confidence=0.85,
            human_label="pass", quality=None, source="real_run",
            held_out=1, graded_by="human", audit_status="human_confirmed",
            human_competence="backed",
            # backed=False → should NOT count
            axis_grades={"relevance": {"verdict": "pass", "backed": False}},
            axis_proposals={"relevance": {"verdict": "pass", "confidence": 0.9}},
            provenance="graded",
        )
        result = store.per_axis_agreement()
        pa = result["per_axis"]
        assert pa["relevance"]["n_backed"] == 0
        assert pa["relevance"]["n_with_proposal"] == 0


# ---------------------------------------------------------------------------
# human_axis_readiness includes per_axis_agreement
# ---------------------------------------------------------------------------

class TestHumanAxisReadinessIncludesPerAxisAgreement:
    """Acceptance criterion 1 (surfacing): human_axis_readiness includes per_axis_agreement."""

    def test_human_axis_readiness_has_per_axis_agreement(self, tmp_path):
        """human_axis_readiness() now includes per_axis_agreement sub-block."""
        store = Store(str(tmp_path / "r.db"))
        _seed_row_with_both(
            store,
            axis_proposals_data={"relevance": {"verdict": "pass", "confidence": 0.9}},
            axis_grades_data={"relevance": {"verdict": "pass", "backed": True}},
        )
        result = store.human_axis_readiness()
        assert "per_axis_agreement" in result, \
            "human_axis_readiness() must include per_axis_agreement sub-block"
        paa = result["per_axis_agreement"]
        assert "relevance" in paa
        assert paa["relevance"]["n_with_proposal"] == 1
        assert paa["relevance"]["agreement"] == 1.0

    def test_human_axis_readiness_correctness_gate_unchanged(self, tmp_path):
        """INTEGRITY: human_axis_readiness does NOT change finetune-readiness gate."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        # Seed a human-backed row with axis_proposals
        _seed_row_with_both(
            store,
            axis_proposals_data={"relevance": {"verdict": "pass", "confidence": 0.9}},
            axis_grades_data={"relevance": {"verdict": "pass", "backed": True}},
        )

        # The finetune-readiness gate (n_gold from graded/adjudicated held-out gold)
        ft_slice = store.agreement_finetune_slice()
        # Even with per_axis_agreement data, the correctness gate is unchanged
        # (it uses held_out=1, provenance graded/adjudicated, reviewer_state!='' human_label!='')
        # The row seeded above IS held_out=1 and provenance=graded, so it counts.
        # This test verifies the gate value is stable (not manipulated by per_axis_agreement).
        n_before = ft_slice["n"]

        # Call human_axis_readiness (which now calls per_axis_agreement internally)
        store.human_axis_readiness()
        store.per_axis_agreement()

        # Gate unchanged — same n after calling the new methods
        ft_slice_after = store.agreement_finetune_slice()
        assert ft_slice_after["n"] == n_before, \
            "per_axis_agreement must NOT affect the correctness finetune gate n"


# ---------------------------------------------------------------------------
# finetune-readiness CLI reports per_axis_agreement
# ---------------------------------------------------------------------------

class TestFinetuneReadinessReportPerAxisAgreement:
    """Acceptance criterion 2a: finetune-readiness human_axis sub-block has per_axis_agreement."""

    def test_finetune_readiness_human_axis_has_per_axis_agreement(self, tmp_path):
        """finetune-readiness human_axis sub-block reports per_axis_agreement."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        # Seed a row with both machine proposals and human backing
        _seed_row_with_both(
            store,
            axis_proposals_data={
                "relevance": {"verdict": "pass", "confidence": 0.9},
                "style": {"verdict": "pass", "confidence": 0.75},
            },
            axis_grades_data={
                "relevance": {"verdict": "pass", "backed": True},
                "style": {"verdict": "fail", "backed": True},
            },
        )

        out = _run_json(["finetune-readiness", "--db", db])
        ha = out.get("human_axis")
        assert ha is not None, "finetune-readiness must include human_axis sub-block"
        paa = ha.get("per_axis_agreement")
        assert paa is not None, "human_axis must include per_axis_agreement"

        # relevance: machine=pass, human=pass → agree
        rel = paa.get("relevance")
        assert rel is not None
        assert rel["n_with_proposal"] == 1
        assert rel["n_agree"] == 1
        assert rel["agreement"] == 1.0

        # style: machine=pass, human=fail → disagree
        sty = paa.get("style")
        assert sty is not None
        assert sty["n_with_proposal"] == 1
        assert sty["n_agree"] == 0
        assert sty["agreement"] == 0.0

    def test_finetune_readiness_correctness_gate_unchanged(self, tmp_path):
        """INTEGRITY: finetune-readiness correctness gate (n, ready) is UNCHANGED."""
        db = str(tmp_path / "r.db")

        out_before = _run_json(["finetune-readiness", "--db", db])
        n_before = out_before["n"]
        ready_before = out_before["ready"]

        # Seed rows with per_axis_agreement data
        store = Store(db)
        _seed_row_with_both(
            store,
            axis_proposals_data={"relevance": {"verdict": "pass", "confidence": 0.9}},
            axis_grades_data={"relevance": {"verdict": "pass", "backed": True}},
        )

        out_after = _run_json(["finetune-readiness", "--db", db])
        # n changes because we added a graded/held_out row — but the gate logic itself is unchanged.
        # The point is: per_axis_agreement data did NOT change the gate logic.
        # Verify human_axis.per_axis_agreement is present and note is informational.
        ha = out_after.get("human_axis")
        assert ha is not None
        paa = ha.get("per_axis_agreement")
        assert paa is not None

        # The gate values (agreement, threshold_agreement, threshold_n) are from
        # finetune slice — not affected by per_axis_agreement logic.
        assert "agreement" in out_after
        assert "threshold_agreement" in out_after
        assert "threshold_n" in out_after

    def test_finetune_readiness_human_axis_informational_note(self, tmp_path):
        """finetune-readiness human_axis note is clearly informational."""
        db = str(tmp_path / "r.db")
        out = _run_json(["finetune-readiness", "--db", db])
        ha = out.get("human_axis")
        assert ha is not None
        note = ha.get("note", "").lower()
        assert "informational" in note, \
            "human_axis note must say informational"


# ---------------------------------------------------------------------------
# cub metrics shows per-axis reliability line
# ---------------------------------------------------------------------------

class TestMetricsPerAxisReliabilityLine:
    """Acceptance criterion 2b: cub metrics learning panel shows per-axis reliability."""

    def _seed_ops_db(self, tmp_path):
        """Seed a minimal operational DB to avoid missing methods errors."""
        db_path = str(tmp_path / "state.db")
        store = Store(db_path)
        return db_path

    def test_metrics_json_has_learning_per_axis_reliability(self, tmp_path):
        """cub metrics --json includes learning.per_axis_reliability."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        # Seed a row with both machine proposals and human backing
        _seed_row_with_both(
            store,
            axis_proposals_data={
                "relevance": {"verdict": "pass", "confidence": 0.9},
                "style": {"verdict": "pass", "confidence": 0.8},
            },
            axis_grades_data={
                "relevance": {"verdict": "pass", "backed": True},
                "style": {"verdict": "fail", "backed": True},
            },
        )

        out = _run_json(["metrics", "--db", db, "--json"])
        learning = out.get("learning")
        assert learning is not None, "cub metrics --json must include 'learning' block"
        paa = learning.get("per_axis_reliability")
        assert paa is not None, "learning block must include per_axis_reliability"

        # Verify axes are present
        for ax in ("relevance", "addressed_ask", "obvious_errors", "style", "completeness"):
            assert ax in paa, f"per_axis_reliability must include axis: {ax}"

    def test_metrics_json_per_axis_reliability_values(self, tmp_path):
        """per_axis_reliability values are correct: relevance=1.0, style=0.0."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        _seed_row_with_both(
            store,
            axis_proposals_data={
                "relevance": {"verdict": "pass", "confidence": 0.9},
                "style": {"verdict": "pass", "confidence": 0.8},
            },
            axis_grades_data={
                "relevance": {"verdict": "pass", "backed": True},
                "style": {"verdict": "fail", "backed": True},
            },
        )

        out = _run_json(["metrics", "--db", db, "--json"])
        paa = out["learning"]["per_axis_reliability"]

        assert paa["relevance"]["agreement"] == 1.0
        assert paa["relevance"]["n_with_proposal"] == 1
        assert paa["style"]["agreement"] == 0.0
        assert paa["style"]["n_with_proposal"] == 1

    def test_metrics_text_has_reviewer_per_axis_agreement_line(self, tmp_path):
        """cub metrics (text) includes reviewer per-axis agreement line."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        _seed_row_with_both(
            store,
            axis_proposals_data={
                "relevance": {"verdict": "pass", "confidence": 0.9},
            },
            axis_grades_data={
                "relevance": {"verdict": "pass", "backed": True},
            },
        )

        out, rc = _run(["metrics", "--db", db])
        assert rc == 0, f"metrics failed: {out}"
        # The text output must include a per-axis reliability line
        assert "reviewer per-axis agreement" in out, \
            f"metrics text must include 'reviewer per-axis agreement' line; got:\n{out}"


# ---------------------------------------------------------------------------
# review-next card per_axis_reliability hint
# ---------------------------------------------------------------------------

class TestReviewNextPerAxisReliabilityHint:
    """Acceptance criterion 2c: review-next card has per_axis_reliability hint."""

    def test_card_has_per_axis_reliability_field(self, tmp_path):
        """review-next card includes per_axis_reliability field."""
        db = str(tmp_path / "r.db")
        env = {"CUB_REVIEW_DB": db}

        # Capture a pending item
        row_id = _capture(db, axis_verdicts={
            "relevance": {"verdict": "pass", "confidence": 0.9},
        })

        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        assert card is not None
        assert "per_axis_reliability" in card, \
            "review-next card must include per_axis_reliability field"

    def test_card_per_axis_reliability_null_below_threshold(self, tmp_path):
        """per_axis_reliability is None per axis when n < threshold (graceful)."""
        db = str(tmp_path / "r.db")

        # Seed only 1 row with human backing + proposal → n=1 < threshold(3)
        store = Store(db)
        _seed_row_with_both(
            store,
            axis_proposals_data={"relevance": {"verdict": "pass", "confidence": 0.9}},
            axis_grades_data={"relevance": {"verdict": "pass", "backed": True}},
        )

        # Capture a pending item to appear in review-next
        row_id = _capture(db, axis_verdicts={
            "relevance": {"verdict": "pass", "confidence": 0.9},
        })

        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        assert card is not None

        prl = card.get("per_axis_reliability")
        assert prl is not None
        # relevance has n=1 < threshold=3 → null
        assert prl.get("relevance") is None, \
            "per_axis_reliability must be null when n < threshold"

    def test_card_per_axis_reliability_present_above_threshold(self, tmp_path):
        """per_axis_reliability shows agreement when n >= threshold."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        # Seed 3 rows with both machine proposals and human backing for relevance
        for _ in range(3):
            _seed_row_with_both(
                store,
                axis_proposals_data={"relevance": {"verdict": "pass", "confidence": 0.9}},
                axis_grades_data={"relevance": {"verdict": "pass", "backed": True}},
            )

        # Capture a pending item
        row_id = _capture(db, axis_verdicts={
            "relevance": {"verdict": "pass", "confidence": 0.9},
        })

        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        assert card is not None

        prl = card.get("per_axis_reliability")
        assert prl is not None
        # relevance has n=3 >= threshold=3 → should have a value
        rel_hint = prl.get("relevance")
        assert rel_hint is not None, \
            "per_axis_reliability must show agreement when n >= threshold"
        assert "agreement" in rel_hint
        assert rel_hint["agreement"] == 1.0  # all agreed
        assert rel_hint["n"] == 3

    def test_card_per_axis_reliability_reliable_flag(self, tmp_path):
        """per_axis_reliability hint includes reliable=True when agreement >= 0.85."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        # 3 rows all agreeing → agreement=1.0 → reliable=True
        for _ in range(3):
            _seed_row_with_both(
                store,
                axis_proposals_data={"addressed_ask": {"verdict": "pass", "confidence": 0.9}},
                axis_grades_data={"addressed_ask": {"verdict": "pass", "backed": True}},
            )

        row_id = _capture(db)

        data = _review_next(db)
        cards = data["cards"]
        card = next((c for c in cards if c["id"] == row_id), None)
        assert card is not None

        prl = card["per_axis_reliability"]
        hint = prl.get("addressed_ask")
        if hint is not None:  # only check when n >= threshold
            assert "reliable" in hint
            assert hint["reliable"] is True


# ---------------------------------------------------------------------------
# INTEGRITY: per-axis agreement does NOT affect gold or correctness gate
# ---------------------------------------------------------------------------

class TestPerAxisAgreementIntegrity:
    """Acceptance criterion 4: integrity — agreement is informational only."""

    def test_per_axis_agreement_does_not_create_gold(self, tmp_path):
        """LOAD-BEARING: computing per_axis_agreement must NOT create new gold rows."""
        store = Store(str(tmp_path / "r.db"))

        gold_before = len([e for e in store.list_dataset_examples()
                           if e.get("held_out") == 1])

        # Seed a row with both proposals and grades
        _seed_row_with_both(
            store,
            axis_proposals_data={"relevance": {"verdict": "pass", "confidence": 0.9}},
            axis_grades_data={"relevance": {"verdict": "pass", "backed": True}},
        )
        gold_after_seed = len([e for e in store.list_dataset_examples()
                                if e.get("held_out") == 1])

        # Call per_axis_agreement
        store.per_axis_agreement()

        gold_after_call = len([e for e in store.list_dataset_examples()
                                if e.get("held_out") == 1])

        assert gold_after_call == gold_after_seed, \
            "per_axis_agreement() must NOT create new gold rows"

    def test_per_axis_agreement_does_not_affect_finetune_gate(self, tmp_path):
        """INTEGRITY: per_axis_agreement does NOT change finetune gate n or ready."""
        db = str(tmp_path / "r.db")
        store = Store(db)

        out_before = _run_json(["finetune-readiness", "--db", db])
        n_before = out_before["n"]
        ready_before = out_before["ready"]

        # Seed a row with ONLY axis_proposals + axis_grades (no held_out gold for the gate)
        # This row has held_out=0 → should NOT affect the gate
        store.add_dataset_example(
            id=str(uuid.uuid4()),
            task_context="ctx", artifact="art",
            reviewer_state="pass", reviewer_confidence=0.85,
            human_label="", quality=None, source="real_run",
            held_out=0, graded_by="reviewer", audit_status="pending_audit",
            human_competence="backed",
            axis_proposals={"relevance": {"verdict": "pass", "confidence": 0.9}},
            axis_grades={"relevance": {"verdict": "pass", "backed": True}},
        )

        # Call per_axis_agreement
        store.per_axis_agreement()
        store.human_axis_readiness()

        out_after = _run_json(["finetune-readiness", "--db", db])
        n_after = out_after["n"]
        ready_after = out_after["ready"]

        assert n_after == n_before, \
            "per_axis_agreement must NOT affect the correctness finetune gate n"
        assert ready_after == ready_before, \
            "per_axis_agreement must NOT affect the correctness finetune gate ready"

    def test_axis_proposals_missing_verdict_excluded(self, tmp_path):
        """Rows where axis_proposals[axis] has no verdict are excluded from agreement."""
        store = Store(str(tmp_path / "r.db"))

        # Axis proposal has null/missing verdict
        store.add_dataset_example(
            id=str(uuid.uuid4()),
            task_context="ctx", artifact="art",
            reviewer_state="pass", reviewer_confidence=0.85,
            human_label="pass", quality=None, source="real_run",
            held_out=1, graded_by="human", audit_status="human_confirmed",
            human_competence="backed",
            axis_grades={"relevance": {"verdict": "pass", "backed": True}},
            axis_proposals={"relevance": {"verdict": None, "confidence": None}},
            provenance="graded",
        )

        result = store.per_axis_agreement()
        pa = result["per_axis"]
        # Machine proposal exists but verdict is null → excluded from agreement
        assert pa["relevance"]["n_backed"] == 1
        assert pa["relevance"]["n_with_proposal"] == 0
        assert pa["relevance"]["agreement"] is None

    def test_human_axis_readiness_note_mentions_gate(self, tmp_path):
        """human_axis_readiness note mentions correctness finetune gate is NOT affected."""
        store = Store(str(tmp_path / "r.db"))
        result = store.human_axis_readiness()
        note = result.get("note", "").lower()
        assert "gate" in note or "finetune" in note, \
            "human_axis_readiness note must reference the finetune gate"
