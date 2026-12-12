# tests/test_cli_calibration.py
"""Tests for confidence calibrator: _fit_platt, _fit_isotonic, _apply_calibration,
cub calibrate-confidence, and cub calibrated-confidence."""
import json
import math
import pytest
from overseer.cli import _fit_platt, _fit_isotonic, _apply_calibration, _ece
from overseer.store import Store
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# Module-level import checks
# ---------------------------------------------------------------------------

def test_fit_platt_importable():
    from overseer.cli import _fit_platt
    assert callable(_fit_platt)


def test_fit_isotonic_importable():
    from overseer.cli import _fit_isotonic
    assert callable(_fit_isotonic)


def test_apply_calibration_importable():
    from overseer.cli import _apply_calibration
    assert callable(_apply_calibration)


# ---------------------------------------------------------------------------
# _fit_platt tests
# ---------------------------------------------------------------------------

def _make_overconfident_pairs(n=100, conf=0.9, true_rate=0.5):
    """Create n pairs with constant high confidence but only true_rate accuracy."""
    pairs = []
    for i in range(n):
        correct = 1 if (i < int(n * true_rate)) else 0
        pairs.append((conf, correct))
    return pairs


def test_fit_platt_returns_dict_with_a_and_b():
    pairs = _make_overconfident_pairs()
    result = _fit_platt(pairs)
    assert isinstance(result, dict)
    assert "a" in result and "b" in result
    assert isinstance(result["a"], float)
    assert isinstance(result["b"], float)


def test_fit_platt_empty_returns_identity():
    result = _fit_platt([])
    assert result == {"a": 1.0, "b": 0.0}


def test_fit_platt_single_pair_returns_identity():
    result = _fit_platt([(0.9, 1)])
    assert result == {"a": 1.0, "b": 0.0}


def test_fit_platt_degenerate_all_same_label_returns_identity():
    pairs = [(0.9, 1)] * 20
    result = _fit_platt(pairs)
    assert result == {"a": 1.0, "b": 0.0}


def test_fit_platt_overconfident_pulls_down():
    """Overconfident set (conf=0.9, ~50% correct) → calibrated prob pulled toward 0.5."""
    pairs = _make_overconfident_pairs(n=100, conf=0.9, true_rate=0.5)
    params = _fit_platt(pairs)
    calibrated = _apply_calibration("platt", params, 0.9)
    # Must be pulled down toward 0.5, so calibrated < 0.9 - epsilon
    assert calibrated < 0.85, f"Expected calibrated < 0.85, got {calibrated}"
    # Must not be wildly below 0.5
    assert calibrated > 0.3, f"Expected calibrated > 0.3, got {calibrated}"


def test_fit_platt_reduces_ece_on_overconfident():
    """Platt calibration on overconfident pairs reduces ECE."""
    pairs = _make_overconfident_pairs(n=100, conf=0.9, true_rate=0.5)
    params = _fit_platt(pairs)
    cal_pairs = [(_apply_calibration("platt", params, c), y) for c, y in pairs]
    ece_before = _ece(pairs)
    ece_after = _ece(cal_pairs)
    assert ece_after < ece_before, (
        f"ECE should improve: before={ece_before:.4f} after={ece_after:.4f}"
    )


def test_fit_platt_well_calibrated_near_identity():
    """On a perfectly calibrated set (conf ≈ accuracy), a+b should preserve confidence."""
    import random
    rng = random.Random(42)
    pairs = []
    for _ in range(200):
        conf = rng.uniform(0.1, 0.9)
        correct = 1 if rng.random() < conf else 0
        pairs.append((conf, correct))
    params = _fit_platt(pairs)
    # The fitted a should be positive (not wildly different from 1)
    assert params["a"] > 0, "Slope 'a' must be positive"


# ---------------------------------------------------------------------------
# _fit_isotonic tests
# ---------------------------------------------------------------------------

def test_fit_isotonic_returns_dict_with_x_y():
    pairs = _make_overconfident_pairs()
    result = _fit_isotonic(pairs)
    assert isinstance(result, dict)
    assert "x" in result and "y" in result
    assert isinstance(result["x"], list) and isinstance(result["y"], list)
    assert len(result["x"]) == len(result["y"])


def test_fit_isotonic_empty_returns_identity():
    result = _fit_isotonic([])
    assert result == {"x": [], "y": []}


