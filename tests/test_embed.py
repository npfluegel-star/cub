"""Tests for overseer.embed — run WITHOUT heavy [ml] deps installed.

All real-model assertions are guarded with pytest.mark.skipif(not ml_available()).
Tests that need encoding use a tiny deterministic stub encoder.
"""

import json
import math
import pytest

from overseer.embed import ml_available, embed, cosine, embedding_dim, EMBED_MODEL


# ---------------------------------------------------------------------------
# Stub encoder — deterministic, no deps, fixed output dimension
# ---------------------------------------------------------------------------

_STUB_DIM = 8


def _stub_encoder(texts):
    """Simple hash-based encoder → fixed-dim float vectors (no ML needed)."""
    out = []
    for t in texts:
        h = hash(t) & 0xFFFFFF  # 24-bit positive int
        vec = [(((h >> i) & 0xFF) / 255.0) for i in range(0, _STUB_DIM * 3, 3)]
        out.append(vec[:_STUB_DIM])
    return out


# ---------------------------------------------------------------------------
# cosine — pure Python, no deps
# ---------------------------------------------------------------------------

class TestCosine:
    def test_identical_vectors_returns_one(self):
        v = [1.0, 2.0, 3.0]
        result = cosine(v, v)
        assert abs(result - 1.0) < 1e-9

    def test_orthogonal_vectors_returns_zero(self):
        a = [1.0, 0.0, 0.0]
        b = [0.0, 1.0, 0.0]
        assert cosine(a, b) == 0.0

    def test_null_empty_input_returns_zero(self):
        assert cosine([], []) == 0.0
        assert cosine([], [1.0]) == 0.0
        assert cosine([1.0], []) == 0.0

    def test_zero_norm_vector_returns_zero(self):
        assert cosine([0.0, 0.0], [1.0, 2.0]) == 0.0
        assert cosine([1.0, 2.0], [0.0, 0.0]) == 0.0

    def test_antiparallel_vectors(self):
        a = [1.0, 0.0]
        b = [-1.0, 0.0]
        result = cosine(a, b)
        assert abs(result - (-1.0)) < 1e-9

    def test_mismatched_lengths_returns_zero(self):
        assert cosine([1.0, 2.0], [1.0]) == 0.0


# ---------------------------------------------------------------------------
# ml_available — must not crash; will be False in CI without heavy deps
# ---------------------------------------------------------------------------

class TestMlAvailable:
    def test_returns_bool(self):
        result = ml_available()
        assert isinstance(result, bool)

    def test_no_crash(self):
        # Calling it multiple times is safe
        for _ in range(3):
            ml_available()


# ---------------------------------------------------------------------------
# embed — with stub encoder + fallback paths
# ---------------------------------------------------------------------------

class TestEmbed:
    def test_embed_with_stub_encoder_returns_vectors(self):
        texts = ["hello", "world"]
        result = embed(texts, encoder=_stub_encoder)
        assert result is not None
        assert len(result) == 2
        assert all(isinstance(v, list) for v in result)
        assert all(len(v) == _STUB_DIM for v in result)
        assert all(isinstance(x, float) for x in result[0])

    def test_embed_empty_returns_empty_list(self):
        result = embed([], encoder=_stub_encoder)
        assert result == []

    def test_embed_empty_without_encoder(self):
        # Empty input → [] regardless of ml availability
        result = embed([])
        assert result == []

    def test_embed_without_encoder_when_ml_unavailable_returns_none(self):
        if ml_available():
            pytest.skip("ml deps ARE installed; fallback path not applicable here")
        result = embed(["some text"])
        assert result is None

    def test_embed_stub_deterministic(self):
        texts = ["determinism test"]
        r1 = embed(texts, encoder=_stub_encoder)
        r2 = embed(texts, encoder=_stub_encoder)
        assert r1 == r2

    def test_embed_each_text_independent(self):
        r_a = embed(["alpha"], encoder=_stub_encoder)
        r_b = embed(["beta"], encoder=_stub_encoder)
        r_ab = embed(["alpha", "beta"], encoder=_stub_encoder)
        # Batching should produce the same individual vectors
        assert r_a[0] == r_ab[0]
        assert r_b[0] == r_ab[1]

    @pytest.mark.skipif(not ml_available(), reason="ml deps not installed")
    def test_embed_real_model_returns_vectors(self):
        result = embed(["hello world"])
        assert result is not None
        assert len(result) == 1
        assert len(result[0]) > 0


# ---------------------------------------------------------------------------
# embedding_dim
# ---------------------------------------------------------------------------

class TestEmbeddingDim:
    def test_with_stub_encoder_returns_correct_dim(self):
        dim = embedding_dim(encoder=_stub_encoder)
        assert dim == _STUB_DIM

    def test_without_encoder_when_ml_unavailable_returns_none(self):
        if ml_available():
            pytest.skip("ml deps ARE installed; fallback path not applicable here")
        result = embedding_dim()
        assert result is None

    @pytest.mark.skipif(not ml_available(), reason="ml deps not installed")
    def test_real_model_dim_positive(self):
        dim = embedding_dim()
        assert isinstance(dim, int)
        assert dim > 0


# ---------------------------------------------------------------------------
# EMBED_MODEL constant
# ---------------------------------------------------------------------------

def test_embed_model_constant():
    assert EMBED_MODEL == "all-MiniLM-L6-v2"


# ---------------------------------------------------------------------------
# Migration v37 + embedding_cache round-trip
# ---------------------------------------------------------------------------

