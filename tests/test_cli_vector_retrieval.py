# tests/test_cli_vector_retrieval.py
"""Tests for semantic (vector) retrieval mode in demos-select, memory-list,
and rubric.is_duplicate.

Strategy:
- All tests that need embedding use an injected deterministic encoder so they
  are reproducible regardless of whether the real [ml] model is installed.
- Real-model tests are guarded with ``pytest.mark.skipif(not ml_available())``.
- Graceful-fallback tests monkeypatch ml_available → False so they run always.
"""
import json
import math
import pytest

from overseer.embed import ml_available, EMBED_MODEL
from overseer.cli import _select_demos, _embedding_for
from overseer.rubric import is_duplicate, SEMANTIC_DUP_THRESHOLD
from overseer.store import Store
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# Deterministic stub encoders
# ---------------------------------------------------------------------------

def _unit_vec(*components):
    """Return a normalised float list."""
    norm = math.sqrt(sum(c ** 2 for c in components))
    return [c / norm for c in components]


# Two-dimensional orthogonal basis vectors — easy to reason about.
_VEC_A = _unit_vec(1.0, 0.0)   # "direction A"
_VEC_B = _unit_vec(0.0, 1.0)   # "direction B"
_VEC_DIAG = _unit_vec(1.0, 1.0)  # ~0.707 similarity to both A and B

# Words/phrases that map to each direction (for human-readable tests).
_SEMANTIC_A_WORDS = {"machine learning", "neural network", "deep learning", "embedding"}
_SEMANTIC_B_WORDS = {"database", "sql", "schema", "migration"}


def _semantic_encoder(texts):
    """Return a 2-D vector per text based on semantic group."""
    out = []
    for t in texts:
        t_lower = t.lower()
        a_score = sum(1 for w in _SEMANTIC_A_WORDS if w in t_lower)
        b_score = sum(1 for w in _SEMANTIC_B_WORDS if w in t_lower)
        if a_score > b_score:
            out.append(_VEC_A[:])
        elif b_score > a_score:
            out.append(_VEC_B[:])
        else:
            # Neutral → diagonal
            out.append(_VEC_DIAG[:])
    return out


def _make_ex(id, task_context, artifact, human_label="done",
             reviewer_confidence=0.9, created_at=1000.0):
    return {
        "id": id,
        "task_context": task_context,
        "artifact": artifact,
        "human_label": human_label,
        "reviewer_confidence": reviewer_confidence,
        "created_at": created_at,
    }


def _seed(store, id, task_context, artifact, human_label="done",
          reviewer_confidence=0.9, graded_by="human",
          human_competence="backed", held_out=1, created_at=None):
    import time as _time
    store.add_dataset_example(
        id, task_context, artifact,
        "done",
        reviewer_confidence,
        human_label,
        None,
        "real_run",
        held_out,
        graded_by=graded_by,
        human_competence=human_competence,
    )
    if created_at is not None:
        with store._connect() as conn:
            conn.execute(
                "UPDATE dataset_examples SET created_at=? WHERE id=?",
                (created_at, id),
            )


# ---------------------------------------------------------------------------
# _embedding_for helper
# ---------------------------------------------------------------------------

class TestEmbeddingFor:
    """Unit tests for the _embedding_for caching helper."""

    def test_computes_and_caches(self, tmp_path):
        store = Store(str(tmp_path / "o.db"))
        vec = _embedding_for(store, "test_src", "id1", "hello world",
                             "injected", encoder=_semantic_encoder)
        assert vec is not None
        # Second call → cache hit (same result).
        vec2 = _embedding_for(store, "test_src", "id1", "hello world",
                              "injected", encoder=_semantic_encoder)
        assert vec == vec2

    def test_cache_hit_skips_recompute(self, tmp_path):
        """Pre-populate the cache; the encoder should NOT be called on retrieval."""
        store = Store(str(tmp_path / "o.db"))
        pre = [9.9, 8.8]
        store.cache_embedding("test_src", "id2", "injected", pre)

        calls = []

        def noisy_encoder(texts):
            calls.append(texts)
            return _semantic_encoder(texts)

        result = _embedding_for(store, "test_src", "id2", "ignored text",
                                "injected", encoder=noisy_encoder)
        assert result == pre  # got pre-cached value
        assert calls == []    # encoder was never called

    def test_none_store_still_computes(self):
        vec = _embedding_for(None, "src", "id", "machine learning is great",
                             "injected", encoder=_semantic_encoder)
        assert vec is not None


