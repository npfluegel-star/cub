"""Tests for Phase A learning-substrate split-brain fix.

After consolidation, all LEARNING commands default to the home-level review db
($CUB_REVIEW_DB or ~/.cub/review.db) instead of the per-project state.db.
Explicit --db still wins for backward-compat.

Safety: all tests set CUB_REVIEW_DB -> tmp path; NEVER real ~/.cub/review.db.
"""

import contextlib
import io
import json
import os
import pathlib
import uuid

import pytest

from overseer import cli
from overseer.store import Store


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, env_overrides=None):
    """Run cli.main with args; capture stdout; return (rc, output_str)."""
    buf = io.StringIO()
    old_env = {}
    try:
        if env_overrides:
            for k, v in env_overrides.items():
                old_env[k] = os.environ.get(k)
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
        with contextlib.redirect_stdout(buf):
            rc = cli.main(args)
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return rc, buf.getvalue().strip()


def _run_json(args, env_overrides=None):
    rc, out = _run(args, env_overrides)
    assert rc == 0, f"Command failed rc={rc}: {out!r}"
    return json.loads(out)


def _seed_gold(db, n=1, reviewer_state="pass", human_label="pass",
               provenance="graded"):
    """Seed n gold examples directly into a db."""
    s = Store(db)
    for _ in range(n):
        s.add_dataset_example(
            str(uuid.uuid4()), "ctx", "art",
            reviewer_state, 0.9, human_label, None,
            "real_run", 1,
            graded_by="human",
            human_competence="backed",
            provenance=provenance,
        )


# ---------------------------------------------------------------------------
# AC1: learning commands without --db resolve to $CUB_REVIEW_DB
# ---------------------------------------------------------------------------