class TestEmbeddingCache:
    def test_cache_and_get_round_trip(self, tmp_path):
        from overseer.store import Store
        s = Store(str(tmp_path / "ec.db"))
        vec = [0.1, 0.2, 0.3]
        s.cache_embedding("runs", "run-1", "all-MiniLM-L6-v2", vec)
        result = s.get_cached_embedding("runs", "run-1", "all-MiniLM-L6-v2")
        assert result == vec

    def test_get_on_miss_returns_none(self, tmp_path):
        from overseer.store import Store
        s = Store(str(tmp_path / "ec2.db"))
        result = s.get_cached_embedding("runs", "no-such-id", "model")
        assert result is None

    def test_list_cached_embeddings(self, tmp_path):
        from overseer.store import Store
        s = Store(str(tmp_path / "ec3.db"))
        s.cache_embedding("errors", "e1", "model-x", [1.0, 2.0])
        s.cache_embedding("errors", "e2", "model-x", [3.0, 4.0])
        s.cache_embedding("errors", "e1", "model-y", [5.0, 6.0])  # different model
        rows = s.list_cached_embeddings("errors", "model-x")
        assert len(rows) == 2
        ids = {r[0] for r in rows}
        assert ids == {"e1", "e2"}

    def test_list_empty_source(self, tmp_path):
        from overseer.store import Store
        s = Store(str(tmp_path / "ec4.db"))
        rows = s.list_cached_embeddings("nonexistent", "model")
        assert rows == []

    def test_upsert_replaces_existing(self, tmp_path):
        from overseer.store import Store
        s = Store(str(tmp_path / "ec5.db"))
        s.cache_embedding("src", "id1", "m", [1.0])
        s.cache_embedding("src", "id1", "m", [2.0])  # replace
        result = s.get_cached_embedding("src", "id1", "m")
        assert result == [2.0]

    def test_count_cached_embeddings(self, tmp_path):
        from overseer.store import Store
        s = Store(str(tmp_path / "ec6.db"))
        assert s.count_cached_embeddings() == 0
        s.cache_embedding("x", "1", "m", [0.5])
        s.cache_embedding("x", "2", "m", [0.6])
        assert s.count_cached_embeddings() == 2

    def test_migration_37_creates_table(self, tmp_path):
        import sqlite3
        from overseer.store import Store
        db = str(tmp_path / "m37.db")
        Store(db)
        tables = {r[0] for r in sqlite3.connect(db).execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "embedding_cache" in tables

        cols = {r[1] for r in sqlite3.connect(db).execute(
            "PRAGMA table_info(embedding_cache)")}
        assert {"source", "source_id", "model_id", "vector", "created_at"} <= cols

    def test_migration_37_idempotent(self, tmp_path):
        import sqlite3
        from overseer.store import Store
        db = str(tmp_path / "m37idem.db")
        Store(db)
        Store(db)
        rows = sqlite3.connect(db).execute(
            "SELECT version FROM schema_migrations").fetchall()
        versions = [v[0] for v in rows]
        assert 37 in versions
        assert sorted(versions) == sorted(set(versions))


# ---------------------------------------------------------------------------
# CLI: embed-status + embed --text
# ---------------------------------------------------------------------------

class TestEmbedCli:
    def _run(self, argv, tmp_path=None):
        """Run main() with argv; capture stdout; return parsed JSON."""
        import io
        import contextlib
        from overseer.cli import main

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(argv)
        output = buf.getvalue().strip()
        return rc, output

    def test_embed_status_returns_expected_keys(self, tmp_path):
        db = str(tmp_path / "cli.db")
        rc, out = self._run(["embed-status", "--db", db], tmp_path)
        assert rc == 0
        data = json.loads(out)
        assert "ml_available" in data
        assert "model" in data
        assert "cached_count" in data
        assert isinstance(data["ml_available"], bool)
        assert isinstance(data["cached_count"], int)
        assert data["cached_count"] == 0

    def test_embed_status_cached_count_reflects_stored(self, tmp_path):
        from overseer.store import Store
        db = str(tmp_path / "cli2.db")
        s = Store(db)
        s.cache_embedding("test", "t1", "all-MiniLM-L6-v2", [0.1, 0.2])
        rc, out = self._run(["embed-status", "--db", db], tmp_path)
        assert rc == 0
        data = json.loads(out)
        assert data["cached_count"] == 1

    def test_embed_text_when_ml_unavailable_exits_zero(self, tmp_path):
        if ml_available():
            pytest.skip("ml deps ARE installed; fallback path not applicable here")
        db = str(tmp_path / "cli3.db")
        rc, out = self._run(["embed", "--db", db, "--text", "hello"])
        assert rc == 0
        data = json.loads(out)
        assert data["available"] is False
        assert "message" in data
        assert data["dim"] is None
        assert data["vector"] is None

    def test_embed_text_no_db_never_crashes(self):
        """cub embed --text without --db must exit 0 and return valid JSON, never crash."""
        rc, out = self._run(["embed", "--text", "hello"])
        assert rc == 0
        data = json.loads(out)
        # Must always have these keys regardless of ml availability
        assert "available" in data
        assert isinstance(data["available"], bool)
        assert "message" in data or data["available"] is True
        assert "dim" in data
        assert "vector" in data

    @pytest.mark.skipif(not ml_available(), reason="ml deps not installed")
    def test_embed_text_when_ml_available(self, tmp_path):
        db = str(tmp_path / "cli4.db")
        rc, out = self._run(["embed", "--db", db, "--text", "hello world"])
        assert rc == 0
        data = json.loads(out)
        assert data["available"] is True
        assert isinstance(data["dim"], int) and data["dim"] > 0
        assert isinstance(data["vector"], list)
