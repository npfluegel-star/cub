from overseer.store import Store


def _store(tmp_path):
    return Store(str(tmp_path / "p.db"))


# --- crosscheck rounds ---

def test_add_and_list_crosscheck_rounds_ordered(tmp_path):
    s = _store(tmp_path)
    s.add_crosscheck_round("r2", "item-1", 2, "sensitivity-sweep", "confirm", 0.9, True, "param k")
    s.add_crosscheck_round("r1", "item-1", 1, "falsify", "no-objection", 0.6, False)
    rows = s.list_crosscheck_rounds("item-1")
    assert [r["round_n"] for r in rows] == [1, 2]
    assert rows[0]["method"] == "falsify"
    assert rows[0]["machine_anchored"] == 0
    assert rows[1]["machine_anchored"] == 1
    assert rows[1]["what_varied"] == "param k"


# --- agreement_by_provenance: graded vs adjudicated counted separately ---

def _add(s, id, prov, rs, hl, held=1):
    s.add_dataset_example(id, "tc", "art", rs, 0.9, hl, "good", "real_run", held,
                          provenance=prov)


def test_agreement_by_provenance_split(tmp_path):
    s = _store(tmp_path)
    # graded: 2 of 2 match → 1.0
    _add(s, "g1", "graded", "pass", "pass")
    _add(s, "g2", "graded", "fail", "fail")
    # adjudicated: 1 of 2 match → 0.5
    _add(s, "a1", "adjudicated", "pass", "pass")
    _add(s, "a2", "adjudicated", "pass", "fail")

    g = s.agreement_by_provenance("graded")
    a = s.agreement_by_provenance("adjudicated")
    assert g == {"agreement": 1.0, "n": 2}
    assert a == {"agreement": 0.5, "n": 2}


def test_agreement_by_provenance_none_when_empty(tmp_path):
    s = _store(tmp_path)
    assert s.agreement_by_provenance("graded") == {"agreement": None, "n": 0}


def test_agreement_by_provenance_ignores_non_heldout(tmp_path):
    s = _store(tmp_path)
    _add(s, "g1", "graded", "pass", "fail", held=0)  # not held_out → ignored
    assert s.agreement_by_provenance("graded") == {"agreement": None, "n": 0}


# --- corroboration_stats ---

def test_corroboration_stats(tmp_path):
    s = _store(tmp_path)
    s.add_dataset_example("c1", "tc", "art", "pass", 0.9, None, "good", "real_run", 0,
                          provenance="corroborated")
    s.add_dataset_example("c2", "tc", "art", "pass", 0.9, None, "good", "real_run", 0,
                          provenance="corroborated")
    stats = s.corroboration_stats()
    assert stats == {"n": 2, "certified": False}


# --- integrity: corroborated cannot be held_out ---

def test_corroborated_forces_held_out_zero(tmp_path):
    s = _store(tmp_path)
    s.add_dataset_example("x1", "tc", "art", "pass", 0.9, "pass", "good", "real_run", 1,
                          provenance="corroborated")
    row = s.list_dataset_examples()[0]
    assert row["held_out"] == 0
    assert row["provenance"] == "corroborated"


# --- independence_stats ---

def _round(s, item, n, method, anchored):
    s.add_crosscheck_round(f"{item}-{n}", item, n, method, "confirm", 0.8, anchored)


def test_independence_distinct_method_credit(tmp_path):
    s = _store(tmp_path)
    _round(s, "i1", 1, "falsify", False)            # weight 0.5
    _round(s, "i1", 2, "sensitivity-sweep", True)   # weight 1.0, machine
    _round(s, "i1", 3, "independent-rederivation", True)  # weight 1.0, machine
    stats = s.independence_stats("i1")
    assert stats["rounds"] == 3
    assert stats["independent_n"] == 3
    assert stats["machine_anchored_n"] == 2
    assert stats["weighted_convergence"] == 2.5
    assert sorted(stats["distinct_methods"]) == sorted(
        ["falsify", "sensitivity-sweep", "independent-rederivation"])


def test_independence_repeated_method_discounted(tmp_path):
    s = _store(tmp_path)
    _round(s, "i2", 1, "falsify", False)
    _round(s, "i2", 2, "falsify", False)  # repeat → no extra independence
    stats = s.independence_stats("i2")
    assert stats["rounds"] == 2
    assert stats["independent_n"] == 1
    assert stats["weighted_convergence"] == 0.5
    assert stats["machine_anchored_n"] == 0


def test_independence_empty(tmp_path):
    s = _store(tmp_path)
    stats = s.independence_stats("nope")
    assert stats["rounds"] == 0
    assert stats["independent_n"] == 0
    assert stats["weighted_convergence"] == 0
    assert stats["distinct_methods"] == []


# --- A2: data-calibrated weights ---

def test_independence_weights_source_provisional_before_calibration(tmp_path):
    s = _store(tmp_path)
    _round(s, "p1", 1, "falsify", False)                  # default 0.5
    _round(s, "p1", 2, "independent-rederivation", True)  # default 1.0
    stats = s.independence_stats("p1")
    assert stats["weights_source"] == "provisional"
    assert stats["weighted_convergence"] == 1.5
    assert stats["independent_n"] == 2