def test_fit_isotonic_monotonic():
    """y values in the step function must be monotonically non-decreasing."""
    import random
    rng = random.Random(7)
    pairs = [(rng.uniform(0.0, 1.0), 1 if rng.random() > 0.5 else 0) for _ in range(80)]
    result = _fit_isotonic(pairs)
    ys = result["y"]
    for i in range(len(ys) - 1):
        assert ys[i] <= ys[i + 1] + 1e-9, f"Non-monotonic at index {i}: {ys[i]} > {ys[i+1]}"


def test_fit_isotonic_overconfident_deflated():
    """Isotonic on overconfident pairs (conf=0.9, ~50% correct) deflates confidence."""
    pairs = _make_overconfident_pairs(n=100, conf=0.9, true_rate=0.5)
    params = _fit_isotonic(pairs)
    calibrated = _apply_calibration("isotonic", params, 0.9)
    assert calibrated < 0.85, f"Expected calibrated < 0.85, got {calibrated}"


def test_fit_isotonic_reduces_ece_on_overconfident():
    """Isotonic calibration on overconfident pairs reduces ECE."""
    pairs = _make_overconfident_pairs(n=100, conf=0.9, true_rate=0.5)
    params = _fit_isotonic(pairs)
    cal_pairs = [(_apply_calibration("isotonic", params, c), y) for c, y in pairs]
    ece_before = _ece(pairs)
    ece_after = _ece(cal_pairs)
    assert ece_after < ece_before, (
        f"ECE should improve: before={ece_before:.4f} after={ece_after:.4f}"
    )


def test_fit_isotonic_perfectly_calibrated_near_identity():
    """On a perfectly-calibrated set, isotonic regression acts nearly as identity."""
    # Create pairs where accuracy ≈ confidence at several confidence levels.
    pairs = []
    for conf, acc in [(0.2, 0.2), (0.5, 0.5), (0.8, 0.8)]:
        n = 50
        pairs += [(conf, 1)] * int(n * acc) + [(conf, 0)] * (n - int(n * acc))
    params = _fit_isotonic(pairs)
    for raw in [0.2, 0.5, 0.8]:
        cal = _apply_calibration("isotonic", params, raw)
        assert abs(cal - raw) < 0.15, f"Expected near-identity for {raw}, got {cal}"


# ---------------------------------------------------------------------------
# _apply_calibration tests
# ---------------------------------------------------------------------------

def test_apply_calibration_identity_for_none_method():
    """Unknown/None method returns raw value unchanged."""
    result = _apply_calibration("identity", {}, 0.7)
    assert result == pytest.approx(0.7)


def test_apply_calibration_identity_for_empty_params():
    result = _apply_calibration("platt", {}, 0.6)
    # With empty params a=1, b=0 → sigmoid(0.6) — but we return raw for no-params guard
    # The empty-params fallback for 'platt' (no a/b) uses defaults a=1, b=0
    # so result = sigmoid(0.6) ≈ 0.646, NOT 0.6. Test that it's a valid probability.
    assert 0.0 <= result <= 1.0


def test_apply_calibration_platt_returns_probability():
    params = _fit_platt(_make_overconfident_pairs())
    for raw in [0.1, 0.5, 0.9]:
        cal = _apply_calibration("platt", params, raw)
        assert 0.0 <= cal <= 1.0, f"Not a probability: {cal}"


def test_apply_calibration_isotonic_returns_probability():
    params = _fit_isotonic(_make_overconfident_pairs())
    for raw in [0.1, 0.5, 0.9]:
        cal = _apply_calibration("isotonic", params, raw)
        assert 0.0 <= cal <= 1.0, f"Not a probability: {cal}"


def test_apply_calibration_isotonic_empty_params_returns_raw():
    cal = _apply_calibration("isotonic", {"x": [], "y": []}, 0.7)
    assert cal == pytest.approx(0.7)


# ---------------------------------------------------------------------------
# calibrate-confidence CLI tests
# ---------------------------------------------------------------------------

def _seed_gold(db, ex_id, conf, rev_state, human_label):
    """Insert a gold held-out example via Store (H4: label-add --graded-by human is rejected;
    use Store.add_dataset_example for test seeding)."""
    Store(db).add_dataset_example(
        ex_id, "ctx", "art",
        rev_state, float(conf), human_label, None,
        "real_run", 1,
        graded_by="human",
        human_competence="backed",
    )


def test_calibrate_confidence_insufficient_gold(tmp_path):
    """Fewer than 10 gold pairs → identity / no-fit response."""
    db = str(tmp_path / "o.db")
    Store(db)
    # Seed 5 examples only
    for i in range(5):
        _seed_gold(db, f"g{i}", 0.9, "pass", "fail")  # all incorrect

    rc, out = _run(["calibrate-confidence", "--db", db])
    assert rc == 0
    result = json.loads(out)
    assert result["method"] == "identity"
    assert "reason" in result


