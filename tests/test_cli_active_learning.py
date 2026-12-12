# tests/test_cli_active_learning.py
"""Tests for _info_gain helper and `cub audit-priority` command (active learning)."""
import json
import pytest
from overseer.cli import _info_gain
from overseer.store import Store
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# _info_gain pure helper tests
# ---------------------------------------------------------------------------

def test_info_gain_is_module_level():
    """_info_gain must be importable from overseer.cli at module level."""
    from overseer.cli import _info_gain
    assert callable(_info_gain)


def test_info_gain_near_0_5_scores_higher_than_near_1_0():
    """A near-0.5-confidence example must score HIGHER than a near-1.0-confidence one."""
    boundary = {"reviewer_confidence": 0.51, "est_marginal_gain": None}
    certain = {"reviewer_confidence": 0.98, "est_marginal_gain": None}
    assert _info_gain(boundary, False) > _info_gain(certain, False)


def test_info_gain_disagreement_scores_higher_than_non_disagreement():
    """An example flagged has_disagreement=True must score higher than an equal one without."""
    ex = {"reviewer_confidence": 0.7, "est_marginal_gain": None}
    assert _info_gain(ex, True) > _info_gain(ex, False)


def test_info_gain_higher_marginal_gain_raises_score():
    """est_marginal_gain=1.0 must score higher than est_marginal_gain=0.0, all else equal."""
    base = {"reviewer_confidence": 0.7, "est_marginal_gain": 0.0}
    high = {"reviewer_confidence": 0.7, "est_marginal_gain": 1.0}
    assert _info_gain(high, False) > _info_gain(base, False)


def test_info_gain_null_confidence_treated_as_max_uncertainty():
    """Missing reviewer_confidence → uncertainty=1.0 (treated as boundary case)."""
    missing = {"reviewer_confidence": None, "est_marginal_gain": None}
    certain = {"reviewer_confidence": 0.99, "est_marginal_gain": None}
    # null confidence should score at least as high as high-certainty
    assert _info_gain(missing, False) >= _info_gain(certain, False)


def test_info_gain_null_confidence_equals_0_5_confidence():
    """Missing reviewer_confidence is treated identically to confidence=0.5."""
    missing = {"reviewer_confidence": None, "est_marginal_gain": None}
    half = {"reviewer_confidence": 0.5, "est_marginal_gain": None}
    assert _info_gain(missing, False) == pytest.approx(_info_gain(half, False))


def test_info_gain_null_marginal_gain_treated_as_zero():
    """Missing est_marginal_gain must behave identically to est_marginal_gain=0.0."""
    null_gain = {"reviewer_confidence": 0.6, "est_marginal_gain": None}
    zero_gain = {"reviewer_confidence": 0.6, "est_marginal_gain": 0.0}
    assert _info_gain(null_gain, False) == pytest.approx(_info_gain(zero_gain, False))


def test_info_gain_weights_sum():
    """Verify the formula constants: 0.5*uncertainty + 0.3*disagreement + 0.2*gain.

    At confidence=0.5 (uncertainty=1), has_disagreement=True, marginal_gain=1.0:
    score = 0.5*1 + 0.3*1 + 0.2*1 = 1.0.
    """
    ex = {"reviewer_confidence": 0.5, "est_marginal_gain": 1.0}
    score = _info_gain(ex, True)
    assert score == pytest.approx(1.0)


def test_info_gain_at_boundary_confidence_no_disagreement_no_gain():
    """At confidence=0.5, no disagreement, no marginal gain: score = 0.5 * 1.0 = 0.5."""
    ex = {"reviewer_confidence": 0.5, "est_marginal_gain": None}
    assert _info_gain(ex, False) == pytest.approx(0.5)


def test_info_gain_at_certainty_no_disagreement_no_gain():
    """At confidence=1.0 (or 0.0), uncertainty=0: score = 0 + 0 + 0 = 0.0."""
    ex_one = {"reviewer_confidence": 1.0, "est_marginal_gain": None}
    ex_zero = {"reviewer_confidence": 0.0, "est_marginal_gain": None}
    assert _info_gain(ex_one, False) == pytest.approx(0.0)
    assert _info_gain(ex_zero, False) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# audit-priority CLI tests