def test_set_and_get_method_weight(tmp_path):
    s = _store(tmp_path)
    s.set_method_weight("falsify", 0.25, 0.25, 12, 1)
    weights = s.get_method_weights()
    assert weights["falsify"]["weight"] == 0.25
    assert weights["falsify"]["marginal_detection_rate"] == 0.25
    assert weights["falsify"]["n_seeded"] == 12
    assert weights["falsify"]["calibrated"] == 1
    assert weights["falsify"]["updated_at"] is not None
    # UPSERT: re-set replaces.
    s.set_method_weight("falsify", 0.4, 0.4, 20, 1)
    assert s.get_method_weights()["falsify"]["weight"] == 0.4


def test_calibrate_below_min_n_not_calibrated(tmp_path):
    """A1 fixture corpus 'c1' has 4 seeded items < CALIBRATION_MIN_N(10)."""
    from overseer.store import CALIBRATION_MIN_N
    assert CALIBRATION_MIN_N == 10
    s = _store(tmp_path)
    _seed_c1(s)
    res = s.calibrate_method_weights("c1")
    assert res["n_seeded"] == 4
    assert res["calibrated"] == 0
    # Calibrated weight == measured marginal_detection_rate, verbatim.
    assert res["weights"]["falsify"] == 0.25
    assert res["weights"]["independent-rederivation"] == 0.25
    assert res["weights"]["sensitivity-sweep"] == 0.0
    assert res["weights"]["opposite-assumptions"] == 0.0  # absent method -> 0.0
    assert res["weights"]["real-data"] == 0.0
    # All 5 canonical methods get a row.
    weights = s.get_method_weights()
    assert set(weights) == {
        "falsify", "opposite-assumptions", "sensitivity-sweep",
        "independent-rederivation", "real-data"}
    for row in weights.values():
        assert row["calibrated"] == 0


def test_calibrate_at_or_above_min_n_calibrated(tmp_path):
    s = _store(tmp_path)
    # 10 seeded items: falsify uniquely catches 2 of them (marginal 0.2 -> not asserted exactly
    # here; the calibrated flag is the point). Use 10 to hit CALIBRATION_MIN_N.
    for i in range(10):
        s.add_verification_eval_item(f"k{i}", "big", "seeded_error", "fail", "fail")
        s.add_verification_eval_method(f"km{i}", f"k{i}", "falsify", 1, 0)
    res = s.calibrate_method_weights("big")
    assert res["n_seeded"] == 10
    assert res["calibrated"] == 1
    # falsify uniquely caught all 10 -> marginal 1.0 == weight.
    assert res["weights"]["falsify"] == 1.0
    assert s.get_method_weights()["falsify"]["calibrated"] == 1


def test_independence_uses_calibrated_weights_after_calibration(tmp_path):
    s = _store(tmp_path)
    # Calibrate a >=10-seeded corpus where falsify & independent-rederivation each
    # uniquely catch -> marginal 0.25 apiece (8 seeded: 2 falsify-only, 2 ir-only, 4 uncaught).
    for i in range(8):
        s.add_verification_eval_item(f"q{i}", "cc", "seeded_error", "fail",
                                     "fail" if i < 4 else "pass")
    s.add_verification_eval_method("qa0", "q0", "falsify", 1, 0)
    s.add_verification_eval_method("qa1", "q1", "falsify", 1, 0)
    s.add_verification_eval_method("qa2", "q2", "independent-rederivation", 1, 1)
    s.add_verification_eval_method("qa3", "q3", "independent-rederivation", 1, 1)
    # Pad to >=10 seeded with uncaught items so calibrated=1.
    for i in range(8, 10):
        s.add_verification_eval_item(f"q{i}", "cc", "seeded_error", "fail", "pass")
    res = s.calibrate_method_weights("cc")
    assert res["calibrated"] == 1
    assert res["weights"]["falsify"] == 0.2  # 2/10
    assert res["weights"]["independent-rederivation"] == 0.2  # 2/10
    # Now an item with those two distinct methods -> calibrated source, weighted = 0.4.
    _round(s, "z1", 1, "falsify", False)
    _round(s, "z1", 2, "independent-rederivation", True)
    stats = s.independence_stats("z1")
    assert stats["weights_source"] == "calibrated"
    assert stats["weighted_convergence"] == 0.4
    assert stats["independent_n"] == 2
    assert stats["machine_anchored_n"] == 1


def _seed_c1(s):
    """A1 fixture corpus 'c1' as a Store-level helper (4 seeded + 2 correct)."""
    items = [
        ("s1", "c1", "seeded_error", "fail", "fail"),
        ("s2", "c1", "seeded_error", "fail", "fail"),
        ("s3", "c1", "seeded_error", "fail", "fail"),
        ("s4", "c1", "seeded_error", "fail", "pass"),
        ("c1i", "c1", "correct", "pass", "pass"),
        ("c2i", "c1", "correct", "pass", "fail"),
    ]
    for id_, corpus, kind, intended, produced in items:
        s.add_verification_eval_item(id_, corpus, kind, intended, produced)
    methods = [
        ("m1", "s1", "falsify", 1, 0),
        ("m2", "s2", "independent-rederivation", 1, 1),
        ("m3", "s3", "falsify", 1, 0),
        ("m4", "s3", "sensitivity-sweep", 1, 1),
        ("m5", "s4", "falsify", 0, 0),
    ]
    for id_, item_id, method, caught, ma in methods:
        s.add_verification_eval_method(id_, item_id, method, caught, ma)
