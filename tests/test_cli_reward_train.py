"""Tests for `cub train-reward` and the reward model infrastructure.

Covers:
  - DATA GATE: refuses to train on insufficient gold (n<20 / agreement<0.85).
  - DATA GATE: trains with sufficient gold (>=20 graded+adjudicated, agreement>=0.85).
  - --force bypasses the gate for testing purposes.
  - features(): structured-only path (no embedder) always works.
  - features(): with injected encoder, embedding is concatenated (larger dim).
  - train + predict round-trip (sklearn only, skipif not ml_available).
  - migration 38 reward_model table round-trip.
  - get_active_reward_model() returns None when no promoted model exists.
  - graceful: no sklearn → {trained: false, reason: "ml deps..."} (tested via mock).
"""
import io
import json
import contextlib
import sqlite3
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


def _label_add(db, provenance, reviewer_state="pass", human_label="pass",
               held_out="1", source="real_run"):
    """Seed one dataset_example directly via Store (H4: label-add --graded-by human is rejected;
    use Store.add_dataset_example for test seeding)."""
    actual_held = 0 if provenance == "corroborated" else int(held_out)
    Store(db).add_dataset_example(
        str(uuid.uuid4()), "task context text here", "artifact text here",
        reviewer_state, 0.9, human_label, None,
        source, actual_held,
        graded_by="human",
        human_competence="backed",
        provenance=provenance,
    )


def _seed_sufficient_gold(db, n=20, agreement=1.0):
    """Seed n graded held-out gold rows with the given agreement (fraction matching).

    To guarantee at least two label classes (needed for LogisticRegression), at
    least 1 pass and 1 fail row are always seeded when n >= 2, regardless of
    the agreement fraction. The agreement calculation reflects reviewer_state vs
    human_label matching (see agreement_finetune_slice).
    """
    # We want: n rows, all reviewer_state matches human_label (agreement=1.0 means
    # reviewer agrees with human). Mix of pass/fail classes with both classes present.
    n_pass = max(1, int(n * 0.9))  # at least 90% pass
    n_fail = max(1, n - n_pass)    # at least 1 fail
    # Adjust to exactly n total
    if n_pass + n_fail > n:
        n_pass = n - n_fail
    for _ in range(n_pass):
        _label_add(db, "graded", reviewer_state="pass", human_label="pass")
    for _ in range(n_fail):
        _label_add(db, "graded", reviewer_state="fail", human_label="fail")


# =============================================================================
# DATA GATE TESTS (load-bearing — always run)
# =============================================================================

