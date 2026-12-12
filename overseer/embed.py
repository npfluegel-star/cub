"""Embedding infrastructure — lazy, fail-safe, optional [ml] deps.

When sentence-transformers is NOT installed (the default base install), all
functions degrade gracefully:
  - ml_available() → False
  - embed() without an encoder → None
  - cosine() works in pure Python (no numpy required)
  - CLI commands report unavailability and exit 0

To enable real embeddings install the [ml] extra:
    pip install "overseer[ml]"
"""

import json
import math

EMBED_MODEL = "all-MiniLM-L6-v2"

# Module-level cache for the lazy-loaded SentenceTransformer model.
_model_cache: object = None


def ml_available() -> bool:
    """Return True iff numpy + sentence-transformers are importable."""
    try:
        import numpy  # noqa: F401
        import sentence_transformers  # noqa: F401
        return True
    except ImportError:
        return False


def embed(texts: list[str], encoder=None) -> list[list[float]] | None:
    """Embed a list of texts, returning a list of float vectors or None.

    Args:
        texts:   List of strings to embed.  Empty list → [].
        encoder: Optional callable ``texts -> vectors``.  When provided it is
                 used directly (useful for tests and dependency injection).
                 Must return something indexable as vectors[i] → iterable[float].

    Returns:
        list[list[float]] if embeddings were produced, else None (unavailable).
    """
    if not texts:
        return []

    if encoder is not None:
        raw = encoder(texts)
        return [list(map(float, v)) for v in raw]

    if not ml_available():
        return None

    # Lazy-load the SentenceTransformer model (cached at module level).
    global _model_cache
    if _model_cache is None:
        from sentence_transformers import SentenceTransformer  # type: ignore
        _model_cache = SentenceTransformer(EMBED_MODEL)

    raw = _model_cache.encode(texts, convert_to_numpy=True)
    return [list(map(float, v)) for v in raw]


def cosine(a: list[float], b: list[float]) -> float:
    """Pure-Python cosine similarity between two float vectors.

    Null-safe: returns 0.0 for empty or zero-norm inputs.  No numpy needed.
    """
    if not a or not b:
        return 0.0
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def embedding_dim(encoder=None) -> int | None:
    """Return the embedding dimension produced by the current encoder, or None.

    Args:
        encoder: Optional injected encoder callable (for tests).  If provided,
                 probes it with a single dummy text.

    Returns:
        int dimension, or None if ml is unavailable and no encoder is given.
    """
    if encoder is not None:
        probe = embed(["probe"], encoder=encoder)
        if probe:
            return len(probe[0])
        return None

    if not ml_available():
        return None

    probe = embed(["probe"])
    if probe:
        return len(probe[0])
    return None