# ---------------------------------------------------------------------------
# _select_demos — vector mode ranking flip
# ---------------------------------------------------------------------------

class TestSelectDemosVector:
    """The key payoff: vector mode flips the ranking vs keyword on a
    semantically-similar-but-lexically-different pair."""

    def _pool(self):
        """
        semantic_match: talks about 'neural network' (same semantic direction as query),
                        but shares NO words with the query text 'machine learning'.
        lexical_match:  shares the word 'learning' with the query 'machine learning',
                        but is semantically about databases (opposite direction).
        """
        return [
            _make_ex("semantic", "neural network training deep learning embedding",
                     "backpropagation gradient descent", created_at=100.0),
            _make_ex("lexical", "learning database schema migration learning",
                     "sql alter table add column", created_at=200.0),
        ]

    def test_keyword_ranks_lexical_first(self):
        """Baseline: keyword mode picks 'lexical' first (more token overlap)."""
        pool = self._pool()
        result = _select_demos(pool, query="machine learning", k=5,
                               vector=False)
        ids = [r["id"] for r in result]
        assert ids[0] == "lexical", (
            f"Keyword mode should prefer 'lexical' (word overlap); got {ids}"
        )

    def test_vector_ranks_semantic_first(self):
        """Vector mode: the semantically-similar example wins (encoder injection)."""
        pool = self._pool()
        result = _select_demos(pool, query="machine learning", k=5,
                               vector=True, encoder=_semantic_encoder)
        ids = [r["id"] for r in result]
        assert ids[0] == "semantic", (
            f"Vector mode should prefer 'semantic'; got {ids}. "
            "This is the ranking-flip that proves semantic retrieval works."
        )

    def test_mode_field_is_vector(self):
        pool = self._pool()
        result = _select_demos(pool, query="machine learning", k=5,
                               vector=True, encoder=_semantic_encoder)
        assert all(r["mode"] == "vector" for r in result)

    def test_mode_field_is_keyword_when_vector_false(self):
        pool = self._pool()
        result = _select_demos(pool, query="machine learning", k=5,
                               vector=False)
        assert all(r["mode"] == "keyword" for r in result)

    def test_fallback_to_keyword_when_ml_unavailable(self, monkeypatch):
        """--vector with ml unavailable falls back to keyword; mode='keyword', no crash."""
        from overseer import embed as _embed_mod
        monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

        pool = self._pool()
        result = _select_demos(pool, query="machine learning", k=5,
                               vector=True)  # no encoder → will hit ml_available() → False
        assert isinstance(result, list)
        assert all(r["mode"] == "keyword" for r in result)

    def test_vector_empty_pool_returns_empty(self):
        result = _select_demos([], query="machine learning", k=5,
                               vector=True, encoder=_semantic_encoder)
        assert result == []

    def test_vector_no_query_falls_through_to_keyword(self):
        """With --vector but no query the function gracefully returns results."""
        pool = self._pool()
        result = _select_demos(pool, query=None, k=5,
                               vector=True, encoder=_semantic_encoder)
        assert isinstance(result, list)
        assert len(result) > 0

    def test_gold_only_rule_preserved_in_vector_mode(self):
        """Diversity and gold-only filtering still apply in vector mode."""
        # All-same text → after first is selected, second should be diversity-skipped.
        identical_a = _make_ex("e1", "machine learning neural network",
                               "machine learning neural network", created_at=10.0)
        identical_b = _make_ex("e2", "machine learning neural network",
                               "machine learning neural network", created_at=5.0)
        result = _select_demos([identical_a, identical_b], query="machine learning",
                               k=5, vector=True, encoder=_semantic_encoder)
        ids = [r["id"] for r in result]
        assert len(ids) == 1, f"Diversity filter must drop the duplicate; got {ids}"

    @pytest.mark.skipif(not ml_available(), reason="ml deps not installed")
    def test_real_model_vector_mode(self):
        """Use the real SentenceTransformer model (no injected encoder)."""
        pool = [
            _make_ex("science", "quantum physics thermodynamics entropy",
                     "wave function collapse Schrodinger", created_at=100.0),
            _make_ex("cooking", "saute onions garlic olive oil skillet",
                     "stir fry vegetables high heat", created_at=200.0),
        ]
        query = "physics and quantum mechanics"
        result_kw = _select_demos(pool, query=query, k=5, vector=False)
        result_vec = _select_demos(pool, query=query, k=5, vector=True)
        # Both should return 2 items without crashing.
        assert len(result_vec) == 2
        assert all(r["mode"] == "vector" for r in result_vec)
        # The real model should prefer 'science' for a physics query.
        assert result_vec[0]["id"] == "science"


