"""Tests for `cub error-clusters` subcommand and build_briefing weakness_clusters."""
import io
import json
import contextlib
import math
import pytest
from overseer import cli
from overseer.store import Store
from overseer.embed import ml_available

# ---------------------------------------------------------------------------
# sklearn availability — used as a skipif guard on tests that need KMeans.
# Tests marked with @_needs_sklearn are skipped when sklearn is not installed
# (i.e. the [ml] extra is absent).  Graceful-degradation tests must NOT carry
# this mark so that they run and pass in BOTH configs.
# ---------------------------------------------------------------------------
try:
    import sklearn  # noqa: F401
    _sklearn_present = True
except ImportError:
    _sklearn_present = False

_needs_sklearn = pytest.mark.skipif(
    not _sklearn_present,
    reason="requires sklearn ([ml] extra) for KMeans clustering",
)


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


# ── Deterministic injected encoder helpers ────────────────────────────────────

def _make_two_family_encoder(dim: int = 8):
    """Return a callable encoder that maps texts to two semantic families.

    "off-by-one" / "boundary" / "index" texts → cluster A (positive direction)
    "null" / "missing" / "none-check" texts   → cluster B (negative direction)
    Others → a neutral vector near origin.

    The encoder is injected so tests run without real ML deps.
    """
    import math as _math

    def _unit(v):
        norm = _math.sqrt(sum(x * x for x in v))
        if norm == 0.0:
            return v
        return [x / norm for x in v]

    def encoder(texts):
        vecs = []
        for text in texts:
            t = text.lower()
            if any(kw in t for kw in ("off-by-one", "boundary", "index", "fencepost", "loop end")):
                # Family A: strong positive first component
                raw = [1.0] + [0.1 * ((i % 3) - 1) for i in range(dim - 1)]
            elif any(kw in t for kw in ("null", "missing", "none", "null check", "null pointer")):
                # Family B: strong negative first component
                raw = [-1.0] + [0.1 * ((i % 3) - 1) for i in range(dim - 1)]
            else:
                # Neutral
                raw = [0.0] * dim
                raw[1] = 0.5
            vecs.append(_unit(raw))
        return vecs

    return encoder


def _seed_two_family_failures(store):
    """Seed DB with two distinct semantic failure families:

    Family A: off-by-one / boundary errors (3 escalated jobs)
    Family B: missing null check errors (3 crosscheck disagreements)
    """
    # Family A: escalated jobs with boundary-related goals
    store.create_job("j-obo-1", "/b.yaml", "off-by-one error in loop boundary condition",
                     "/wt/1", "br/1", "sha1", 5)
    store.update_job_status("j-obo-1", "escalated")

    store.create_job("j-obo-2", "/b.yaml", "index boundary check fails at fencepost case",
                     "/wt/2", "br/2", "sha2", 5)
    store.update_job_status("j-obo-2", "escalated")

    store.create_job("j-obo-3", "/b.yaml", "loop end boundary off-by-one regression",
                     "/wt/3", "br/3", "sha3", 5)
    store.update_job_status("j-obo-3", "escalated")

    # Family B: crosscheck disagreements about null handling
    store.add_crosscheck("cc-null-1", "task: validate user input",
                         "artifact: process(data)", "pass", "fail", agree=0,
                         divergence_note="missing null check leads to null pointer dereference")
    store.add_crosscheck("cc-null-2", "task: fetch user record",
                         "artifact: get_user(id)", "pass", "fail", agree=0,
                         divergence_note="none check missing causes null reference exception")
    store.add_crosscheck("cc-null-3", "task: parse config",
                         "artifact: parse_config()", "pass", "fail", agree=0,
                         divergence_note="missing null value guard returns null unexpectedly")


# ── AC1: core clustering with injected encoder ────────────────────────────────