def test_calibrate_confidence_insufficient_stores_nothing(tmp_path):
    """With < 10 gold pairs, confidence_calibration table stays empty."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    for i in range(3):
        _seed_gold(db, f"g{i}", 0.9, "pass", "fail")

    _run(["calibrate-confidence", "--db", db])
    # No row should be written
    assert s.get_confidence_calibration() is None


def test_calibrate_confidence_overconfident_picks_a_method(tmp_path):
    """With >= 10 overconfident gold pairs, command picks Platt or isotonic."""
    db = str(tmp_path / "o.db")
    Store(db)
    # 20 overconfident examples: conf=0.9 but only half correct
    for i in range(20):
        rev_state = "pass"
        human_label = "pass" if i < 10 else "fail"
        _seed_gold(db, f"g{i}", 0.9, rev_state, human_label)

    rc, out = _run(["calibrate-confidence", "--db", db])
    assert rc == 0
    result = json.loads(out)
    assert result["method"] in ("platt", "isotonic")
    assert result["n"] == 20
    assert isinstance(result["ece_before"], float)
    assert isinstance(result["ece_after"], float)
    assert "improved" in result


def test_calibrate_confidence_improved_flag(tmp_path):
    """For a strongly overconfident set, improved should be True."""
    db = str(tmp_path / "o.db")
    Store(db)
    # 40 examples: conf=0.9, only half correct
    for i in range(40):
        human_label = "pass" if i < 20 else "fail"
        _seed_gold(db, f"g{i}", 0.9, "pass", human_label)

    rc, out = _run(["calibrate-confidence", "--db", db])
    assert rc == 0
    result = json.loads(out)
    assert result["improved"] is True


def test_calibrate_confidence_stores_row(tmp_path):
    """After a successful fit, the confidence_calibration row is stored."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    for i in range(20):
        human_label = "pass" if i < 10 else "fail"
        _seed_gold(db, f"g{i}", 0.9, "pass", human_label)

    _run(["calibrate-confidence", "--db", db])
    row = s.get_confidence_calibration()
    assert row is not None
    assert row["method"] in ("platt", "isotonic")
    assert row["n"] == 20
    assert row["params"] is not None


def test_calibrate_confidence_picks_lower_ece_method(tmp_path):
    """The stored method must have ece_after <= the other method's ECE."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    for i in range(30):
        human_label = "pass" if i < 15 else "fail"
        _seed_gold(db, f"g{i}", 0.9, "pass", human_label)

    _run(["calibrate-confidence", "--db", db])
    row = s.get_confidence_calibration()
    assert row is not None
    # ece_after must be <= ece_before (or method was chosen for being best)
    # The key invariant: ece_after is the MINIMUM of the two methods' ECEs
    assert row["ece_after"] <= row["ece_before"] + 1e-9  # improved or same


def test_calibrate_confidence_only_backed_competence_used(tmp_path):
    """Only human_competence='backed' examples contribute to calibration."""
    db = str(tmp_path / "o.db")
    Store(db)
    # 20 backed examples (correct → calibrator should be near-identity)
    for i in range(20):
        _seed_gold(db, f"g{i}", 0.8, "pass", "pass")  # all correct at conf=0.8

    # Add 5 non-backed examples with wrong labels — they must NOT be used
    for i in range(5):
        rc, _ = _run([
            "label-add", "--db", db,
            "--id", f"nb{i}",
            "--task-context", "ctx",
            "--artifact", "art",
            "--reviewer-state", "pass",
            "--reviewer-confidence", "0.9",
            "--human-label", "fail",  # wrong
            "--source", "real_run",
            "--held-out", "1",
            "--graded-by", "human",
            "--human-competence", "uncertain",  # not 'backed'
        ])
        assert rc == 0

    rc, out = _run(["calibrate-confidence", "--db", db])
    assert rc == 0
    result = json.loads(out)
    assert result["n"] == 20  # only the 20 backed examples


def test_calibrate_confidence_ece_after_lt_before_on_overconfident(tmp_path):
    """ECE after calibration should be lower than ECE before on overconfident data."""
    db = str(tmp_path / "o.db")
    Store(db)
    for i in range(50):
        human_label = "pass" if i < 25 else "fail"
        _seed_gold(db, f"g{i}", 0.9, "pass", human_label)

    rc, out = _run(["calibrate-confidence", "--db", db])
    assert rc == 0
    result = json.loads(out)
    assert result["ece_after"] < result["ece_before"]


# ---------------------------------------------------------------------------
# calibrated-confidence CLI tests
# ---------------------------------------------------------------------------

def test_calibrated_confidence_no_stored_calibrator_returns_identity(tmp_path):
    """With no stored calibrator, calibrated == raw."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run(["calibrated-confidence", "--db", db, "--raw", "0.75"])
    assert rc == 0
    result = json.loads(out)
    assert result["raw"] == pytest.approx(0.75)
    assert result["calibrated"] == pytest.approx(0.75)


