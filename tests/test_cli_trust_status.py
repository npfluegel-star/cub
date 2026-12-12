"""Tests for `cub trust-status` and label-add provenance integrity."""
import io
import json
import contextlib
from overseer import cli
from overseer.store import Store


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _seed_graded(store, n, agreeing):
    """Seed n graded held_out rows, `agreeing` of which match."""
    for i in range(n):
        match = i < agreeing
        store.add_dataset_example(
            f"g{i}", "tc", "art", "pass", 0.9,
            "pass" if match else "fail", "good", "real_run", 1,
            provenance="graded")


def test_trust_status_counts_and_breaker_open(tmp_path):
    db = str(tmp_path / "ts.db")
    store = Store(db)
    # 5 graded rows, all agree → agreement 1.0, n>=5 → open
    _seed_graded(store, 5, 5)
    store.add_dataset_example("a1", "tc", "art", "pass", 0.9, "pass", "good", "real_run", 1,
                              provenance="adjudicated")
    store.add_dataset_example("c1", "tc", "art", "pass", 0.9, None, "good", "real_run", 0,
                              provenance="corroborated")
    # crosscheck rounds for independent_n distribution
    store.add_crosscheck_round("r1", "item-1", 1, "falsify", "confirm", 0.8, False)
    store.add_crosscheck_round("r2", "item-1", 2, "sensitivity-sweep", "confirm", 0.9, True)
    store.add_crosscheck_round("r3", "item-2", 1, "falsify", "confirm", 0.7, False)

    rc, out = _run(["trust-status", "--db", db])
    assert rc == 0
    d = json.loads(out)
    assert d["graded_n"] == 5
    assert d["adjudicated_n"] == 1
    assert d["corroborated_n"] == 1
    assert d["breaker_tier"] == "open"
    assert d["independent_n_distribution"] == {"item-1": 2, "item-2": 1}


def test_trust_status_breaker_locked_low_n(tmp_path):
    db = str(tmp_path / "tslock.db")
    store = Store(db)
    _seed_graded(store, 3, 3)  # n<5 → locked even at 1.0 agreement
    rc, out = _run(["trust-status", "--db", db])
    assert rc == 0
    assert json.loads(out)["breaker_tier"] == "locked"


def test_trust_status_breaker_locked_low_agreement(tmp_path):
    db = str(tmp_path / "tsagr.db")
    store = Store(db)
    _seed_graded(store, 6, 3)  # 0.5 < 0.70 → locked
    rc, out = _run(["trust-status", "--db", db])
    assert rc == 0
    assert json.loads(out)["breaker_tier"] == "locked"


def test_trust_status_breaker_locked_no_gold(tmp_path):
    db = str(tmp_path / "tsempty.db")
    Store(db)
    rc, out = _run(["trust-status", "--db", db])
    assert rc == 0
    d = json.loads(out)
    assert d["breaker_tier"] == "locked"
    assert d["graded_n"] == 0
    assert d["independent_n_distribution"] == {}


# --- label-add provenance integrity at CLI layer ---

def test_label_add_corroborated_forces_held_out_zero(tmp_path):
    """Corroborated provenance forces held_out=0.
    H4: label-add --graded-by human --held-out 1 is rejected; test via --graded-by reviewer
    (corroborated label-add is the legitimate verify-loop corroboration path)."""
    db = str(tmp_path / "la.db")
    Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "x1",
        "--task-context", "tc", "--artifact", "art",
        "--reviewer-state", "pass", "--reviewer-confidence", "0.9",
        "--human-label", "pass", "--source", "corroboration",
        "--held-out", "1", "--provenance", "corroborated",
        "--graded-by", "reviewer",
    ])
    assert rc == 0
    d = json.loads(out)
    assert d["held_out"] == 0
    assert d["provenance"] == "corroborated"


def test_label_add_held_out_defaults_provenance_graded_rejected_by_h4(tmp_path):
    """H4: label-add --held-out 1 with default human+backed is REJECTED (exit 1).
    Use review-grade for human gold (graded provenance)."""
    db = str(tmp_path / "lag.db")
    Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "g1",
        "--task-context", "tc", "--artifact", "art",
        "--reviewer-state", "pass", "--reviewer-confidence", "0.9",
        "--human-label", "pass", "--source", "real_run",
        "--held-out", "1",
    ])
    assert rc == 1


def test_label_add_adjudicated_held_out_rejected_by_h4(tmp_path):
    """H4: label-add --held-out 1 --provenance adjudicated with default human+backed is REJECTED.
    Use review-grade --provenance adjudicated for adjudicated gold (verify-loop divergence path)."""
    db = str(tmp_path / "laa.db")
    Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "a1",
        "--task-context", "tc", "--artifact", "art",
        "--reviewer-state", "pass", "--reviewer-confidence", "0.9",
        "--human-label", "pass", "--source", "real_run",
        "--held-out", "1", "--provenance", "adjudicated",
    ])
    assert rc == 1