class TestDataGate:
    """The data gate must refuse to train on insufficient gold.

    These tests run even without sklearn because the gate check fires BEFORE
    the ML dependency check. The graceful path returns trained=False.
    """

    def test_gate_refuses_empty_db(self, tmp_path):
        """Empty DB → trained=False with a reason, no model stored."""
        db = str(tmp_path / "gate.db")
        Store(db)

        rc, out = _run(["train-reward", "--db", db])
        assert rc == 0
        data = json.loads(out)

        assert data["trained"] is False
        assert "reason" in data
        # No model should be stored
        models = Store(db).list_reward_models()
        assert len(models) == 0

    def test_gate_refuses_insufficient_n(self, tmp_path):
        """n=5 graded rows (agreement=1.0) → not ready → trained=False."""
        db = str(tmp_path / "gate.db")
        Store(db)
        for _ in range(5):
            _label_add(db, "graded", reviewer_state="pass", human_label="pass")

        rc, out = _run(["train-reward", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is False
        assert "reason" in data
        assert len(Store(db).list_reward_models()) == 0

    def test_gate_refuses_low_agreement(self, tmp_path):
        """n=20 rows but agreement ~0.5 → not ready → trained=False."""
        db = str(tmp_path / "gate.db")
        Store(db)
        for _ in range(10):
            _label_add(db, "graded", reviewer_state="pass", human_label="pass")
        for _ in range(10):
            _label_add(db, "graded", reviewer_state="pass", human_label="fail")

        rc, out = _run(["train-reward", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is False
        assert len(Store(db).list_reward_models()) == 0

    def test_gate_refuses_corroborated_only(self, tmp_path):
        """Only corroborated rows (n=30) → not ready (Invariant 2)."""
        db = str(tmp_path / "gate.db")
        Store(db)
        for _ in range(30):
            _label_add(db, "corroborated", reviewer_state="pass", human_label="pass",
                       held_out="0", source="corroboration")

        rc, out = _run(["train-reward", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is False
        assert len(Store(db).list_reward_models()) == 0

    @pytest.mark.skipif(not ml_available(), reason="sklearn not installed")
    def test_gate_passes_sufficient_gold(self, tmp_path):
        """n=20 graded, agreement=1.0 → ready → trained=True + model stored."""
        db = str(tmp_path / "gate.db")
        Store(db)
        _seed_sufficient_gold(db, n=20, agreement=1.0)

        rc, out = _run(["train-reward", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is True
        assert data["n"] == 20
        assert "feature_dim" in data
        assert "train_accuracy" in data
        assert 0.0 <= data["train_accuracy"] <= 1.0
        # Model should be persisted
        models = Store(db).list_reward_models()
        assert len(models) == 1
        assert models[0]["status"] == "trained"
        assert models[0]["n"] == 20

    @pytest.mark.skipif(not ml_available(), reason="sklearn not installed")
    def test_gate_passes_graded_and_adjudicated(self, tmp_path):
        """10 graded + 10 adjudicated (agreement=1.0) → n=20, trained=True."""
        db = str(tmp_path / "gate.db")
        Store(db)
        # Mix pass/fail so LogisticRegression has both classes
        for _ in range(9):
            _label_add(db, "graded", reviewer_state="pass", human_label="pass")
        for _ in range(1):
            _label_add(db, "graded", reviewer_state="fail", human_label="fail")
        for _ in range(9):
            _label_add(db, "adjudicated", reviewer_state="pass", human_label="pass")
        for _ in range(1):
            _label_add(db, "adjudicated", reviewer_state="fail", human_label="fail")

        rc, out = _run(["train-reward", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is True
        assert data["n"] == 20

    @pytest.mark.skipif(not ml_available(), reason="sklearn not installed")
    def test_force_flag_bypasses_gate(self, tmp_path):
        """--force with n=3 (insufficient) → trained=True anyway."""
        db = str(tmp_path / "gate.db")
        Store(db)
        # Mix labels so LR has both classes
        _label_add(db, "graded", reviewer_state="pass", human_label="pass")
        _label_add(db, "graded", reviewer_state="pass", human_label="pass")
        _label_add(db, "graded", reviewer_state="fail", human_label="fail")

        rc, out = _run(["train-reward", "--db", db, "--force"])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is True
        assert data["n"] == 3

    def test_force_flag_still_graceful_no_ml(self, tmp_path, monkeypatch):
        """--force with no sklearn installed → still {trained: false, reason: ml...}."""
        db = str(tmp_path / "gate.db")
        Store(db)
        for _ in range(3):
            _label_add(db, "graded", reviewer_state="pass", human_label="pass")

        # Simulate sklearn absence by patching the import check in cli
        import builtins
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name in ("sklearn", "numpy"):
                raise ImportError(f"Mocked: {name} not installed")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        rc, out = _run(["train-reward", "--db", db, "--force"])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is False
        assert "ml deps" in data["reason"].lower() or "not installed" in data["reason"].lower()


# =============================================================================
# features() TESTS
# =============================================================================

class TestFeatures:
    """Test the features() function in overseer.reward."""

    def _make_row(self, **kwargs):
        base = {
            "id": "r1",
            "task_context": "evaluate this code",
            "artifact": "def foo(): pass",
            "label": "pass",
            "verdict": "pass",
            "provenance": "graded",
            "certified": True,
            "reviewer_confidence": 0.9,
            "independent_n": None,
            "weighted_convergence": None,
        }
        base.update(kwargs)
        return base

    def test_structured_only_no_embedder(self):
        """features() without embedder returns structured-only vector (non-empty, deterministic)."""
        from overseer.reward import features
        row = self._make_row()
        feat = features(row, embedder=None)
        assert isinstance(feat, list)
        assert len(feat) > 0
        # All floats
        assert all(isinstance(x, float) for x in feat)
        # Deterministic
        feat2 = features(row, embedder=None)
        assert feat == feat2

    def test_structured_signals_values(self):
        """Structured signals: reviewer_confidence, independent_n, provenance one-hot."""
        from overseer.reward import features
        row = self._make_row(
            reviewer_confidence=0.75,
            independent_n=3,
            weighted_convergence=1.5,
            provenance="adjudicated",
        )
        feat = features(row, embedder=None)
        # First three structured signals
        assert feat[0] == pytest.approx(0.75)
        assert feat[1] == pytest.approx(3.0)
        assert feat[2] == pytest.approx(1.5)
        # provenance one-hot: adjudicated → [0, 1, 0]
        assert feat[3] == pytest.approx(0.0)  # graded
        assert feat[4] == pytest.approx(1.0)  # adjudicated
        assert feat[5] == pytest.approx(0.0)  # corroborated

    def test_null_signals_default_to_zero(self):
        """None independent_n / weighted_convergence → 0.0 in feature vector."""
        from overseer.reward import features
        row = self._make_row(independent_n=None, weighted_convergence=None)
        feat = features(row, embedder=None)
        assert feat[1] == pytest.approx(0.0)
        assert feat[2] == pytest.approx(0.0)

    def test_with_embedder_dim_larger(self):
        """With an injected embedder, feature dim is embedding_dim + structured_dim."""
        from overseer.reward import features
        row = self._make_row()
        embed_dim = 8
        # Fake embedder that returns fixed-length vectors
        def fake_embedder(texts):
            return [[0.1] * embed_dim for _ in texts]

        feat_no_embed = features(row, embedder=None)
        feat_with_embed = features(row, embedder=fake_embedder)

        assert len(feat_with_embed) == embed_dim + len(feat_no_embed)
        # Embedding part comes first
        assert feat_with_embed[:embed_dim] == pytest.approx([0.1] * embed_dim)

    def test_embedder_deterministic(self):
        """features() with same embedder is deterministic."""
        from overseer.reward import features
        row = self._make_row()

        def fake_embedder(texts):
            return [[float(i) for i in range(4)] for _ in texts]

        feat1 = features(row, embedder=fake_embedder)
        feat2 = features(row, embedder=fake_embedder)
        assert feat1 == feat2

    def test_provenance_corroborated_one_hot(self):
        """provenance=corroborated → one-hot [0, 0, 1]."""
        from overseer.reward import features
        row = self._make_row(provenance="corroborated")
        feat = features(row, embedder=None)
        assert feat[3] == pytest.approx(0.0)  # graded
        assert feat[4] == pytest.approx(0.0)  # adjudicated
        assert feat[5] == pytest.approx(1.0)  # corroborated

    def test_empty_text_does_not_crash(self):
        """features() with None/empty task_context and artifact → returns valid vector."""
        from overseer.reward import features
        row = self._make_row(task_context=None, artifact=None)
        feat = features(row, embedder=None)
        assert isinstance(feat, list)
        assert len(feat) > 0


# =============================================================================
# train + predict ROUND-TRIP (sklearn only)
# =============================================================================

@pytest.mark.skipif(not ml_available(), reason="sklearn not installed")
class TestTrainPredict:
    """Train and predict round-trip tests using sklearn."""

    def _make_separable_rows(self, n_pass=15, n_fail=15):
        """Create a clearly separable dataset for quick convergence."""
        rows = []
        for i in range(n_pass):
            rows.append({
                "id": f"pass_{i}",
                "task_context": "good context " * 10,
                "artifact": "correct artifact " * 10,
                "label": "pass",
                "verdict": "pass",
                "provenance": "graded",
                "certified": True,
                "reviewer_confidence": 0.95,
                "independent_n": 3,
                "weighted_convergence": 2.5,
            })
        for i in range(n_fail):
            rows.append({
                "id": f"fail_{i}",
                "task_context": "bad context " * 2,
                "artifact": "wrong artifact " * 2,
                "label": "fail",
                "verdict": "fail",
                "provenance": "graded",
                "certified": True,
                "reviewer_confidence": 0.3,
                "independent_n": 0,
                "weighted_convergence": 0.0,
            })
        return rows

    def test_train_returns_expected_keys(self):
        """train_reward_model() returns dict with model, n, feature_dim, train_accuracy."""
        from overseer.reward import train_reward_model
        rows = self._make_separable_rows()
        result = train_reward_model(rows)
        assert "model" in result
        assert isinstance(result["model"], bytes)
        assert result["n"] == 30
        assert isinstance(result["feature_dim"], int) and result["feature_dim"] > 0
        assert 0.0 <= result["train_accuracy"] <= 1.0

    def test_train_predict_round_trip(self):
        """Train on separable data; model predicts correct verdict with confidence in [0,1]."""
        from overseer.reward import train_reward_model, predict

        rows = self._make_separable_rows(n_pass=15, n_fail=15)
        result = train_reward_model(rows)
        model_blob = result["model"]

        pass_row = {
            "task_context": "good context " * 10,
            "artifact": "correct artifact " * 10,
            "label": "pass",
            "provenance": "graded",
            "reviewer_confidence": 0.95,
            "independent_n": 3,
            "weighted_convergence": 2.5,
        }
        fail_row = {
            "task_context": "bad context " * 2,
            "artifact": "wrong artifact " * 2,
            "label": "fail",
            "provenance": "graded",
            "reviewer_confidence": 0.3,
            "independent_n": 0,
            "weighted_convergence": 0.0,
        }

        pred_pass = predict(model_blob, pass_row)
        pred_fail = predict(model_blob, fail_row)

        assert pred_pass["verdict"] == "pass"
        assert 0.0 <= pred_pass["confidence"] <= 1.0

        assert pred_fail["verdict"] == "fail"
        assert 0.0 <= pred_fail["confidence"] <= 1.0

    def test_train_deterministic(self):
        """train_reward_model() with same data produces same accuracy (seeded)."""
        from overseer.reward import train_reward_model
        rows = self._make_separable_rows()
        r1 = train_reward_model(rows)
        r2 = train_reward_model(rows)
        assert r1["train_accuracy"] == pytest.approx(r2["train_accuracy"])
        assert r1["feature_dim"] == r2["feature_dim"]
        assert r1["n"] == r2["n"]

    def test_train_with_embedder(self):
        """train_reward_model() with injected embedder produces larger feature_dim."""
        from overseer.reward import train_reward_model
        rows = self._make_separable_rows()

        embed_dim = 6

        def fake_embedder(texts):
            return [[0.1 * i for i in range(embed_dim)] for _ in texts]

        r_no_embed = train_reward_model(rows, embedder=None)
        r_with_embed = train_reward_model(rows, embedder=fake_embedder)

        assert r_with_embed["feature_dim"] == r_no_embed["feature_dim"] + embed_dim

    def test_high_accuracy_on_separable_data(self):
        """On clearly separable data, train_accuracy should be high (>=0.9)."""
        from overseer.reward import train_reward_model
        rows = self._make_separable_rows(n_pass=20, n_fail=20)
        result = train_reward_model(rows)
        assert result["train_accuracy"] >= 0.9, f"Expected high accuracy, got {result['train_accuracy']}"


# =============================================================================
# Migration 38 + Store round-trip
# =============================================================================

class TestMigration38:
    """Migration 38 creates the reward_model table; store methods work correctly."""

    def test_migration_38_creates_table(self, tmp_path):
        """Opening a fresh DB creates the reward_model table."""
        db = str(tmp_path / "m38.db")
        Store(db)
        cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(reward_model)")}
        expected = {"id", "model_blob", "n", "feature_dim", "train_accuracy", "status", "created_at"}
        assert expected <= cols, f"Missing columns: {expected - cols}"

    def test_migration_38_idempotent(self, tmp_path):
        """Opening the DB twice doesn't duplicate migration 38."""
        db = str(tmp_path / "m38.db")
        Store(db)
        Store(db)
        rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
        versions = [v[0] for v in rows]
        assert versions.count(38) == 1, f"migration 38 applied {versions.count(38)} times"

    def test_add_and_list_reward_models(self, tmp_path):
        """add_reward_model + list_reward_models round-trip."""
        store = Store(str(tmp_path / "m38.db"))
        blob = b"fake_model_bytes"
        store.add_reward_model("m1", blob, n=20, feature_dim=9, train_accuracy=0.95)
        models = store.list_reward_models()
        assert len(models) == 1
        m = models[0]
        assert m["id"] == "m1"
        assert m["model_blob"] == blob
        assert m["n"] == 20
        assert m["feature_dim"] == 9
        assert m["train_accuracy"] == pytest.approx(0.95)
        assert m["status"] == "trained"

    def test_get_active_reward_model_none_when_empty(self, tmp_path):
        """get_active_reward_model() returns None when no promoted model exists."""
        store = Store(str(tmp_path / "m38.db"))
        assert store.get_active_reward_model() is None

    def test_get_active_reward_model_none_when_only_trained(self, tmp_path):
        """get_active_reward_model() returns None when model is trained but not promoted."""
        store = Store(str(tmp_path / "m38.db"))
        store.add_reward_model("m1", b"blob", n=20, feature_dim=9, train_accuracy=0.9,
                               status="trained")
        assert store.get_active_reward_model() is None

    def test_get_active_reward_model_returns_promoted(self, tmp_path):
        """get_active_reward_model() returns the latest promoted model."""
        store = Store(str(tmp_path / "m38.db"))
        store.add_reward_model("m1", b"blob1", n=20, feature_dim=9, train_accuracy=0.9,
                               status="promoted")
        store.add_reward_model("m2", b"blob2", n=25, feature_dim=9, train_accuracy=0.95,
                               status="trained")
        active = store.get_active_reward_model()
        assert active is not None
        assert active["id"] == "m1"
        assert active["status"] == "promoted"

    def test_list_reward_models_ordered_desc(self, tmp_path):
        """list_reward_models() returns rows in descending created_at order."""
        import time
        store = Store(str(tmp_path / "m38.db"))
        store.add_reward_model("m1", b"b1", n=10, feature_dim=9, train_accuracy=0.8)
        time.sleep(0.01)
        store.add_reward_model("m2", b"b2", n=20, feature_dim=9, train_accuracy=0.9)
        models = store.list_reward_models()
        assert len(models) == 2
        assert models[0]["id"] == "m2"  # newest first
        assert models[1]["id"] == "m1"

    def test_migration_from_v37_db(self, tmp_path):
        """Simulated v37 DB (no reward_model) gets migration 38 applied."""
        db = str(tmp_path / "old37.db")
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
        # Mark versions 1-37 as applied
        for v in range(1, 38):
            conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
        conn.commit()
        conn.close()

        Store(db)  # should apply migration 38

        cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(reward_model)")}
        assert "id" in cols
        assert "model_blob" in cols
        applied = {r[0] for r in sqlite3.connect(db).execute("SELECT version FROM schema_migrations")}
        assert 38 in applied


# =============================================================================
# Graceful behavior without ml
# =============================================================================

class TestGracefulNoMl:
    """Graceful degradation when sklearn/numpy are absent (simulated via monkeypatching)."""

    def test_features_structured_only_always_works(self):
        """features() without embedder never needs sklearn — returns valid list."""
        from overseer.reward import features
        row = {
            "task_context": "some text",
            "artifact": "some artifact",
            "reviewer_confidence": 0.8,
            "independent_n": 2,
            "weighted_convergence": 1.0,
            "provenance": "graded",
        }
        feat = features(row, embedder=None)
        assert isinstance(feat, list)
        assert len(feat) == 9  # 3 numeric + 3 one-hot + 3 len stats

    def test_train_reward_graceful_no_sklearn(self, tmp_path, monkeypatch):
        """train-reward without sklearn → {trained: false, reason: 'ml deps not installed'}."""
        db = str(tmp_path / "no_ml.db")
        Store(db)
        # Seed enough gold so the gate would pass
        for _ in range(20):
            _label_add(db, "graded", reviewer_state="pass", human_label="pass")

        import builtins
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name in ("sklearn",):
                raise ImportError(f"Mocked: {name} not installed")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        rc, out = _run(["train-reward", "--db", db])
        assert rc == 0
        data = json.loads(out)
        assert data["trained"] is False
        assert "ml deps" in data["reason"].lower() or "not installed" in data["reason"].lower()