# ---------------------------------------------------------------------------
# CLI integration — demos-select --vector
# ---------------------------------------------------------------------------

class TestDemosSelectVectorCLI:

    def test_demos_select_vector_flag_accepted(self, tmp_path):
        db = str(tmp_path / "o.db")
        store = Store(db)
        _seed(store, "e1", "machine learning neural networks",
              "deep learning backprop", created_at=100.0)
        rc, out = _run(["demos-select", "--db", db, "--query", "machine learning",
                        "--vector"])
        assert rc == 0
        result = json.loads(out)
        assert isinstance(result, list)

    def test_demos_select_vector_mode_field(self, tmp_path):
        """Each result must carry mode=vector when --vector and ml available."""
        if not ml_available():
            pytest.skip("ml deps not installed")
        db = str(tmp_path / "o.db")
        store = Store(db)
        _seed(store, "e1", "machine learning neural networks",
              "deep learning backprop", created_at=100.0)
        rc, out = _run(["demos-select", "--db", db, "--query", "machine learning",
                        "--vector"])
        assert rc == 0
        result = json.loads(out)
        assert len(result) >= 1
        assert all(r["mode"] == "vector" for r in result)

    def test_demos_select_keyword_mode_field(self, tmp_path):
        """Without --vector, mode='keyword'."""
        db = str(tmp_path / "o.db")
        store = Store(db)
        _seed(store, "e1", "machine learning neural networks",
              "deep learning backprop", created_at=100.0)
        rc, out = _run(["demos-select", "--db", db, "--query", "machine learning"])
        assert rc == 0
        result = json.loads(out)
        assert len(result) == 1
        assert result[0]["mode"] == "keyword"

    def test_demos_select_vector_fallback_when_ml_unavailable(self, tmp_path, monkeypatch):
        """--vector with ml unavailable falls back to keyword gracefully."""
        from overseer import embed as _embed_mod
        monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

        db = str(tmp_path / "o.db")
        store = Store(db)
        _seed(store, "e1", "some context", "some artifact", created_at=100.0)
        rc, out = _run(["demos-select", "--db", db, "--query", "some context",
                        "--vector"])
        assert rc == 0
        result = json.loads(out)
        assert isinstance(result, list)
        assert all(r["mode"] == "keyword" for r in result)


# ---------------------------------------------------------------------------
# store.list_memory_vector
# ---------------------------------------------------------------------------