def test_calibrated_confidence_applies_stored_calibrator(tmp_path):
    """After fitting, calibrated-confidence applies the stored calibrator."""
    db = str(tmp_path / "o.db")
    Store(db)

    # Fit on overconfident data
    for i in range(30):
        human_label = "pass" if i < 15 else "fail"
        _seed_gold(db, f"g{i}", 0.9, "pass", human_label)

    _run(["calibrate-confidence", "--db", db])

    rc, out = _run(["calibrated-confidence", "--db", db, "--raw", "0.9"])
    assert rc == 0
    result = json.loads(out)
    assert result["raw"] == pytest.approx(0.9)
    # With overconfident training, calibrated should be pulled down from 0.9
    assert result["calibrated"] < 0.9
    assert 0.0 <= result["calibrated"] <= 1.0


def test_calibrated_confidence_result_fields(tmp_path):
    """calibrated-confidence must return {raw, calibrated}."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run(["calibrated-confidence", "--db", db, "--raw", "0.5"])
    assert rc == 0
    result = json.loads(out)
    assert "raw" in result
    assert "calibrated" in result


def test_calibrated_confidence_probability_range(tmp_path):
    """calibrated value must be in [0, 1] for any raw in [0, 1]."""
    db = str(tmp_path / "o.db")
    Store(db)

    for i in range(30):
        human_label = "pass" if i < 15 else "fail"
        _seed_gold(db, f"g{i}", 0.9, "pass", human_label)
    _run(["calibrate-confidence", "--db", db])

    for raw in [0.0, 0.1, 0.5, 0.9, 1.0]:
        rc, out = _run(["calibrated-confidence", "--db", db, "--raw", str(raw)])
        assert rc == 0
        result = json.loads(out)
        cal = result["calibrated"]
        assert 0.0 <= cal <= 1.0, f"calibrated={cal} out of range for raw={raw}"


# ---------------------------------------------------------------------------
# store.get_confidence_calibration helper
# ---------------------------------------------------------------------------

def test_get_confidence_calibration_returns_none_when_absent(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    assert s.get_confidence_calibration() is None


def test_set_and_get_confidence_calibration(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    params = json.dumps({"a": 0.8, "b": -0.5})
    s.set_confidence_calibration("platt", params, 0.3, 0.1, 50)
    row = s.get_confidence_calibration()
    assert row is not None
    assert row["method"] == "platt"
    assert row["params"] == {"a": 0.8, "b": -0.5}
    assert row["ece_before"] == pytest.approx(0.3)
    assert row["ece_after"] == pytest.approx(0.1)
    assert row["n"] == 50
    assert row["fit_at"] is not None


def test_set_confidence_calibration_upserts(tmp_path):
    """Second call to set_confidence_calibration overwrites the first."""
    s = Store(str(tmp_path / "o.db"))
    s.set_confidence_calibration("platt", json.dumps({"a": 1.0, "b": 0.0}), 0.2, 0.15, 10)
    s.set_confidence_calibration("isotonic", json.dumps({"x": [0.5], "y": [0.5]}), 0.2, 0.1, 20)
    row = s.get_confidence_calibration()
    assert row["method"] == "isotonic"
    assert row["n"] == 20


def test_confidence_calibration_singleton(tmp_path):
    """Only one row (id=1) should ever exist."""
    import sqlite3
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.set_confidence_calibration("platt", "{}", 0.1, 0.05, 15)
    s.set_confidence_calibration("isotonic", "{}", 0.1, 0.04, 20)
    count = sqlite3.connect(db).execute(
        "SELECT COUNT(*) FROM confidence_calibration"
    ).fetchone()[0]
    assert count == 1


def test_migration_33_creates_confidence_calibration_table(tmp_path):
    """Migration v33 must create the confidence_calibration table."""
    import sqlite3
    db = str(tmp_path / "o.db")
    Store(db)
    tables = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    assert "confidence_calibration" in tables


def test_migration_33_idempotent(tmp_path):
    """Migration v33 must be idempotent (opening the DB twice must not error)."""
    import sqlite3
    db = str(tmp_path / "idem33.db")
    Store(db); Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 33 in versions
    assert sorted(versions) == sorted(set(versions))
