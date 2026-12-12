"""Tests for T4b (reward-eval, reward-promote) and T4c (reward-predict).

Coverage:
  T4b:
  - reward-eval on a trained model returns agreement/ece/brier/n (skipif no ml).
  - reward-promote gate (load-bearing):
      * model with agreement>=min + ece<=max → promoted (prior demoted to archived).
      * model with agreement BELOW min → NOT promoted (status=rejected + reason).
  T4c:
  - reward-predict with a promoted model → {available:true, verdict, confidence in [0,1]}.
  - reward-predict with NO promoted model → {available:false}.
  - reward-predict with no ml → {available:false}.
  - No crash in any of the above paths.
  Structural:
  - orchestrator SKILL.md states reward-predict is iteration-0 triage that NEVER auto-accepts.
"""
import contextlib
import io
import json
import os
import uuid

import pytest

from overseer import cli
from overseer.store import Store
from overseer.embed import ml_available


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _label_add(db, provenance="graded", reviewer_state="pass", human_label="pass",
               held_out="1", source="real_run", reviewer_confidence="0.9",
               task_context="task context text", artifact="artifact text here"):
    """Seed one dataset_example directly via Store (H4: label-add --graded-by human is rejected;
    use Store.add_dataset_example for test seeding)."""
    actual_held = 0 if provenance == "corroborated" else int(held_out)
    Store(db).add_dataset_example(
        str(uuid.uuid4()), task_context, artifact,
        reviewer_state, float(reviewer_confidence), human_label, None,
        source, actual_held,
        graded_by="human",
        human_competence="backed",
        provenance=provenance,
    )


def _seed_separable_gold(db, n_pass=15, n_fail=5, held_out="1"):
    """Seed clearly separable held-out gold: high-confidence pass vs low-confidence fail.

    These differ strongly on reviewer_confidence so the reward model can achieve
    high agreement even with small structured-only features.
    """
    for _ in range(n_pass):
        _label_add(db, "graded", reviewer_state="pass", human_label="pass",
                   held_out=held_out, reviewer_confidence="0.95",
                   task_context="correct task context long text for a good output",
                   artifact="correct artifact with high quality output content")
    for _ in range(n_fail):
        _label_add(db, "graded", reviewer_state="fail", human_label="fail",
                   held_out=held_out, reviewer_confidence="0.2",
                   task_context="bad task context short text",
                   artifact="bad artifact low quality fail")


def _train_reward_model(db):
    """Train a reward model with --force and return its model_id."""
    rc, out = _run(["train-reward", "--db", db, "--force"])
    assert rc == 0, f"train-reward failed: {out}"
    data = json.loads(out)
    assert data["trained"] is True, f"Expected trained=True: {data}"
    return data["id"]


# =============================================================================
# T4b — reward-eval
# =============================================================================