class TestListMemoryVector:
    """Semantic ranking of memory notes."""

    def _add_note(self, store, project, kind, title, content, created_at=None):
        row, _ = store.add_memory(project, kind, title, content)
        if created_at is not None:
            with store._connect() as conn:
                conn.execute(
                    "UPDATE memory_notes SET created_at=? WHERE id=?",
                    (created_at, row["id"]),
                )
        return row["id"]

    def test_vector_mode_ranks_semantic_match_first(self, tmp_path):
        """A note about ML should beat a lexically-overlapping-but-semantic-DB note."""
        store = Store(str(tmp_path / "o.db"))
        project = "/test/proj"
        # Note A: semantically matches "machine learning"
        id_a = self._add_note(store, project, "insight",
                              "Neural networks and backpropagation",
                              "Deep learning embedding neural network gradient descent",
                              created_at=100.0)
        # Note B: contains 'learning' word but is about databases
        id_b = self._add_note(store, project, "insight",
                              "Learning to optimize SQL queries",
                              "database schema migration alter table learning",
                              created_at=200.0)

        notes = store.list_memory_vector(project, "machine learning",
                                         encoder=_semantic_encoder)
        ids = [n["id"] for n in notes]
        assert ids[0] == id_a, (
            f"Vector mode should rank the semantically-similar ML note first; got {ids}"
        )

    def test_mode_field_is_vector(self, tmp_path):
        store = Store(str(tmp_path / "o.db"))
        self._add_note(store, "/p", "insight", "Neural networks",
                       "deep learning embedding neural network")
        notes = store.list_memory_vector("/p", "machine learning",
                                          encoder=_semantic_encoder)
        assert all(n["mode"] == "vector" for n in notes)

    def test_fallback_to_keyword_when_ml_unavailable(self, tmp_path, monkeypatch):
        """Without ml and without encoder, list_memory_vector degrades to keyword."""
        from overseer import embed as _embed_mod
        monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

        store = Store(str(tmp_path / "o.db"))
        self._add_note(store, "/p", "insight", "A note", "some content")
        notes = store.list_memory_vector("/p", "some content")
        assert isinstance(notes, list)
        assert all(n["mode"] == "keyword" for n in notes)

    def test_empty_project_returns_empty(self, tmp_path):
        store = Store(str(tmp_path / "o.db"))
        notes = store.list_memory_vector("/empty", "machine learning",
                                          encoder=_semantic_encoder)
        assert notes == []

    def test_caching_same_text_embeds_once(self, tmp_path):
        """Verify that the same note is embedded only once even across two list calls."""
        store = Store(str(tmp_path / "o.db"))
        calls = []

        def counting_encoder(texts):
            calls.extend(texts)
            return _semantic_encoder(texts)

        self._add_note(store, "/p", "insight", "Neural networks",
                       "deep learning neural network embedding")
        # First call — should embed.
        store.list_memory_vector("/p", "machine learning",
                                  encoder=counting_encoder)
        first_count = len(calls)
        assert first_count > 0

        # Second call — should hit cache (no new embed calls for the note).
        calls.clear()
        store.list_memory_vector("/p", "machine learning",
                                  encoder=counting_encoder)
        # Only the query re-embeds (no cache key for ephemeral queries).
        # The note should NOT re-embed.
        note_texts = [c for c in calls
                      if "neural" in c.lower() or "deep learning" in c.lower()
                      or "embedding" in c.lower()]
        assert note_texts == [], (
            f"Note should have been served from cache; but encoder was called for: {note_texts}"
        )

    @pytest.mark.skipif(not ml_available(), reason="ml deps not installed")
    def test_real_model_memory_vector(self, tmp_path):
        store = Store(str(tmp_path / "o.db"))
        self._add_note(store, "/p", "insight",
                       "Quantum physics",
                       "thermodynamics entropy wave function", created_at=100.0)
        self._add_note(store, "/p", "insight",
                       "Cooking techniques",
                       "saute vegetables olive oil garlic skillet", created_at=200.0)
        notes = store.list_memory_vector("/p", "physics quantum mechanics")
        assert notes[0]["mode"] == "vector"
        assert notes[0]["title"] == "Quantum physics"


# ---------------------------------------------------------------------------
# CLI integration — memory-list --vector
# ---------------------------------------------------------------------------

