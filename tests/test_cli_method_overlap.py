# tests/test_cli_method_overlap.py
"""Tests for `verification-method-overlap` CLI command (Task H3).

Worked fixture: corpus 'c1', 4 seeded items.
  s1: caught by {falsify}
  s2: caught by {independent-rederivation}
  s3: caught by {falsify, sensitivity-sweep}
  s4: caught by {} (falsify row present but caught=0)

Expected:
  methods = ["falsify", "independent-rederivation", "sensitivity-sweep"] (sorted)

  Pairs (sorted-key order):
    (falsify, independent-rederivation): co_catch=0, either=3 (s1,s2,s3), jaccard=0.0
    (falsify, sensitivity-sweep):        co_catch=1, either=2 (s1,s3),    jaccard=0.5
    (independent-rederivation, sensitivity-sweep): co_catch=0, either=2 (s2,s3), jaccard=0.0

  Per method:
    falsify:                  total_catches=2, unique_catches=1, complementarity=0.5
    independent-rederivation: total_catches=1, unique_catches=1, complementarity=1.0
    sensitivity-sweep:        total_catches=1, unique_catches=0, complementarity=0.0
"""
import json
import pytest
from overseer.store import Store
from tests.test_cli_core import _run

# Task H3 is PAUSED: this TDD-red spec is committed first; the implementation
# (store.method_overlap + the `verification-method-overlap` CLI command) is not
# yet written. Skip at module level so the suite stays green; delete this guard
# when H3 lands. See docs/superpowers/specs/2026-06-23-verification-honesty-readout-design.md.
pytest.skip(
    "H3 verification-method-overlap not yet implemented (TDD spec committed ahead of impl)",
    allow_module_level=True,
)


def _seed_fixture(db):
    """Seed the A1 corpus fixture (corpus c1, 4 seeded + 2 correct)."""
    Store(db)
    items = [
        ("s1", "c1", "seeded_error", "fail", "fail"),
        ("s2", "c1", "seeded_error", "fail", "fail"),
        ("s3", "c1", "seeded_error", "fail", "fail"),
        ("s4", "c1", "seeded_error", "fail", "pass"),
        ("c1i", "c1", "correct", "pass", "pass"),
        ("c2i", "c1", "correct", "pass", "fail"),
    ]
    for id_, corpus, kind, intended, produced in items:
        rc, _ = _run([
            "verification-eval-record", "--db", db, "--id", id_,
            "--corpus-id", corpus, "--kind", kind,
            "--intended-verdict", intended, "--produced-verdict", produced,
        ])
        assert rc == 0, f"verification-eval-record failed for {id_}"

    methods = [
        ("m1", "s1", "falsify", "1", "0"),
        ("m2", "s2", "independent-rederivation", "1", "1"),
        ("m3", "s3", "falsify", "1", "0"),
        ("m4", "s3", "sensitivity-sweep", "1", "1"),
        ("m5", "s4", "falsify", "0", "0"),
    ]
    for id_, item_id, method, caught, ma in methods:
        rc, _ = _run([
            "verification-eval-method-record", "--db", db, "--id", id_,
            "--item-id", item_id, "--method", method,
            "--caught", caught, "--machine-anchored", ma,
        ])
        assert rc == 0, f"verification-eval-method-record failed for {id_}"


def test_method_overlap_methods_sorted(tmp_path):
    """methods list is sorted and excludes methods with zero catches."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    assert result["methods"] == [
        "falsify",
        "independent-rederivation",
        "sensitivity-sweep",
    ]


def test_method_overlap_n_seeded(tmp_path):
    """n_seeded reflects the number of seeded items in scope."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    assert result["n_seeded"] == 4


def test_method_overlap_pairs_falsify_sensitivity_sweep(tmp_path):
    """Pair (falsify, sensitivity-sweep): co_catch=1, either=2, jaccard=0.5."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    pairs_by_key = {tuple(p["methods"]): p for p in result["pairs"]}
    p = pairs_by_key[("falsify", "sensitivity-sweep")]
    assert p["co_catch"] == 1
    assert p["jaccard"] == 0.5


def test_method_overlap_pairs_falsify_independent_rederivation(tmp_path):
    """Pair (falsify, independent-rederivation): co_catch=0, either=3, jaccard=0.0."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    pairs_by_key = {tuple(p["methods"]): p for p in result["pairs"]}
    p = pairs_by_key[("falsify", "independent-rederivation")]
    assert p["co_catch"] == 0
    assert p["jaccard"] == 0.0