@_needs_sklearn
def test_error_clusters_two_families_injected_encoder(tmp_path):
    """Seeded two-family failures cluster into ~2 groups with right members."""
    db = str(tmp_path / "ec.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()

    result = cli.error_clusters(store, k=2, source="all", encoder=encoder)

    assert result["available"] is True, f"available should be True; got {result}"
    assert result["n_failures"] == 6
    clusters = result["clusters"]
    assert len(clusters) == 2, f"Expected 2 clusters; got {len(clusters)}"

    # Clusters sorted by size desc; both should have size 3
    sizes = [c["size"] for c in clusters]
    assert sorted(sizes, reverse=True) == sizes, "Clusters should be sorted by size desc"
    assert sizes[0] >= 2, "Largest cluster should have at least 2 members"

    # Each cluster should have the expected fields
    for c in clusters:
        assert "cluster_id" in c
        assert "size" in c
        assert "representative_text" in c
        assert "top_terms" in c
        assert "member_ids" in c
        assert c["size"] > 0
        assert len(c["member_ids"]) == c["size"]
        assert isinstance(c["top_terms"], list)

    # The two families should be separated: collect all escalated ids and crosscheck ids
    all_member_ids = [mid for c in clusters for mid in c["member_ids"]]
    escalated_ids = {m for m in all_member_ids if m.startswith("escalated:")}
    crosscheck_ids = {m for m in all_member_ids if m.startswith("crosscheck:")}
    assert len(escalated_ids) == 3, f"Expected 3 escalated failures; got {escalated_ids}"
    assert len(crosscheck_ids) == 3, f"Expected 3 crosscheck failures; got {crosscheck_ids}"

    # The two families should be in DIFFERENT clusters (the payoff: semantic separation)
    for c in clusters:
        member_sources = {mid.split(":")[0] for mid in c["member_ids"]}
        # Each cluster should be dominated by one source type (not mixed equally)
        # With k=2, the encoder puts all "boundary" items in one direction and
        # all "null" items in another — they should be in separate clusters.
        assert len(member_sources) == 1, (
            f"Cluster {c['cluster_id']} mixed sources {member_sources} — "
            f"semantic clustering should separate the two failure families"
        )


@_needs_sklearn
def test_error_clusters_representative_and_top_terms(tmp_path):
    """Each cluster has a non-empty representative_text and top_terms."""
    db = str(tmp_path / "ec2.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()
    result = cli.error_clusters(store, k=2, source="all", encoder=encoder)

    assert result["available"] is True
    for c in result["clusters"]:
        assert c["representative_text"], "representative_text must be non-empty"
        assert isinstance(c["top_terms"], list)
        assert len(c["top_terms"]) > 0, "top_terms must be non-empty"


@_needs_sklearn
def test_error_clusters_source_escalated_only(tmp_path):
    """--source escalated includes only escalated job failures."""
    db = str(tmp_path / "ec3.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()
    result = cli.error_clusters(store, k=2, source="escalated", encoder=encoder)

    assert result["available"] is True
    assert result["n_failures"] == 3
    all_ids = [mid for c in result["clusters"] for mid in c["member_ids"]]
    assert all(mid.startswith("escalated:") for mid in all_ids)


@_needs_sklearn
def test_error_clusters_source_crosscheck_only(tmp_path):
    """--source crosscheck includes only crosscheck disagreements."""
    db = str(tmp_path / "ec4.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()
    result = cli.error_clusters(store, k=2, source="crosscheck", encoder=encoder)

    assert result["available"] is True
    assert result["n_failures"] == 3
    all_ids = [mid for c in result["clusters"] for mid in c["member_ids"]]
    assert all(mid.startswith("crosscheck:") for mid in all_ids)


# ── AC1b: auto k selection ────────────────────────────────────────────────────

@_needs_sklearn
def test_error_clusters_auto_k(tmp_path):
    """Without --k, auto-k = ceil(sqrt(n/2)) capped at 10."""
    db = str(tmp_path / "ec_autok.db")
    store = Store(db)
    _seed_two_family_failures(store)  # n=6 → auto_k = ceil(sqrt(3)) = 2

    encoder = _make_two_family_encoder()
    result = cli.error_clusters(store, k=None, source="all", encoder=encoder)

    assert result["available"] is True
    # auto_k for n=6: ceil(sqrt(6/2)) = ceil(sqrt(3)) = ceil(1.73) = 2
    assert len(result["clusters"]) == 2


# ── AC1c: graceful degradation ────────────────────────────────────────────────

def test_error_clusters_graceful_no_ml(tmp_path, monkeypatch):
    """When ML unavailable (monkeypatched) and no encoder → available:False, no crash."""
    db = str(tmp_path / "ec_noml.db")
    store = Store(db)
    _seed_two_family_failures(store)

    # Patch the module-level ml_available in embed
    import overseer.embed as _embed_mod
    monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

    # With no encoder and ml_available=False, should return graceful
    result = cli.error_clusters(store, k=None, source="all", encoder=None)

    assert result["available"] is False
    assert "message" in result
    assert result["clusters"] == []


def test_error_clusters_graceful_no_ml_via_cli(tmp_path, monkeypatch):
    """CLI invocation with no ML → available:False JSON, exit 0."""
    db = str(tmp_path / "ec_noml2.db")
    store = Store(db)
    _seed_two_family_failures(store)

    import overseer.embed as _embed_mod
    monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

    rc, out = _run(["error-clusters", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert data["available"] is False
    assert "clusters" in data


def test_error_clusters_too_few_failures(tmp_path):
    """Fewer than 3 failures → clusters=[], reason='too few failures', no crash."""
    db = str(tmp_path / "ec_few.db")
    store = Store(db)

    # Only 2 failures
    store.create_job("j1", "/b.yaml", "off-by-one error", "/wt/1", "br/1", "sha1", 5)
    store.update_job_status("j1", "escalated")
    store.create_job("j2", "/b.yaml", "null check missing", "/wt/2", "br/2", "sha2", 5)
    store.update_job_status("j2", "escalated")

    encoder = _make_two_family_encoder()
    result = cli.error_clusters(store, k=None, source="all", encoder=encoder)

    assert result.get("clusters") == []
    assert result.get("reason") == "too few failures"


def test_error_clusters_empty_db_no_crash(tmp_path):
    """Empty DB → no failures → clusters=[], reason='too few failures', no crash."""
    db = str(tmp_path / "ec_empty.db")
    store = Store(db)

    encoder = _make_two_family_encoder()
    result = cli.error_clusters(store, k=None, source="all", encoder=encoder)

    assert result.get("clusters") == []


# ── AC1d: output structure ────────────────────────────────────────────────────

def test_error_clusters_output_structure(tmp_path):
    """Output JSON has the documented keys: available, n_failures, clusters."""
    db = str(tmp_path / "ec_struct.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()
    rc, out = _run(["error-clusters", "--db", db])
    # Note: CLI calls main() which uses real store but no injected encoder.
    # The result shape is always well-formed.
    assert rc == 0
    data = json.loads(out)
    # Must have "available" key
    assert "available" in data
    assert "clusters" in data


@_needs_sklearn
def test_error_clusters_cli_json_output(tmp_path):
    """CLI outputs valid JSON with available/n_failures/clusters structure (injected via direct call)."""
    db = str(tmp_path / "ec_json.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()
    result = cli.error_clusters(store, k=2, source="all", encoder=encoder)

    assert isinstance(result, dict)
    assert "available" in result
    assert "n_failures" in result
    assert "clusters" in result
    assert isinstance(result["clusters"], list)


# ── AC2: briefing surface ─────────────────────────────────────────────────────

def test_build_briefing_weakness_clusters_empty_db(tmp_path):
    """Empty DB → weakness_clusters=[], no crash, backward-compat."""
    db = str(tmp_path / "bb_empty.db")
    store = Store(db)

    result = cli.build_briefing(store)
    assert "weakness_clusters" in result, "build_briefing must always include weakness_clusters key"
    assert isinstance(result["weakness_clusters"], list)
    # Empty DB → no failures → empty clusters
    assert result["weakness_clusters"] == []


@_needs_sklearn
def test_build_briefing_weakness_clusters_with_ml(tmp_path):
    """With seeded failures and ML available (injected encoder), weakness_clusters is populated."""
    db = str(tmp_path / "bb_ml.db")
    store = Store(db)
    _seed_two_family_failures(store)

    # Monkey-patch error_clusters inside build_briefing to use injected encoder
    encoder = _make_two_family_encoder()
    original_error_clusters = cli.error_clusters

    def patched_error_clusters(store, k=None, source="all", encoder_arg=None):
        return original_error_clusters(store, k=k, source=source, encoder=encoder)

    # We need to test that build_briefing calls error_clusters and surfaces results.
    # Since build_briefing calls error_clusters() directly (internal), we patch it.
    import unittest.mock as _mock
    with _mock.patch.object(cli, "error_clusters",
                            lambda store, k=None, source="all": original_error_clusters(
                                store, k=k, source=source, encoder=encoder)):
        result = cli.build_briefing(store)

    assert "weakness_clusters" in result
    clusters = result["weakness_clusters"]
    # Should have top 2-3 clusters
    assert len(clusters) >= 1
    for c in clusters:
        assert "cluster_id" in c
        assert "size" in c
        assert "representative_text" in c


@_needs_sklearn
def test_build_briefing_systematic_weakness_in_needs_you(tmp_path):
    """When clusters exist, a systematic_weakness item surfaces in needs_you."""
    db = str(tmp_path / "bb_ny.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()
    import unittest.mock as _mock
    original_error_clusters = cli.error_clusters

    with _mock.patch.object(cli, "error_clusters",
                            lambda store, k=None, source="all": original_error_clusters(
                                store, k=2, source=source, encoder=encoder)):
        result = cli.build_briefing(store)

    kinds = {item["kind"] for item in result["needs_you"]}
    assert "systematic_weakness" in kinds, (
        f"systematic_weakness missing from needs_you; got {kinds}"
    )
    sw = next(i for i in result["needs_you"] if i["kind"] == "systematic_weakness")
    assert "systematic weakness" in sw["summary"].lower()
    assert sw["count"] >= 1


def test_build_briefing_no_ml_weakness_clusters_empty(tmp_path, monkeypatch):
    """When ML unavailable, weakness_clusters=[], no systematic_weakness in needs_you."""
    import overseer.embed as _embed_mod
    monkeypatch.setattr(_embed_mod, "ml_available", lambda: False)

    db = str(tmp_path / "bb_noml.db")
    store = Store(db)
    _seed_two_family_failures(store)

    result = cli.build_briefing(store)

    assert "weakness_clusters" in result
    assert result["weakness_clusters"] == []
    kinds = {item["kind"] for item in result["needs_you"]}
    assert "systematic_weakness" not in kinds


def test_build_briefing_backward_compat_existing_keys(tmp_path):
    """build_briefing still has all original keys (backward compat)."""
    db = str(tmp_path / "bb_compat.db")
    store = Store(db)

    result = cli.build_briefing(store)

    required_keys = {
        "needs_you", "needs_you_count", "could_do_next",
        "could_do_count", "health", "programs", "finetune", "weakness_clusters",
    }
    for key in required_keys:
        assert key in result, f"Missing key: {key}"


# ── AC2b: briefing CLI JSON includes weakness_clusters ────────────────────────

def test_briefing_cli_includes_weakness_clusters(tmp_path):
    """cub briefing --json includes weakness_clusters key."""
    db = str(tmp_path / "bb_cli.db")
    Store(db)

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "weakness_clusters" in data, f"weakness_clusters missing from briefing JSON; keys={list(data.keys())}"
    assert isinstance(data["weakness_clusters"], list)


# ── Additional: determinism ───────────────────────────────────────────────────

@_needs_sklearn
def test_error_clusters_deterministic(tmp_path):
    """Two runs with the same encoder and data produce the same cluster assignment."""
    db = str(tmp_path / "ec_det.db")
    store = Store(db)
    _seed_two_family_failures(store)

    encoder = _make_two_family_encoder()
    r1 = cli.error_clusters(store, k=2, source="all", encoder=encoder)
    r2 = cli.error_clusters(store, k=2, source="all", encoder=encoder)

    assert r1["clusters"] == r2["clusters"], "error_clusters must be deterministic"