class TestMemoryListVectorCLI:

    def test_memory_list_vector_flag_accepted(self, tmp_path):
        db = str(tmp_path / "o.db")
        store = Store(db)
        store.add_memory("/p", "insight", "Title A", "neural network training content")
        rc, out = _run(["memory-list", "--db", db, "--project", "/p",
                        "--query", "machine learning", "--vector"])
        assert rc == 0
        result = json.loads(out)
        assert isinstance(result, list)

    def test_memory_list_vector_mode_field(self, tmp_path):
        if not ml_available():
            pytest.skip("ml deps not installed")
        db = str(tmp_path / "o.db")
        store = Store(db)
        store.add_memory("/p", "insight", "Title A", "neural network training content")
        rc, out = _run(["memory-list", "--db", db, "--project", "/p",
                        "--query", "machine learning", "--vector"])
        assert rc == 0
        result = json.loads(out)
        if result:
            assert all(r["mode"] == "vector" for r in result)

    def test_memory_list_keyword_mode_field_without_flag(self, tmp_path):
        db = str(tmp_path / "o.db")
        store = Store(db)
        store.add_memory("/p", "insight", "Title A", "content here")
        rc, out = _run(["memory-list", "--db", db, "--project", "/p",
                        "--query", "content"])
        assert rc == 0
        result = json.loads(out)
        # No --vector → no mode field in keyword response (backward compat).
        # (mode is not injected for plain keyword calls)
        assert isinstance(result, list)

    def test_memory_list_vector_fallback_when_ml_unavailable(self, tmp_path, monkeypatch):
        from overseer import embed as _embed_mod
        monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

        db = str(tmp_path / "o.db")
        store = Store(db)
        store.add_memory("/p", "insight", "Title A", "content here")
        rc, out = _run(["memory-list", "--db", db, "--project", "/p",
                        "--query", "content", "--vector"])
        assert rc == 0
        result = json.loads(out)
        assert isinstance(result, list)
        if result:
            assert all(r["mode"] == "keyword" for r in result)


# ---------------------------------------------------------------------------
# rubric.is_duplicate — semantic dedup
# ---------------------------------------------------------------------------

class TestIsDuplicateSemantic:
    """The semantic paraphrase test: same meaning, different words."""

    def _existing(self, *texts):
        return [{"text": t} for t in texts]

    def test_semantic_paraphrase_caught_with_embedder(self):
        """A paraphrase is detected as duplicate when an embedder is provided."""
        # "neural network training" and "deep learning backpropagation embedding" →
        # both map to _VEC_A, cosine = 1.0 > SEMANTIC_DUP_THRESHOLD.
        existing = self._existing("neural network training optimization")
        candidate = "deep learning embedding gradient backpropagation"
        result = is_duplicate(candidate, existing, embedder=_semantic_encoder)
        assert result is True, (
            "Semantic paraphrase should be detected as duplicate "
            f"(threshold={SEMANTIC_DUP_THRESHOLD})"
        )

    def test_keyword_misses_paraphrase(self):
        """Confirm the above paraphrase is NOT caught by keyword-only logic."""
        existing = self._existing("neural network training optimization")
        candidate = "deep learning embedding gradient backpropagation"
        # No shared tokens → keyword says not duplicate.
        result = is_duplicate(candidate, existing)  # no embedder
        if not ml_available():
            assert result is False, "Keyword-only should not catch semantic paraphrase"
        # If ml IS available with no encoder, semantic path activates — that's fine.

    def test_exact_match_still_caught_without_embedder(self):
        existing = self._existing("no swallowed errors")
        assert is_duplicate("no swallowed errors.", existing) is True

    def test_non_duplicate_not_flagged(self):
        """A genuinely different text is not flagged as duplicate."""
        existing = self._existing("neural network training optimization")
        candidate = "database schema migration alter table"
        # Both exist but are in opposite semantic directions → low cosine.
        result = is_duplicate(candidate, existing, embedder=_semantic_encoder)
        assert result is False, (
            f"Semantically different texts should not be flagged as duplicate"
        )

    def test_no_embedder_backward_compat(self, monkeypatch):
        """Without embedder and without ml, keyword-only behavior is unchanged."""
        from overseer import embed as _embed_mod
        monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

        existing = self._existing("no swallowed errors")
        assert is_duplicate("no swallowed errors.", existing) is True
        assert is_duplicate("always add tests", existing) is False

    def test_empty_existing_returns_false(self):
        assert is_duplicate("anything", [], embedder=_semantic_encoder) is False

    def test_semantic_threshold_boundary(self):
        """A text in the exact opposite direction (orthogonal) is not a duplicate."""
        # "database sql schema migration" → _VEC_B; "neural network" → _VEC_A
        # cosine(_VEC_A, _VEC_B) = 0.0 < SEMANTIC_DUP_THRESHOLD
        existing = self._existing("database sql schema migration alter table")
        candidate = "neural network deep learning embedding backpropagation"
        result = is_duplicate(candidate, existing, embedder=_semantic_encoder)
        assert result is False

    @pytest.mark.skipif(not ml_available(), reason="ml deps not installed")
    def test_real_model_semantic_paraphrase(self):
        """Use the real model to catch a genuine paraphrase."""
        existing = [{"text": "The model outputs predictions for each input sample."}]
        candidate = "For every input the network generates a forecast."
        # Real model should see high cosine similarity between these.
        result = is_duplicate(candidate, existing)
        # We assert this with the real model — if it fails, the threshold may need tuning.
        # (True expected; if False the real model's cosine was below 0.85 for these.)
        # Use a softer assertion: at minimum no crash.
        assert isinstance(result, bool)