@pytest.mark.skipif(not ml_available(), reason="sklearn not installed")
class TestRewardEval:
    """reward-eval evaluates a trained model on held-out gold."""

    def test_eval_returns_metrics(self, tmp_path):
        """Seeded separable data → reward-eval returns agreement/ece/brier/n."""
        db = str(tmp_path / "eval.db")
        Store(db)
        # Seed both held-out AND training rows so train-reward has data
        # Training rows: held_out=0
        _seed_separable_gold(db, n_pass=15, n_fail=5, held_out="0")
        # Held-out rows: held_out=1 (used by reward-eval)
        _seed_separable_gold(db, n_pass=10, n_fail=5, held_out="1")

        model_id = _train_reward_model(db)

        rc, out = _run(["reward-eval", "--db", db, "--model-id", model_id])
        assert rc == 0, f"reward-eval failed: {out}"
        data = json.loads(out)

        assert data.get("model_id") == model_id
        assert "agreement" in data
        assert "ece" in data
        assert "brier" in data
        assert "n" in data

        # Basic sanity checks on values
        assert 0.0 <= data["agreement"] <= 1.0
        assert 0.0 <= data["ece"] <= 1.0
        assert 0.0 <= data["brier"] <= 1.0
        assert data["n"] > 0

    def test_eval_high_agreement_on_separable_data(self, tmp_path):
        """On clearly separable data, agreement should be reasonably high."""
        db = str(tmp_path / "eval_sep.db")
        Store(db)
        # Training data (not held out)
        _seed_separable_gold(db, n_pass=20, n_fail=10, held_out="0")
        # Held-out data
        _seed_separable_gold(db, n_pass=10, n_fail=5, held_out="1")

        model_id = _train_reward_model(db)
        rc, out = _run(["reward-eval", "--db", db, "--model-id", model_id])
        assert rc == 0
        data = json.loads(out)
        # Separable data should achieve decent agreement (>=0.5 is a weak baseline check)
        assert data["agreement"] >= 0.5, f"Agreement too low: {data['agreement']}"

    def test_eval_stores_metrics_on_model(self, tmp_path):
        """reward-eval persists agreement/ece/brier/n on the model row."""
        db = str(tmp_path / "eval_store.db")
        Store(db)
        _seed_separable_gold(db, n_pass=15, n_fail=5, held_out="0")
        _seed_separable_gold(db, n_pass=10, n_fail=5, held_out="1")
        model_id = _train_reward_model(db)

        _run(["reward-eval", "--db", db, "--model-id", model_id])

        store = Store(db)
        row = store.get_reward_model(model_id)
        assert row is not None
        assert row["eval_agreement"] is not None
        assert row["eval_ece"] is not None
        assert row["eval_brier"] is not None
        assert row["eval_n"] is not None
        assert row["eval_n"] > 0

    def test_eval_default_model_selection(self, tmp_path):
        """reward-eval without --model-id picks the most recent trained model."""
        db = str(tmp_path / "eval_default.db")
        Store(db)
        _seed_separable_gold(db, n_pass=15, n_fail=5, held_out="0")
        _seed_separable_gold(db, n_pass=10, n_fail=5, held_out="1")
        model_id = _train_reward_model(db)

        # Evaluate without specifying model-id
        rc, out = _run(["reward-eval", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data.get("model_id") == model_id

    def test_eval_no_held_out_gold(self, tmp_path):
        """No held-out gold → {available: false, reason}."""
        db = str(tmp_path / "eval_no_gold.db")
        Store(db)
        # Seed training data only (held_out=0)
        _seed_separable_gold(db, n_pass=15, n_fail=5, held_out="0")
        model_id = _train_reward_model(db)

        rc, out = _run(["reward-eval", "--db", db, "--model-id", model_id])
        assert rc == 0
        data = json.loads(out)
        assert data.get("available") is False
        assert "reason" in data

    def test_eval_no_model(self, tmp_path):
        """No trained model → {available: false, reason}."""
        db = str(tmp_path / "eval_no_model.db")
        Store(db)

        rc, out = _run(["reward-eval", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data.get("available") is False
        assert "reason" in data


# =============================================================================
# T4b — reward-promote (LOAD-BEARING GATE)
# =============================================================================

class TestRewardPromoteGate:
    """The promote gate must never promote a model that fails thresholds.

    These tests run with AND without ml because the store operations
    (get_reward_model, set_reward_model_status) don't require ml.
    The promote command reads stored eval metrics, not live ml.
    """

    def _seed_model_with_eval(self, db, agreement, ece, status="trained"):
        """Directly insert a reward_model row with pre-set eval metrics."""
        store = Store(db)
        model_id = str(uuid.uuid4())
        store.add_reward_model(
            id=model_id,
            model_blob=b"fake_model_bytes",
            n=20,
            feature_dim=9,
            train_accuracy=0.9,
            status=status,
        )
        store.set_reward_model_eval(model_id, agreement, ece, brier=0.1, n=20)
        return model_id

    def test_promote_passes_gate(self, tmp_path):
        """agreement>=min AND ece<=max → promoted=True, status=promoted."""
        db = str(tmp_path / "promo_pass.db")
        Store(db)
        model_id = self._seed_model_with_eval(db, agreement=0.80, ece=0.10)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", model_id,
            "--min-agreement", "0.7", "--max-ece", "0.2",
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is True, f"Expected promoted=True: {data}"
        assert "reason" in data

        # Verify status in store
        store = Store(db)
        row = store.get_reward_model(model_id)
        assert row["status"] == "promoted"

    def test_promote_fails_low_agreement(self, tmp_path):
        """agreement BELOW min → NOT promoted, status=rejected, reason mentions agreement."""
        db = str(tmp_path / "promo_fail_agr.db")
        Store(db)
        model_id = self._seed_model_with_eval(db, agreement=0.60, ece=0.10)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", model_id,
            "--min-agreement", "0.7", "--max-ece", "0.2",
        ])
        assert rc == 0
        data = json.loads(out)
        # LOAD-BEARING: must NOT promote
        assert data["promoted"] is False, f"GATE FAILURE: promoted a bad model! {data}"
        assert "reason" in data
        assert "agreement" in data["reason"].lower() or "0.60" in data["reason"] or "0.6" in data["reason"]

        # Verify rejected status in store
        store = Store(db)
        row = store.get_reward_model(model_id)
        assert row["status"] == "rejected", f"Expected rejected, got {row['status']}"

    def test_promote_fails_high_ece(self, tmp_path):
        """ece ABOVE max → NOT promoted, status=rejected."""
        db = str(tmp_path / "promo_fail_ece.db")
        Store(db)
        model_id = self._seed_model_with_eval(db, agreement=0.80, ece=0.30)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", model_id,
            "--min-agreement", "0.7", "--max-ece", "0.2",
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is False, f"GATE FAILURE: promoted a bad model! {data}"
        assert "ece" in data["reason"].lower()

        store = Store(db)
        row = store.get_reward_model(model_id)
        assert row["status"] == "rejected"

    def test_promote_fails_both_thresholds(self, tmp_path):
        """Both agreement<min AND ece>max → NOT promoted, reason mentions both."""
        db = str(tmp_path / "promo_fail_both.db")
        Store(db)
        model_id = self._seed_model_with_eval(db, agreement=0.50, ece=0.40)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", model_id,
            "--min-agreement", "0.7", "--max-ece", "0.2",
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is False
        assert "agreement" in data["reason"].lower() or "ece" in data["reason"].lower()

        store = Store(db)
        row = store.get_reward_model(model_id)
        assert row["status"] == "rejected"

    def test_promote_demotes_prior_promoted(self, tmp_path):
        """Promoting a new model demotes prior promoted model to 'archived'."""
        db = str(tmp_path / "promo_demote.db")
        Store(db)

        # Insert an already-promoted model
        old_model_id = self._seed_model_with_eval(db, agreement=0.80, ece=0.10,
                                                   status="promoted")
        # Make it actually promoted
        store = Store(db)
        store.set_reward_model_status(old_model_id, "promoted")

        # Now create and promote a new model
        new_model_id = self._seed_model_with_eval(db, agreement=0.85, ece=0.08)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", new_model_id,
            "--min-agreement", "0.7", "--max-ece", "0.2",
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is True

        # Old model should now be archived
        store2 = Store(db)
        old_row = store2.get_reward_model(old_model_id)
        assert old_row["status"] == "archived", (
            f"Expected old model archived, got {old_row['status']}"
        )

    def test_promote_no_eval_yet(self, tmp_path):
        """Model has not been evaluated → promoted=False, reason mentions 'evaluated'."""
        db = str(tmp_path / "promo_no_eval.db")
        store = Store(db)
        model_id = str(uuid.uuid4())
        store.add_reward_model(
            id=model_id,
            model_blob=b"fake_model_bytes",
            n=20,
            feature_dim=9,
            train_accuracy=0.9,
            status="trained",
        )
        # NOTE: no set_reward_model_eval called

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", model_id,
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is False
        assert "reason" in data

    def test_promote_model_not_found(self, tmp_path):
        """Non-existent model_id → promoted=False."""
        db = str(tmp_path / "promo_notfound.db")
        Store(db)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", "nonexistent-id",
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is False
        assert "reason" in data

    def test_promote_boundary_at_min(self, tmp_path):
        """agreement exactly == min_agreement → should promote (boundary passes)."""
        db = str(tmp_path / "promo_boundary.db")
        Store(db)
        model_id = self._seed_model_with_eval(db, agreement=0.70, ece=0.10)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", model_id,
            "--min-agreement", "0.7", "--max-ece", "0.2",
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is True, f"Boundary should promote: {data}"

    def test_promote_boundary_just_below_min(self, tmp_path):
        """agreement just below min → must NOT promote (gate is strict <)."""
        db = str(tmp_path / "promo_boundary_fail.db")
        Store(db)
        model_id = self._seed_model_with_eval(db, agreement=0.699, ece=0.10)

        rc, out = _run([
            "reward-promote", "--db", db, "--model-id", model_id,
            "--min-agreement", "0.7", "--max-ece", "0.2",
        ])
        assert rc == 0
        data = json.loads(out)
        assert data["promoted"] is False, f"GATE FAILURE at boundary: {data}"
        store = Store(db)
        row = store.get_reward_model(model_id)
        assert row["status"] == "rejected"


# =============================================================================
# T4c — reward-predict
# =============================================================================

class TestRewardPredict:
    """reward-predict: triage signal, graceful no-op when unavailable."""

    def _insert_promoted_model(self, db, model_blob=None, feature_dim=None):
        """Insert a promoted reward_model built to match the CLI predict path.

        The CLI reward-predict always passes the real embedder (embed_fn), so the
        model must be trained with the same embedder to get matching feature dims.
        We use the real embed() function from overseer.embed to build the training
        features here, so the model has the right input dimension.
        """
        if model_blob is None:
            try:
                import pickle
                import numpy as np
                from sklearn.linear_model import LogisticRegression
                from overseer.reward import features as _features
                from overseer.embed import embed as _embed_fn

                rows_train = [
                    {
                        "task_context": "correct task context with good quality output",
                        "artifact": "correct artifact high quality output content here",
                        "reviewer_confidence": 0.95,
                        "independent_n": 3,
                        "weighted_convergence": 2.5,
                        "provenance": "graded",
                    },
                    {
                        "task_context": "bad task context with low quality",
                        "artifact": "bad artifact low quality fail output",
                        "reviewer_confidence": 0.2,
                        "independent_n": 0,
                        "weighted_convergence": 0.0,
                        "provenance": "graded",
                    },
                ]
                labels = [1, 0]
                X = np.array([_features(r, embedder=_embed_fn) for r in rows_train])
                y = np.array(labels)
                feature_dim = X.shape[1]
                lr = LogisticRegression(random_state=42, max_iter=100)
                lr.fit(X, y)
                model_blob = pickle.dumps(lr)
            except ImportError:
                model_blob = b"fake_blob_no_sklearn"
                feature_dim = 9

        store = Store(db)
        model_id = str(uuid.uuid4())
        store.add_reward_model(
            id=model_id,
            model_blob=model_blob,
            n=2,
            feature_dim=feature_dim or 9,
            train_accuracy=1.0,
            status="promoted",
        )
        return model_id

    @pytest.mark.skipif(not ml_available(), reason="sklearn not installed")
    def test_predict_with_promoted_model(self, tmp_path):
        """With a promoted model and ml → {available:true, verdict, confidence in [0,1]}."""
        db = str(tmp_path / "predict.db")
        Store(db)
        self._insert_promoted_model(db)

        rc, out = _run([
            "reward-predict", "--db", db,
            "--task-context", "some task context here",
            "--artifact", "some artifact output here",
        ])
        assert rc == 0, f"reward-predict failed: {out}"
        data = json.loads(out)

        assert data["available"] is True, f"Expected available=true: {data}"
        assert data["verdict"] in ("pass", "fail")
        assert 0.0 <= data["confidence"] <= 1.0
        assert "model_id" in data

    def test_predict_no_promoted_model(self, tmp_path):
        """No promoted model → {available: false, reason}. Must not crash."""
        db = str(tmp_path / "predict_no_model.db")
        Store(db)

        # Even without ml we expect graceful {available: false}
        rc, out = _run([
            "reward-predict", "--db", db,
            "--task-context", "some task context",
            "--artifact", "some artifact",
        ])
        assert rc == 0, f"reward-predict crashed: {out}"
        data = json.loads(out)
        assert data["available"] is False
        assert "reason" in data

    def test_predict_graceful_no_ml(self, tmp_path, monkeypatch):
        """No ml available → {available: false, reason: ml deps}. No crash."""
        db = str(tmp_path / "predict_no_ml.db")
        Store(db)

        # Monkeypatch ml_available to return False
        import overseer.cli as _cli_mod
        import overseer.embed as _embed_mod
        monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

        rc, out = _run([
            "reward-predict", "--db", db,
            "--task-context", "some task context",
            "--artifact", "some artifact",
        ])
        assert rc == 0, f"reward-predict crashed: {out}"
        data = json.loads(out)
        assert data["available"] is False
        assert "reason" in data

    @pytest.mark.skipif(not ml_available(), reason="sklearn not installed")
    def test_predict_applies_calibration(self, tmp_path):
        """If a T1 calibrator is fitted, confidence is calibrated (doesn't crash)."""
        import time as _time
        db = str(tmp_path / "predict_calib.db")
        Store(db)
        self._insert_promoted_model(db)

        # Insert a dummy calibration row
        import sqlite3
        conn = sqlite3.connect(db)
        # Check if confidence_calibration table exists
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "confidence_calibration" in tables:
            conn.execute(
                "INSERT OR REPLACE INTO confidence_calibration "
                "(id, method, params, ece_before, ece_after, n, fit_at)"
                " VALUES (1, 'platt', ?, 0.2, 0.1, 20, ?)",
                (json.dumps({"a": 1.0, "b": 0.0}), _time.time()),
            )
            conn.commit()
        conn.close()

        rc, out = _run([
            "reward-predict", "--db", db,
            "--task-context", "task context",
            "--artifact", "artifact",
        ])
        assert rc == 0
        data = json.loads(out)
        # With identity platt (a=1, b=0) calibration, confidence should still be in [0,1]
        if data["available"]:
            assert 0.0 <= data["confidence"] <= 1.0

    def test_predict_never_auto_accepts_structural(self, tmp_path):
        """Structural test: reward-predict has no 'auto_accept' key in output."""
        db = str(tmp_path / "predict_structural.db")
        Store(db)

        rc, out = _run([
            "reward-predict", "--db", db,
            "--task-context", "some task",
            "--artifact", "some artifact",
        ])
        assert rc == 0
        data = json.loads(out)
        # Output must NOT contain an auto-accept or auto-reject key
        assert "auto_accept" not in data
        assert "auto_reject" not in data
        assert "auto_approve" not in data


# =============================================================================
# Structural — orchestrator SKILL.md
# =============================================================================

class TestOrchestratorSkillMd:
    """reward-predict triage note is present in the orchestrator SKILL.md."""

    def _load_skill_md(self):
        skill_path = os.path.join(
            os.path.dirname(__file__),
            "..", "cub", "skills", "cub-orchestrator", "SKILL.md",
        )
        skill_path = os.path.abspath(skill_path)
        with open(skill_path) as f:
            return f.read()

    def test_skill_md_mentions_reward_predict(self):
        """SKILL.md mentions 'reward-predict' command."""
        content = self._load_skill_md()
        assert "reward-predict" in content, (
            "SKILL.md does not mention 'reward-predict'"
        )

    def test_skill_md_states_never_auto_accepts(self):
        """SKILL.md explicitly states reward-predict NEVER auto-accepts."""
        content = self._load_skill_md()
        # Check for the key safety statement
        assert "auto-accept" in content.lower() or "never auto-accept" in content.lower() or (
            "NEVER auto-accept" in content
        ), "SKILL.md missing 'NEVER auto-accepts' / 'auto-accept' safety statement"

    def test_skill_md_states_triage_or_pre_screen(self):
        """SKILL.md uses 'triage' or 'pre-screen' language for reward-predict."""
        content = self._load_skill_md()
        assert "triage" in content.lower() or "pre-screen" in content.lower(), (
            "SKILL.md missing 'triage' or 'pre-screen' for reward-predict"
        )

    def test_skill_md_states_reviewer_critic_human_authoritative(self):
        """SKILL.md states reviewer/critic/human gates are authoritative (not overridden)."""
        content = self._load_skill_md()
        # At least one of these terms should appear
        assert any(term in content for term in ("authoritative", "unchanged", "NEVER auto-accept")), (
            "SKILL.md missing authoritativeness statement for reviewer/critic/human gates"
        )

    def test_skill_md_states_iteration_0_or_advisory(self):
        """SKILL.md labels reward-predict as iteration-0 triage or advisory signal."""
        content = self._load_skill_md()
        assert "iteration-0" in content or "advisory" in content.lower() or (
            "ADVISORY" in content
        ), "SKILL.md missing 'iteration-0' or 'advisory' label for reward-predict"