class TestNoDbResolvesToReviewDb:
    """Each learning command, when called without --db, reads/writes $CUB_REVIEW_DB."""

    def test_finetune_readiness_no_db_uses_review_db(self, tmp_path):
        """finetune-readiness with no --db reads from $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        _seed_gold(review_db, n=5)

        rc, out = _run(
            ["finetune-readiness"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        # 5 < FINETUNE_MIN_GOLD but n should be 5 (read from review db)
        assert data["n"] == 5

    def test_calibrate_confidence_no_db_uses_review_db(self, tmp_path):
        """calibrate-confidence with no --db reads from $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        # Fewer than 10 pairs → identity (graceful)
        _seed_gold(review_db, n=3)

        rc, out = _run(
            ["calibrate-confidence"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        # insufficient gold → identity calibrator
        assert data["method"] == "identity"

    def test_policy_recommend_no_db_uses_review_db(self, tmp_path):
        """policy-recommend with no --db reads from $CUB_REVIEW_DB (empty → explore)."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)  # ensure schema

        rc, out = _run(
            ["policy-recommend", "--decision-point", "route"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        # No data → should_explore=True
        assert data["should_explore"] is True

    def test_reward_export_no_db_uses_review_db(self, tmp_path):
        """reward-export with no --db reads from $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        _seed_gold(review_db, n=2)

        rc, out = _run(
            ["reward-export"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        lines = [json.loads(l) for l in out.splitlines() if l.strip()]
        assert len(lines) == 2

    def test_audit_priority_no_db_uses_review_db(self, tmp_path):
        """audit-priority with no --db reads from $CUB_REVIEW_DB (empty → empty list)."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)  # ensure schema

        rc, out = _run(
            ["audit-priority"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert isinstance(data, list)
        assert data == []  # empty review db → no candidates

    def test_dataset_list_no_db_uses_review_db(self, tmp_path):
        """dataset-list with no --db reads from $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        _seed_gold(review_db, n=3)

        rc, out = _run(
            ["dataset-list"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert len(data) == 3

    def test_label_add_no_db_uses_review_db(self, tmp_path):
        """label-add with no --db writes to $CUB_REVIEW_DB.
        H4: --graded-by human gold is rejected; test DB routing via --graded-by reviewer row."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)  # ensure schema
        ex_id = str(uuid.uuid4())

        rc, out = _run(
            [
                "label-add",
                "--id", ex_id,
                "--task-context", "ctx",
                "--artifact", "art",
                "--reviewer-state", "pass",
                "--reviewer-confidence", "0.9",
                "--human-label", "pass",
                "--source", "real_run",
                "--graded-by", "reviewer",
            ],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0

        # Verify the row is in the review db, not a per-project db
        s = Store(review_db)
        rows = s.list_dataset_examples()
        assert any(r["id"] == ex_id for r in rows), (
            f"label-add without --db must write to review db; rows={rows}"
        )

    def test_trust_status_no_db_uses_review_db(self, tmp_path):
        """trust-status with no --db reads from $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)  # ensure schema

        rc, out = _run(
            ["trust-status"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert "graded_n" in data
        assert data["graded_n"] == 0  # empty review db

    def test_verify_status_no_db_uses_review_db(self, tmp_path):
        """verify-status with no --db reads from $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)

        rc, out = _run(
            ["verify-status"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert "trust" in data
        assert data["trust"]["graded_n"] == 0


# ---------------------------------------------------------------------------
# AC2: explicit --db ALWAYS wins (backward-compat)
# ---------------------------------------------------------------------------

class TestExplicitDbWins:
    """When --db is given, it overrides CUB_REVIEW_DB (backward-compat)."""

    def test_finetune_readiness_explicit_db_wins(self, tmp_path):
        """finetune-readiness --db <explicit> reads from explicit path, not CUB_REVIEW_DB."""
        explicit_db = str(tmp_path / "explicit.db")
        review_db = str(tmp_path / "review.db")
        # Seed 5 gold in explicit db, 0 in review db
        _seed_gold(explicit_db, n=5)
        Store(review_db)  # empty

        rc, out = _run(
            ["finetune-readiness", "--db", explicit_db],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert data["n"] == 5  # reads from explicit db

    def test_dataset_list_explicit_db_wins(self, tmp_path):
        """dataset-list --db <explicit> reads from explicit path."""
        explicit_db = str(tmp_path / "explicit.db")
        review_db = str(tmp_path / "review.db")
        _seed_gold(explicit_db, n=7)
        Store(review_db)  # empty

        rc, out = _run(
            ["dataset-list", "--db", explicit_db],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert len(data) == 7

    def test_label_add_explicit_db_wins(self, tmp_path):
        """label-add --db <explicit> writes to explicit path, not review db.
        H4: --graded-by human gold is rejected; test DB routing via --graded-by reviewer row."""
        explicit_db = str(tmp_path / "explicit.db")
        review_db = str(tmp_path / "review.db")
        Store(explicit_db)
        Store(review_db)
        ex_id = str(uuid.uuid4())

        _run(
            [
                "label-add", "--db", explicit_db,
                "--id", ex_id,
                "--task-context", "ctx",
                "--artifact", "art",
                "--reviewer-state", "pass",
                "--reviewer-confidence", "0.9",
                "--human-label", "pass",
                "--source", "real_run",
                "--graded-by", "reviewer",
            ],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )

        explicit_rows = Store(explicit_db).list_dataset_examples()
        review_rows = Store(review_db).list_dataset_examples()
        assert any(r["id"] == ex_id for r in explicit_rows), "must write to explicit db"
        assert not any(r["id"] == ex_id for r in review_rows), (
            "must NOT write to review db when --db is explicit"
        )


# ---------------------------------------------------------------------------
# AC3: E2E split-brain proof
# ---------------------------------------------------------------------------

class TestSplitBrainE2E:
    """review-capture → review-grade → finetune-readiness (no --db) — all review db."""

    def test_grade_then_finetune_readiness_sees_increment(self, tmp_path):
        """After grading via review-capture + review-grade, bare finetune-readiness
        reflects the graded gold (n incremented) — the original split-brain bug."""
        review_db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": review_db}

        # Baseline: n=0
        rc, out = _run(["finetune-readiness"], env)
        assert rc == 0
        assert json.loads(out)["n"] == 0

        # Step 1: capture a review item
        rc, out = _run(
            [
                "review-capture",
                "--task-context", "ctx-e2e",
                "--artifact", "art-e2e",
                "--reviewer-state", "pass",
                "--reviewer-confidence", "0.85",
            ],
            env,
        )
        assert rc == 0
        captured_id = json.loads(out)["id"]

        # Step 2: grade it pass → gold
        rc, out = _run(
            ["review-grade", "--id", captured_id, "--verdict", "pass"],
            env,
        )
        assert rc == 0
        grade_out = json.loads(out)
        assert grade_out["is_gold"] is True

        # Step 3: bare finetune-readiness (no --db) must reflect the graded gold
        rc, out = _run(["finetune-readiness"], env)
        assert rc == 0
        data = json.loads(out)
        assert data["n"] == 1, (
            f"split-brain: finetune-readiness without --db must see n=1 after grading; "
            f"got n={data['n']}"
        )


# ---------------------------------------------------------------------------
# AC4: graceful degradation — empty crosscheck on review db
# ---------------------------------------------------------------------------

class TestGracefulDegradation:
    """Commands that JOIN operational/judgment tables must not crash on empty tables."""

    def test_audit_priority_empty_crosscheck_no_crash(self, tmp_path):
        """audit-priority on a review db with only dataset_examples (no crosscheck rows)
        must return a list, not crash."""
        review_db = str(tmp_path / "review.db")
        # Seed pending_audit example only
        s = Store(review_db)
        s.add_dataset_example(
            str(uuid.uuid4()), "ctx", "art", "pass", 0.6, "", None,
            "real_run", 0,
            graded_by="reviewer",
            audit_status="pending_audit",
        )

        rc, out = _run(
            ["audit-priority"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"audit-priority must not crash on empty crosscheck; got rc={rc}"
        data = json.loads(out)
        assert isinstance(data, list)
        assert len(data) == 1  # the pending_audit example
        # has_disagreement must be False (no crosscheck rows)
        assert data[0]["has_disagreement"] is False

    def test_reward_export_empty_crosscheck_no_crash(self, tmp_path):
        """reward-export on a review db with only graded examples (no crosscheck rounds)
        must not crash; produces rows with null independence signals."""
        review_db = str(tmp_path / "review.db")
        _seed_gold(review_db, n=2)

        rc, out = _run(
            ["reward-export"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"reward-export must not crash; got rc={rc}"
        lines = [json.loads(l) for l in out.splitlines() if l.strip()]
        assert len(lines) == 2
        for line in lines:
            # graded rows have null independence signals (no crosscheck rounds)
            assert line["independent_n"] is None

    def test_finetune_readiness_empty_review_db_no_crash(self, tmp_path):
        """finetune-readiness on a completely empty review db (just schema)."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)  # schema only

        rc, out = _run(
            ["finetune-readiness"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert data["ready"] is False
        assert data["n"] == 0

    def test_verify_status_empty_review_db_no_crash(self, tmp_path):
        """verify-status on a completely empty review db (just schema)."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)

        rc, out = _run(
            ["verify-status"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert data["trust"]["graded_n"] == 0

    def test_trust_status_empty_review_db_no_crash(self, tmp_path):
        """trust-status on a completely empty review db."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)

        rc, out = _run(
            ["trust-status"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert data["graded_n"] == 0
        assert data["breaker_tier"] == "locked"


# ---------------------------------------------------------------------------
# AC5: metrics learning-fields use _resolve_review_db (same rule as learning cmds)
# ---------------------------------------------------------------------------

class TestMetricsLearningFieldsSplit:
    """metrics learning-fields resolve via _resolve_review_db: explicit --db wins,
    else $CUB_REVIEW_DB, else ~/.cub/review.db.  This is the same rule as the 19
    learning commands — no env-var gate."""

    def test_metrics_explicit_db_wins_for_learning_fields(self, tmp_path):
        """cub metrics --db <db> reads learning fields from that same db (explicit wins).

        This covers backward-compat: existing tests seed ops + learning in one db
        and pass --db <that-db>; they must continue to work.
        """
        db = str(tmp_path / "combined.db")
        store = Store(db)

        # Seed operational data
        store.create_job("j1", "/brief.yaml", "goal", "/wt", "cub/j1", "batch1", 5)
        store.update_job_status("j1", "passed")
        store.add_iteration("j1", 1, "", "pass", "ok", "sha1", confidence=0.9)

        # Seed learning data in the SAME db (explicit --db wins)
        store.set_agreement(0.91, 15)

        rc, out = _run(
            ["metrics", "--db", db, "--json"],
        )
        assert rc == 0
        data = json.loads(out)

        # Operational fields from db
        assert data["jobs"]["total"] == 1

        # Learning fields also from db (explicit wins)
        a = data["autonomy"]
        assert a["n_gold"] == 15, (
            f"n_gold must come from the explicit --db (15); got {a['n_gold']}"
        )

    def test_metrics_no_gold_returns_none(self, tmp_path):
        """When the db has no calibration data, n_gold and agreement are None."""
        db = str(tmp_path / "ops.db")
        store = Store(db)
        store.create_job("j1", "/brief.yaml", "goal", "/wt", "cub/j1", "batch1", 5)
        store.update_job_status("j1", "passed")
        # no calibration seeded

        rc, out = _run(
            ["metrics", "--db", db, "--json"],
        )
        assert rc == 0
        data = json.loads(out)
        a = data["autonomy"]
        assert a["n_gold"] is None, (
            f"n_gold must be None when no calibration is set; got {a['n_gold']}"
        )


# ---------------------------------------------------------------------------
# AC6: E2E split-brain fix — finetune-readiness and metrics read the same
#       review db (residual split-brain eliminated)
# ---------------------------------------------------------------------------

class TestMetricsConsistencyWithFinetuneReadiness:
    """After grading, cub metrics and cub finetune-readiness must both read from
    the SAME review db — the residual split-brain is gone.

    Resolution rule (same for both commands):
      _resolve_review_db(explicit_db) → explicit_db if given, else $CUB_REVIEW_DB,
      else ~/.cub/review.db.

    For finetune-readiness (no --db): falls back to $CUB_REVIEW_DB → review.db.
    For metrics (--db review.db): explicit wins → review.db.
    Both read from the same db → consistent view.
    """

    def test_metrics_and_finetune_readiness_see_same_graded_examples(self, tmp_path):
        """E2E: after grading gold into review.db, both metrics --db review.db and
        finetune-readiness (no --db, uses $CUB_REVIEW_DB) see the graded example.

        The residual split-brain was: metrics read from the per-project ops db
        (showing n_gold=0) while finetune-readiness read from the review db
        (showing n=1).  After the fix, both read from the review db.
        """
        review_db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": review_db}

        # Step 1: capture + grade a review item into the review db
        rc, out = _run(
            [
                "review-capture",
                "--task-context", "e2e-ctx",
                "--artifact", "e2e-art",
                "--reviewer-state", "pass",
                "--reviewer-confidence", "0.85",
            ],
            env,
        )
        assert rc == 0, f"review-capture failed: {out}"
        captured_id = json.loads(out)["id"]

        rc, out = _run(
            ["review-grade", "--id", captured_id, "--verdict", "pass"],
            env,
        )
        assert rc == 0
        assert json.loads(out)["is_gold"] is True

        # Step 2: finetune-readiness (no --db) reads from $CUB_REVIEW_DB
        rc, out = _run(["finetune-readiness"], env)
        assert rc == 0
        fr_n = json.loads(out)["n"]
        assert fr_n == 1, f"finetune-readiness must see n=1 after grading; got {fr_n}"

        # Step 3: metrics --db review_db reads learning fields from the SAME db.
        # dataset.held_out_gold counts all held_out=1 examples in the learning store;
        # this must also be 1 (the graded example lives in the same review.db).
        rc, out = _run(
            ["metrics", "--db", review_db, "--json"],
            env,
        )
        assert rc == 0
        data = json.loads(out)
        metrics_gold = data["dataset"]["held_out_gold"]
        assert metrics_gold == 1, (
            f"Residual split-brain: metrics.dataset.held_out_gold={metrics_gold} but "
            f"finetune-readiness.n={fr_n}. Both must read from the same review db."
        )

    def test_metrics_explicit_db_reads_learning_from_same_db(self, tmp_path):
        """When metrics is given --db <db>, learning fields come from that same db.

        This covers the backward-compat case: existing tests seed ops AND learning
        data in one db and pass --db <that-db>.  After the fix, --db still wins for
        both the ops store and the learning store.
        """
        db = str(tmp_path / "combined.db")
        store = Store(db)

        # Seed 3 gold examples in the same db
        for i in range(3):
            store.add_dataset_example(
                str(uuid.uuid4()), "ctx", "art", "pass", 0.9, "pass", None,
                "real_run", 1,
                graded_by="human",
                human_competence="backed",
                provenance="graded",
            )

        rc, out = _run(
            ["metrics", "--db", db, "--json"],
        )
        assert rc == 0
        data = json.loads(out)
        # held_out_gold reads from the explicit --db (not the home review.db)
        assert data["dataset"]["held_out_gold"] == 3, (
            f"metrics must read held_out_gold from explicit --db (3); "
            f"got {data['dataset']['held_out_gold']}"
        )

    def test_metrics_cub_review_db_env_used_when_db_matches(self, tmp_path):
        """When $CUB_REVIEW_DB is set and --db points to the same path, metrics
        reads learning fields from that db."""
        review_db = str(tmp_path / "review.db")
        # Seed directly (not via review-capture/grade, to keep it minimal)
        store = Store(review_db)
        for i in range(5):
            store.add_dataset_example(
                str(uuid.uuid4()), "ctx", "art", "pass", 0.9, "pass", None,
                "real_run", 1,
                graded_by="human",
                human_competence="backed",
                provenance="graded",
            )

        rc, out = _run(
            ["metrics", "--db", review_db, "--json"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        data = json.loads(out)
        assert data["dataset"]["held_out_gold"] == 5, (
            f"metrics must report held_out_gold=5 from review db; "
            f"got {data['dataset']['held_out_gold']}"
        )

    def test_metrics_never_reads_real_home_review_db(self, tmp_path, monkeypatch):
        """When $CUB_REVIEW_DB is not set, metrics with explicit --db reads from
        that db (explicit wins), not from HOME/.cub/review.db.
        HOME is monkeypatched to tmp so the default path is safely isolated."""
        # Redirect HOME so ~/.cub/review.db goes to tmp
        monkeypatch.setenv("HOME", str(tmp_path))
        # Explicitly remove CUB_REVIEW_DB so we exercise the HOME-based default
        monkeypatch.delenv("CUB_REVIEW_DB", raising=False)

        db = str(tmp_path / "ops.db")
        store = Store(db)
        # Seed 4 gold examples in ops db
        for i in range(4):
            store.add_dataset_example(
                str(uuid.uuid4()), "ctx", "art", "pass", 0.9, "pass", None,
                "real_run", 1,
                graded_by="human",
                human_competence="backed",
                provenance="graded",
            )

        # With --db ops_db and no CUB_REVIEW_DB, _resolve_review_db(ops_db) → ops_db
        # (explicit wins). Learning fields come from ops_db, NOT from HOME/.cub/review.db
        rc, out = _run(["metrics", "--db", db, "--json"])
        assert rc == 0
        data = json.loads(out)
        # held_out_gold comes from ops_db (explicit --db wins)
        assert data["dataset"]["held_out_gold"] == 4, (
            f"Expected 4 gold from explicit --db, got {data['dataset']['held_out_gold']}"
        )


# ---------------------------------------------------------------------------
# Phase B AC1: crosscheck-record + crosscheck-list default to the review db
# ---------------------------------------------------------------------------

class TestCrosscheckDefaultsToReviewDb:
    """crosscheck-record and crosscheck-list without --db resolve to $CUB_REVIEW_DB."""

    def test_crosscheck_record_no_db_uses_review_db(self, tmp_path):
        """crosscheck-record with no --db writes to $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)  # ensure schema
        cc_id = str(uuid.uuid4())

        rc, out = _run(
            [
                "crosscheck-record",
                "--id", cc_id,
                "--task-context", "ctx-cc",
                "--artifact", "art-cc",
                "--reviewer-verdict", "pass",
                "--critic-verdict", "pass",
            ],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"crosscheck-record failed: {out}"
        data = json.loads(out)
        assert data["id"] == cc_id
        assert data["agree"] is True

        # Verify the row is in the review db
        s = Store(review_db)
        rows = s.list_crosscheck()
        assert any(r["id"] == cc_id for r in rows), (
            f"crosscheck-record without --db must write to review db; rows={rows}"
        )

    def test_crosscheck_record_explicit_db_wins(self, tmp_path):
        """crosscheck-record --db <explicit> writes to explicit path, not review db."""
        explicit_db = str(tmp_path / "explicit.db")
        review_db = str(tmp_path / "review.db")
        Store(explicit_db)
        Store(review_db)
        cc_id = str(uuid.uuid4())

        rc, out = _run(
            [
                "crosscheck-record",
                "--db", explicit_db,
                "--id", cc_id,
                "--task-context", "ctx-explicit",
                "--artifact", "art-explicit",
                "--reviewer-verdict", "pass",
                "--critic-verdict", "fail",
                "--divergence-note", "critic disagreed",
            ],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"crosscheck-record with explicit --db failed: {out}"

        explicit_rows = Store(explicit_db).list_crosscheck()
        review_rows = Store(review_db).list_crosscheck()
        assert any(r["id"] == cc_id for r in explicit_rows), "must write to explicit db"
        assert not any(r["id"] == cc_id for r in review_rows), (
            "must NOT write to review db when --db is explicit"
        )

    def test_crosscheck_list_no_db_reads_review_db(self, tmp_path):
        """crosscheck-list with no --db reads from $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)

        # Write a row directly via the store
        s = Store(review_db)
        cc_id = str(uuid.uuid4())
        s.add_crosscheck(cc_id, "ctx-list", "art-list", "pass", "pass", 1)

        rc, out = _run(
            ["crosscheck-list"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"crosscheck-list failed: {out}"
        rows = json.loads(out)
        assert any(r["id"] == cc_id for r in rows), (
            f"crosscheck-list without --db must read from review db; rows={rows}"
        )

    def test_crosscheck_list_explicit_db_wins(self, tmp_path):
        """crosscheck-list --db <explicit> reads from explicit path, not review db."""
        explicit_db = str(tmp_path / "explicit.db")
        review_db = str(tmp_path / "review.db")
        Store(explicit_db)
        Store(review_db)

        # Seed row only in explicit db
        cc_id = str(uuid.uuid4())
        Store(explicit_db).add_crosscheck(cc_id, "ctx-ex", "art-ex", "pass", "pass", 1)

        rc, out = _run(
            ["crosscheck-list", "--db", explicit_db],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        rows = json.loads(out)
        assert any(r["id"] == cc_id for r in rows), (
            "crosscheck-list --db explicit must read from explicit db"
        )


# ---------------------------------------------------------------------------
# Phase B AC3: structural tests — SKILL.md verification
# ---------------------------------------------------------------------------

class TestSkillStructuralConstraints:
    """Structural guards: SKILL.md files reference review-capture and omit per-project
    --db from learning writes as required by Phase B."""

    def test_cub_do_skill_has_review_capture(self):
        """cub-do SKILL.md must reference cub review-capture (close capture gap)."""
        body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()
        assert "review-capture" in body, (
            "cub-do SKILL.md must reference cub review-capture for the provisional artifact"
        )

    def test_cub_verify_loop_skill_has_review_capture_or_no_db_on_label(self):
        """cub-verify-loop SKILL.md gold label-add must not use a per-project --db."""
        import re
        body = pathlib.Path("cub/skills/cub-verify-loop/SKILL.md").read_text()
        # Check that label-add invocations don't include '--db <db>' immediately after label-add
        # (the old per-project form). The check looks for 'label-add --db' fragment.
        lines = body.splitlines()
        label_add_lines = [l.strip() for l in lines
                           if re.search(r'label-add\s+--db', l)]
        assert not label_add_lines, (
            f"cub-verify-loop SKILL.md still has per-project --db on label-add:\n"
            + "\n".join(label_add_lines)
        )

    def test_orchestrator_no_double_write_provisional(self):
        """cub-orchestrator SKILL.md done/escalate blocks must NOT have the redundant
        per-project label-add alongside review-capture (double-write removed)."""
        import re
        body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
        # review-capture must still be present
        assert "review-capture" in body, (
            "cub-orchestrator SKILL.md must retain cub review-capture"
        )
        # Per AC3: the per-project label-add (label-add --db ...) must be removed from
        # done/escalate blocks. Check that 'label-add --db' fragment is gone.
        lines = body.splitlines()
        label_add_with_db = [l.strip() for l in lines
                             if re.search(r'label-add\s+--db', l)]
        assert not label_add_with_db, (
            "cub-orchestrator SKILL.md still has per-project label-add --db "
            "(double-write not removed):\n" + "\n".join(label_add_with_db)
        )

    def test_cub_crosscheck_skill_references_review_db(self):
        """cub-crosscheck SKILL.md must not use per-project --db on crosscheck-record."""
        import re
        body = pathlib.Path("cub/skills/cub-crosscheck/SKILL.md").read_text()
        lines = body.splitlines()
        bad = [l.strip() for l in lines
               if re.search(r'crosscheck-record\s+--db', l)]
        assert not bad, (
            "cub-crosscheck SKILL.md has crosscheck-record with per-project --db:\n"
            + "\n".join(bad)
        )

    def test_cub_reviewer_intelligence_no_per_project_db_on_learning_writes(self):
        """cub-reviewer-intelligence SKILL.md must not use --db <db> on crosscheck-list
        learning writes (those now default to the review db)."""
        import re
        body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
        lines = body.splitlines()
        # crosscheck-list with --db <db> is now wrong — should omit --db.
        # A bad line has 'crosscheck-list' where the --db appears BEFORE any other
        # subcommand keyword on the same token sequence following crosscheck-list.
        # Simple heuristic: the fragment "crosscheck-list --db" must not appear.
        bad_cc = [l.strip() for l in lines
                  if re.search(r'crosscheck-list\s+--db', l)]
        assert not bad_cc, (
            "cub-reviewer-intelligence SKILL.md has crosscheck-list --db "
            "(learning write; must omit --db):\n" + "\n".join(bad_cc)
        )

    def test_cub_reviewer_intelligence_no_per_project_db_on_adjudicate(self):
        """cub-reviewer-intelligence SKILL.md must not use --db <db> on
        crosscheck-adjudicate (now defaults to review db)."""
        import re
        body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
        lines = body.splitlines()
        bad = [l.strip() for l in lines
               if re.search(r'crosscheck-adjudicate\s+--db', l)]
        assert not bad, (
            "cub-reviewer-intelligence SKILL.md has crosscheck-adjudicate --db "
            "(must omit --db; routes to review db):\n" + "\n".join(bad)
        )

    def test_cub_reviewer_intelligence_no_per_project_db_on_mark_distilled(self):
        """cub-reviewer-intelligence SKILL.md must not use --db <db> on
        crosscheck-mark-distilled (now defaults to review db)."""
        import re
        body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
        lines = body.splitlines()
        bad = [l.strip() for l in lines
               if re.search(r'crosscheck-mark-distilled\s+--db', l)]
        assert not bad, (
            "cub-reviewer-intelligence SKILL.md has crosscheck-mark-distilled --db "
            "(must omit --db; routes to review db):\n" + "\n".join(bad)
        )


# ---------------------------------------------------------------------------
# Phase B AC2 (extended): crosscheck-adjudicate + crosscheck-mark-distilled
# default to review db; explicit --db still wins.
# ---------------------------------------------------------------------------

class TestCrosscheckMutationCmdsDefaultToReviewDb:
    """crosscheck-adjudicate and crosscheck-mark-distilled must resolve to
    $CUB_REVIEW_DB when no --db is supplied (the bug: they were left with
    required=True pointing at per-project db while record/list wrote to review db)."""

    def _seed_crosscheck(self, db: str, cc_id: str) -> None:
        """Seed a single crosscheck row directly into db."""
        Store(db).add_crosscheck(
            cc_id, "ctx-mut", "art-mut", "pass", "fail", 0,
            divergence_note="critic disagreed",
        )

    def test_crosscheck_adjudicate_no_db_uses_review_db(self, tmp_path):
        """crosscheck-adjudicate with no --db reads/writes $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        cc_id = str(uuid.uuid4())
        self._seed_crosscheck(review_db, cc_id)

        rc, out = _run(
            [
                "crosscheck-adjudicate",
                "--id", cc_id,
                "--outcome", "critic_right",
                "--lesson", "reviewer missed the error",
            ],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"crosscheck-adjudicate failed: {out}"
        data = json.loads(out)
        assert data["id"] == cc_id
        assert data["outcome"] == "critic_right"

        # Verify outcome is persisted in the review db
        row = Store(review_db).get_crosscheck(cc_id)
        assert row is not None
        assert row["outcome"] == "critic_right"

    def test_crosscheck_adjudicate_explicit_db_wins(self, tmp_path):
        """crosscheck-adjudicate --db <explicit> writes to explicit path, not review db."""
        explicit_db = str(tmp_path / "explicit.db")
        review_db = str(tmp_path / "review.db")
        cc_id = str(uuid.uuid4())
        self._seed_crosscheck(explicit_db, cc_id)
        Store(review_db)  # empty schema

        rc, out = _run(
            [
                "crosscheck-adjudicate",
                "--db", explicit_db,
                "--id", cc_id,
                "--outcome", "original_right",
            ],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"crosscheck-adjudicate with explicit --db failed: {out}"

        # Must be in explicit db, not review db
        assert Store(explicit_db).get_crosscheck(cc_id)["outcome"] == "original_right"
        assert Store(review_db).get_crosscheck(cc_id) is None

    def test_crosscheck_mark_distilled_no_db_uses_review_db(self, tmp_path):
        """crosscheck-mark-distilled with no --db reads/writes $CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        cc_id = str(uuid.uuid4())
        self._seed_crosscheck(review_db, cc_id)

        rc, out = _run(
            ["crosscheck-mark-distilled", "--id", cc_id],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"crosscheck-mark-distilled failed: {out}"
        data = json.loads(out)
        assert data["id"] == cc_id
        assert data["distilled_at"] is not None

        # Verify distilled_at is persisted in the review db
        row = Store(review_db).get_crosscheck(cc_id)
        assert row is not None
        assert row["distilled_at"] is not None

    def test_crosscheck_mark_distilled_explicit_db_wins(self, tmp_path):
        """crosscheck-mark-distilled --db <explicit> writes to explicit path."""
        explicit_db = str(tmp_path / "explicit.db")
        review_db = str(tmp_path / "review.db")
        cc_id = str(uuid.uuid4())
        self._seed_crosscheck(explicit_db, cc_id)
        Store(review_db)  # empty schema

        rc, out = _run(
            ["crosscheck-mark-distilled", "--db", explicit_db, "--id", cc_id],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, f"crosscheck-mark-distilled with explicit --db failed: {out}"

        # Must be in explicit db, not review db
        assert Store(explicit_db).get_crosscheck(cc_id)["distilled_at"] is not None
        assert Store(review_db).get_crosscheck(cc_id) is None


# ---------------------------------------------------------------------------
# Phase B E2E: full crosscheck lifecycle on review db (the bug scenario)
# ---------------------------------------------------------------------------

class TestCrosscheckLifecycleE2E:
    """E2E: crosscheck-record → crosscheck-list → crosscheck-adjudicate → state
    reflects adjudication.  All against the same $CUB_REVIEW_DB (no --db).

    This is the exact bug scenario: record/list wrote to review db but adjudicate
    looked in per-project db → 'crosscheck id not found'.
    """

    def test_crosscheck_full_lifecycle_no_db(self, tmp_path):
        """record (no --db) → list (no --db) shows it → adjudicate (no --db)
        succeeds on the SAME id → state updated in review db."""
        review_db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": review_db}
        cc_id = str(uuid.uuid4())

        # Step 1: record a crosscheck disagreement
        rc, out = _run(
            [
                "crosscheck-record",
                "--id", cc_id,
                "--task-context", "e2e-ctx",
                "--artifact", "e2e-art",
                "--reviewer-verdict", "pass",
                "--critic-verdict", "fail",
                "--divergence-note", "critic found a real error",
            ],
            env,
        )
        assert rc == 0, f"crosscheck-record failed: {out}"
        data = json.loads(out)
        assert data["id"] == cc_id
        assert data["agree"] is False  # disagreement

        # Step 2: list shows it
        rc, out = _run(["crosscheck-list"], env)
        assert rc == 0
        rows = json.loads(out)
        assert any(r["id"] == cc_id for r in rows), (
            f"crosscheck-list must show the recorded row; got {rows}"
        )

        # Step 3: adjudicate (no --db) on that id must SUCCEED (the bug: id not found)
        rc, out = _run(
            [
                "crosscheck-adjudicate",
                "--id", cc_id,
                "--outcome", "critic_right",
                "--lesson", "reviewer missed real error",
            ],
            env,
        )
        assert rc == 0, (
            f"crosscheck-adjudicate (no --db) failed with rc={rc}: {out!r}. "
            f"Bug: adjudicate looked in per-project db but record/list wrote to review db."
        )
        data = json.loads(out)
        assert data["outcome"] == "critic_right"

        # Step 4: verify state in review db reflects adjudication
        row = Store(review_db).get_crosscheck(cc_id)
        assert row is not None, "row must be in review db"
        assert row["outcome"] == "critic_right"

    def test_crosscheck_mark_distilled_after_record_no_db(self, tmp_path):
        """record (no --db) → mark-distilled (no --db) succeeds on same id."""
        review_db = str(tmp_path / "review.db")
        env = {"CUB_REVIEW_DB": review_db}
        cc_id = str(uuid.uuid4())

        # Record
        rc, out = _run(
            [
                "crosscheck-record",
                "--id", cc_id,
                "--task-context", "ctx-distill",
                "--artifact", "art-distill",
                "--reviewer-verdict", "pass",
                "--critic-verdict", "pass",
            ],
            env,
        )
        assert rc == 0

        # Mark distilled
        rc, out = _run(["crosscheck-mark-distilled", "--id", cc_id], env)
        assert rc == 0, (
            f"crosscheck-mark-distilled (no --db) failed rc={rc}: {out!r}. "
            f"Bug: mark-distilled looked in per-project db."
        )
        data = json.loads(out)
        assert data["distilled_at"] is not None

        # Verify
        row = Store(review_db).get_crosscheck(cc_id)
        assert row["distilled_at"] is not None


# ---------------------------------------------------------------------------
# Phase B guard: full crosscheck family consistently in _LEARNING_CMDS
# ---------------------------------------------------------------------------

class TestCrosscheckFamilyConsistentInLearningSet:
    """Guard: all four crosscheck mutation commands are in _LEARNING_CMDS.

    This prevents a partial-set regression where record/list are in the set
    but adjudicate/mark-distilled fall back to per-project db resolution.
    """

    def _get_learning_cmds(self) -> set:
        """Extract the _LEARNING_CMDS set from a live cli.main() run.

        We can't import _LEARNING_CMDS directly (it's defined inside main()),
        so we verify indirectly: call each command with no --db against an
        env-var review db and confirm it resolves there, not to a missing db.
        """
        return None  # not used; we verify behaviorally below

    def test_crosscheck_record_resolves_to_review_db(self, tmp_path):
        """crosscheck-record with no --db resolves to CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        Store(review_db)
        cc_id = str(uuid.uuid4())

        rc, _ = _run(
            [
                "crosscheck-record",
                "--id", cc_id,
                "--task-context", "guard-ctx",
                "--artifact", "guard-art",
                "--reviewer-verdict", "pass",
                "--critic-verdict", "pass",
            ],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0
        assert Store(review_db).get_crosscheck(cc_id) is not None, (
            "crosscheck-record must resolve to review db (in _LEARNING_CMDS)"
        )

    def test_crosscheck_list_resolves_to_review_db(self, tmp_path):
        """crosscheck-list with no --db resolves to CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        cc_id = str(uuid.uuid4())
        Store(review_db).add_crosscheck(cc_id, "gc", "ga", "pass", "pass", 1)

        rc, out = _run(["crosscheck-list"], env_overrides={"CUB_REVIEW_DB": review_db})
        assert rc == 0
        rows = json.loads(out)
        assert any(r["id"] == cc_id for r in rows), (
            "crosscheck-list must resolve to review db (in _LEARNING_CMDS)"
        )

    def test_crosscheck_adjudicate_resolves_to_review_db(self, tmp_path):
        """crosscheck-adjudicate with no --db resolves to CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        cc_id = str(uuid.uuid4())
        Store(review_db).add_crosscheck(cc_id, "gc", "ga", "pass", "fail", 0)

        rc, out = _run(
            ["crosscheck-adjudicate", "--id", cc_id, "--outcome", "original_right"],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, (
            f"crosscheck-adjudicate must resolve to review db (in _LEARNING_CMDS); "
            f"rc={rc}: {out!r}"
        )
        assert Store(review_db).get_crosscheck(cc_id)["outcome"] == "original_right"

    def test_crosscheck_mark_distilled_resolves_to_review_db(self, tmp_path):
        """crosscheck-mark-distilled with no --db resolves to CUB_REVIEW_DB."""
        review_db = str(tmp_path / "review.db")
        cc_id = str(uuid.uuid4())
        Store(review_db).add_crosscheck(cc_id, "gc", "ga", "pass", "pass", 1)

        rc, out = _run(
            ["crosscheck-mark-distilled", "--id", cc_id],
            env_overrides={"CUB_REVIEW_DB": review_db},
        )
        assert rc == 0, (
            f"crosscheck-mark-distilled must resolve to review db (in _LEARNING_CMDS); "
            f"rc={rc}: {out!r}"
        )
        assert Store(review_db).get_crosscheck(cc_id)["distilled_at"] is not None