# ---------------------------------------------------------------------------

def _seed_example(db, ex_id, confidence, audit_status, graded_by,
                  task_context="ctx", artifact="art", est_marginal_gain=None):
    """Helper: insert a dataset example via label-add CLI."""
    args = [
        "label-add", "--db", db,
        "--id", ex_id,
        "--task-context", task_context,
        "--artifact", artifact,
        "--reviewer-state", "done",
        "--reviewer-confidence", str(confidence),
        "--human-label", "done",
        "--source", "real_run",
        "--graded-by", graded_by,
        "--audit-status", audit_status,
        "--human-competence", "backed",
    ]
    if est_marginal_gain is not None:
        args += ["--est-marginal-gain", str(est_marginal_gain)]
    rc, _ = _run(args)
    assert rc == 0


def test_audit_priority_basic_ranking(tmp_path):
    """Boundary/disagreement cases must rank above high-certainty examples."""
    db = str(tmp_path / "o.db")
    Store(db)

    # Three examples with different confidences:
    # e1: confidence=0.5 (max uncertainty) — should rank highest
    # e2: confidence=0.55 (near boundary) — should rank above e3
    # e3: confidence=0.95 (high certainty) — should rank lowest
    _seed_example(db, "e1", 0.5, "pending_audit", "reviewer")
    _seed_example(db, "e2", 0.55, "pending_audit", "reviewer")
    _seed_example(db, "e3", 0.95, "self_accepted", "reviewer")

    rc, out = _run(["audit-priority", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 3
    ids = [r["id"] for r in rows]
    # e1 (0.5) and e2 (0.55) should both outrank e3 (0.95)
    assert ids.index("e3") > ids.index("e1")
    assert ids.index("e3") > ids.index("e2")
    # e1 should rank above e2 (e1 is closer to boundary)
    assert ids.index("e1") < ids.index("e2")


def test_audit_priority_disagreement_promotes_rank(tmp_path):
    """An example with a matching crosscheck disagreement should rank above a non-disagreement one."""
    db = str(tmp_path / "o.db")
    Store(db)

    # Two examples with same confidence; e_agree has a disagreement in crosscheck, e_no does not
    _seed_example(db, "e_agree", 0.6, "pending_audit", "reviewer",
                  task_context="ctx_disagree", artifact="art_disagree")
    _seed_example(db, "e_no", 0.6, "pending_audit", "reviewer",
                  task_context="ctx_ok", artifact="art_ok")

    # Record a crosscheck disagreement for e_agree's (task_context, artifact)
    rc, _ = _run([
        "crosscheck-record", "--db", db,
        "--id", "cc1",
        "--task-context", "ctx_disagree",
        "--artifact", "art_disagree",
        "--reviewer-verdict", "done",
        "--critic-verdict", "improving",
    ])
    assert rc == 0

    rc, out = _run(["audit-priority", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    ids = [r["id"] for r in rows]
    # e_agree (with disagreement) must rank above e_no (same confidence, no disagreement)
    assert ids.index("e_agree") < ids.index("e_no")
    # e_agree should have has_disagreement=True
    e_agree_row = next(r for r in rows if r["id"] == "e_agree")
    assert e_agree_row["has_disagreement"] is True
    e_no_row = next(r for r in rows if r["id"] == "e_no")
    assert e_no_row["has_disagreement"] is False


def test_audit_priority_human_graded_excluded(tmp_path):
    """Examples with graded_by='human' must not appear in audit-priority output."""
    db = str(tmp_path / "o.db")
    Store(db)

    _seed_example(db, "e_human", 0.5, "human_confirmed", "human")
    _seed_example(db, "e_rev", 0.5, "pending_audit", "reviewer")

    rc, out = _run(["audit-priority", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    ids = [r["id"] for r in rows]
    assert "e_human" not in ids
    assert "e_rev" in ids


def test_audit_priority_human_graded_pending_excluded(tmp_path):
    """graded_by guard: human + pending_audit must NOT appear (status alone can't exclude it).

    This is a non-vacuous test of the graded_by != 'human' filter at cli.py ~line 1702.
    The human example has audit_status='pending_audit', so it IS in the default candidate
    pool by STATUS — only the graded_by guard can exclude it.  We also seed a non-human
    pending_audit example to confirm the command still returns results.
    """
    db = str(tmp_path / "o.db")
    Store(db)

    # e_human_pending: graded_by=human AND audit_status=pending_audit
    # → IN the default status pool, so ONLY the graded_by guard can remove it
    _seed_example(db, "e_human_pending", 0.5, "pending_audit", "human")
    # e_rev_pending: graded_by=reviewer, same status → must be returned
    _seed_example(db, "e_rev_pending", 0.6, "pending_audit", "reviewer")

    rc, out = _run(["audit-priority", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    ids = [r["id"] for r in rows]
    # The human-graded example must be absent — graded_by guard fired
    assert "e_human_pending" not in ids
    # The reviewer example must be present
    assert "e_rev_pending" in ids


def test_audit_priority_limit_caps_results(tmp_path):
    """--limit N must cap the returned list to at most N rows."""
    db = str(tmp_path / "o.db")
    Store(db)

    for i in range(5):
        _seed_example(db, f"e{i}", 0.5 + i * 0.05, "pending_audit", "reviewer")

    rc, out = _run(["audit-priority", "--db", db, "--limit", "3"])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 3


def test_audit_priority_status_filter(tmp_path):
    """--status pending_audit must return only pending_audit examples (not self_accepted)."""
    db = str(tmp_path / "o.db")
    Store(db)

    _seed_example(db, "e_pending", 0.5, "pending_audit", "reviewer")
    _seed_example(db, "e_self", 0.5, "self_accepted", "reviewer")

    rc, out = _run(["audit-priority", "--db", db, "--status", "pending_audit"])
    assert rc == 0
    rows = json.loads(out)
    ids = [r["id"] for r in rows]
    assert "e_pending" in ids
    assert "e_self" not in ids


def test_audit_priority_empty_returns_empty_list(tmp_path):
    """With no eligible examples, audit-priority returns []."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run(["audit-priority", "--db", db])
    assert rc == 0
    assert json.loads(out) == []


def test_audit_priority_output_fields(tmp_path):
    """Each result row must have the expected fields."""
    db = str(tmp_path / "o.db")
    Store(db)

    _seed_example(db, "e1", 0.6, "pending_audit", "reviewer", est_marginal_gain=0.4)

    rc, out = _run(["audit-priority", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1
    row = rows[0]
    assert "id" in row
    assert "info_gain" in row
    assert "reviewer_confidence" in row
    assert "has_disagreement" in row
    assert "est_marginal_gain" in row
    assert "reason" in row
    assert row["id"] == "e1"
    assert isinstance(row["info_gain"], float)
    assert isinstance(row["has_disagreement"], bool)


def test_audit_priority_deterministic(tmp_path):
    """Same DB → same ranking every time (deterministic)."""
    db = str(tmp_path / "o.db")
    Store(db)

    _seed_example(db, "ea", 0.5, "pending_audit", "reviewer")
    _seed_example(db, "eb", 0.5, "pending_audit", "reviewer")
    _seed_example(db, "ec", 0.7, "self_accepted", "reviewer")

    rc1, out1 = _run(["audit-priority", "--db", db])
    rc2, out2 = _run(["audit-priority", "--db", db])
    assert rc1 == rc2 == 0
    assert json.loads(out1) == json.loads(out2)


def test_audit_priority_info_gain_values_in_output(tmp_path):
    """info_gain in output must match _info_gain helper value (score integrity)."""
    db = str(tmp_path / "o.db")
    Store(db)

    _seed_example(db, "e1", 0.55, "pending_audit", "reviewer", est_marginal_gain=0.3)

    rc, out = _run(["audit-priority", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    row = rows[0]
    expected = _info_gain(
        {"reviewer_confidence": 0.55, "est_marginal_gain": 0.3},
        has_disagreement=False,
    )
    assert row["info_gain"] == pytest.approx(expected)