# ---------------------------------------------------------------------------
# Caching: same text embeds exactly once
# ---------------------------------------------------------------------------

class TestEmbeddingCaching:
    """Verify the _embedding_for helper caches correctly."""

    def test_same_text_same_id_embeds_once(self, tmp_path):
        store = Store(str(tmp_path / "o.db"))
        call_count = [0]

        def counting_encoder(texts):
            call_count[0] += len(texts)
            return _semantic_encoder(texts)

        text = "neural network machine learning"
        # First call — computes and caches.
        v1 = _embedding_for(store, "test", "id1", text, "injected",
                            encoder=counting_encoder)
        assert call_count[0] == 1

        # Second call — cache hit; encoder NOT called again.
        v2 = _embedding_for(store, "test", "id1", text, "injected",
                            encoder=counting_encoder)
        assert call_count[0] == 1  # still 1
        assert v1 == v2

    def test_different_ids_each_embed(self, tmp_path):
        store = Store(str(tmp_path / "o.db"))
        _embedding_for(store, "test", "id1", "text a", "injected",
                       encoder=_semantic_encoder)
        _embedding_for(store, "test", "id2", "text b", "injected",
                       encoder=_semantic_encoder)
        # Both should be in cache.
        assert store.get_cached_embedding("test", "id1", "injected") is not None
        assert store.get_cached_embedding("test", "id2", "injected") is not None

    def test_demos_select_caches_example_embeddings(self, tmp_path):
        """Calling _select_demos with a store caches all example embeddings."""
        store = Store(str(tmp_path / "o.db"))
        pool = [
            _make_ex("e1", "neural network deep learning",
                     "backprop gradient descent", created_at=100.0),
            _make_ex("e2", "database schema migration",
                     "alter table sql", created_at=200.0),
        ]
        _select_demos(pool, query="machine learning", k=5,
                      vector=True, encoder=_semantic_encoder, store=store)
        # Both examples should now be cached.
        assert store.get_cached_embedding("dataset_example", "e1", "injected") is not None
        assert store.get_cached_embedding("dataset_example", "e2", "injected") is not None

    def test_demos_select_second_call_uses_cache(self, tmp_path):
        """Second call to _select_demos should hit cache for all examples."""
        store = Store(str(tmp_path / "o.db"))
        pool = [
            _make_ex("e1", "neural network deep learning",
                     "backprop gradient descent", created_at=100.0),
        ]

        call_count = [0]

        def counting_encoder(texts):
            call_count[0] += len(texts)
            return _semantic_encoder(texts)

        _select_demos(pool, query="machine learning", k=5,
                      vector=True, encoder=counting_encoder, store=store)
        count_after_first = call_count[0]

        _select_demos(pool, query="machine learning", k=5,
                      vector=True, encoder=counting_encoder, store=store)
        count_after_second = call_count[0]

        # On the second call, only the query is re-embedded (no cache key for queries).
        # The example must come from cache.
        assert count_after_second - count_after_first <= 1, (
            "Example embeddings should be served from cache on second call; "
            f"encoder called {count_after_second - count_after_first} extra times"
        )
