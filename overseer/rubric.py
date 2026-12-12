import re

DOMAINS = ["bad-guardrail", "stop-gate", "quality-tier"]

# Cosine threshold above which a candidate is considered a semantic duplicate.
SEMANTIC_DUP_THRESHOLD = 0.85


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower().rstrip(".!,; ")


def is_duplicate(text: str, existing: list[dict], embedder=None) -> bool:
    """Return True if *text* is a duplicate of any entry in *existing*.

    Duplicate detection rules (applied in order):
    1. Exact-normalised-text match (always checked; no ML required).
    2. Semantic similarity: if *embedder* is provided (or ``ml_available()``
       returns True and no embedder is passed), embed *text* against each
       existing entry and flag as duplicate when cosine > SEMANTIC_DUP_THRESHOLD.

    The ``embedder`` argument follows the same contract as the ``encoder``
    parameter in ``overseer.embed.embed``: a callable ``texts -> vectors``.
    Pass ``None`` (default) to use the real SentenceTransformer model when
    ``[ml]`` is installed, or to stay keyword-only when it is not.

    Where ``/cub-learn`` calls this:
        When distilling a new principle from feedback, pass
        ``embedder=None`` to enable semantic dedup automatically whenever
        the [ml] extra is present.  To override for tests, inject a
        deterministic encoder callable.
    """
    # 1. Exact (normalised) match — always available.
    norm = normalize(text)
    if any(normalize(p["text"]) == norm for p in existing):
        return True

    if not existing:
        return False

    # 2. Semantic similarity via embeddings.
    from .embed import ml_available, embed, cosine as _cosine

    use_semantic = embedder is not None or ml_available()
    if not use_semantic:
        return False

    # Embed the candidate text.
    cand_vecs = embed([text], encoder=embedder)
    if not cand_vecs:
        return False
    cand_vec = cand_vecs[0]

    # Embed all existing texts and check cosine.
    existing_texts = [p["text"] for p in existing]
    ex_vecs = embed(existing_texts, encoder=embedder)
    if not ex_vecs:
        return False

    return any(_cosine(cand_vec, ev) > SEMANTIC_DUP_THRESHOLD for ev in ex_vecs)


def format_principles(principles: list[dict]) -> str:
    if not principles:
        return ""
    lines = ["LEARNED PRINCIPLES (apply these; cite the [id]s you used):"]
    for domain in DOMAINS:
        group = [p for p in principles if p["domain"] == domain]
        if not group:
            continue
        lines.append(f"\n[{domain}]")
        lines.extend(f"- [{p['id']}] {p['text']}" for p in group)
    return "\n".join(lines)