def test_method_overlap_pairs_independent_rederivation_sensitivity_sweep(tmp_path):
    """Pair (independent-rederivation, sensitivity-sweep): co_catch=0, either=2, jaccard=0.0."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    pairs_by_key = {tuple(p["methods"]): p for p in result["pairs"]}
    p = pairs_by_key[("independent-rederivation", "sensitivity-sweep")]
    assert p["co_catch"] == 0
    assert p["jaccard"] == 0.0


def test_method_overlap_per_method_falsify(tmp_path):
    """falsify: total_catches=2, unique_catches=1, complementarity=0.5."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    pm = {m["method"]: m for m in result["per_method"]}
    f = pm["falsify"]
    assert f["total_catches"] == 2
    assert f["unique_catches"] == 1
    assert f["complementarity"] == 0.5


def test_method_overlap_per_method_independent_rederivation(tmp_path):
    """independent-rederivation: total=1, unique=1, complementarity=1.0."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    pm = {m["method"]: m for m in result["per_method"]}
    ir = pm["independent-rederivation"]
    assert ir["total_catches"] == 1
    assert ir["unique_catches"] == 1
    assert ir["complementarity"] == 1.0


def test_method_overlap_per_method_sensitivity_sweep(tmp_path):
    """sensitivity-sweep: total=1, unique=0, complementarity=0.0."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    pm = {m["method"]: m for m in result["per_method"]}
    ss = pm["sensitivity-sweep"]
    assert ss["total_catches"] == 1
    assert ss["unique_catches"] == 0
    assert ss["complementarity"] == 0.0


def test_method_overlap_empty_corpus(tmp_path):
    """Empty corpus: n_seeded=0, methods=[], pairs=[], per_method=[]."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "empty"])
    assert rc == 0
    result = json.loads(out)
    assert result["n_seeded"] == 0
    assert result["methods"] == []
    assert result["pairs"] == []
    assert result["per_method"] == []


def test_method_overlap_pairs_have_both_fields(tmp_path):
    """Each pair dict has 'methods', 'co_catch', and 'jaccard' keys."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    for p in result["pairs"]:
        assert "methods" in p
        assert "co_catch" in p
        assert "jaccard" in p
        assert len(p["methods"]) == 2
        # methods within a pair are sorted (m1 < m2)
        assert p["methods"][0] < p["methods"][1]


def test_method_overlap_per_method_fields(tmp_path):
    """Each per_method dict has required keys."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    for m in result["per_method"]:
        assert "method" in m
        assert "total_catches" in m
        assert "unique_catches" in m
        assert "complementarity" in m


def test_method_overlap_corpus_scoping(tmp_path):
    """corpus-id scoping: items in another corpus don't affect the result."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    # Add an item in corpus c2 that would change numbers if not scoped.
    rc, _ = _run([
        "verification-eval-record", "--db", db, "--id", "sx",
        "--corpus-id", "c2", "--kind", "seeded_error",
        "--intended-verdict", "fail", "--produced-verdict", "fail",
    ])
    assert rc == 0
    rc, _ = _run([
        "verification-eval-method-record", "--db", db, "--id", "mx",
        "--item-id", "sx", "--method", "falsify",
        "--caught", "1", "--machine-anchored", "0",
    ])
    assert rc == 0
    # c1 report unchanged
    rc, out = _run(["verification-method-overlap", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    result = json.loads(out)
    assert result["n_seeded"] == 4
    pm = {m["method"]: m for m in result["per_method"]}
    assert pm["falsify"]["total_catches"] == 2


def test_method_overlap_no_corpus_id(tmp_path):
    """Without --corpus-id, all seeded items across all corpora are included."""
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-method-overlap", "--db", db])
    assert rc == 0
    result = json.loads(out)
    # Should still see data (c1 items)
    assert result["n_seeded"] == 4


def test_method_overlap_coherence_commands_count_17(tmp_path):
    """Plugin commands count must remain 17 (verification-method-overlap is CLI-only)."""
    import pathlib
    import json as _json
    plugin_json = pathlib.Path("cub/.claude-plugin/plugin.json").read_text()
    m = _json.loads(plugin_json)
    assert len(m["commands"]) == 17, (
        f"Plugin commands must remain 17, got {len(m['commands'])}"
    )
