# tests/test_cli_verification_eval.py
import json
import sqlite3
from overseer.store import Store
from tests.test_cli_core import _run


def _seed_fixture(db):
    """Worked fixture from the A1 brief (corpus 'c1')."""
    Store(db)
    # Items: 4 seeded + 2 correct.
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
        assert rc == 0
    # Per-method rows.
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
        assert rc == 0


def test_eval_record_writes_item(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verification-eval-record", "--db", db, "--id", "x1",
        "--corpus-id", "c1", "--kind", "seeded_error",
        "--intended-verdict", "fail", "--produced-verdict", "fail",
    ])
    assert rc == 0
    assert json.loads(out)["id"] == "x1"
    row = sqlite3.connect(db).execute(
        "SELECT corpus_id, kind, intended_verdict, produced_verdict "
        "FROM verification_eval_item WHERE id='x1'").fetchone()
    assert row == ("c1", "seeded_error", "fail", "fail")


def test_eval_method_record_writes_row(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verification-eval-method-record", "--db", db, "--id", "m1",
        "--item-id", "x1", "--method", "falsify",
        "--caught", "1", "--machine-anchored", "0",
    ])
    assert rc == 0
    assert json.loads(out)["id"] == "m1"
    row = sqlite3.connect(db).execute(
        "SELECT item_id, method, caught, machine_anchored "
        "FROM verification_eval_method WHERE id='m1'").fetchone()
    assert row == ("x1", "falsify", 1, 0)


def test_eval_report_exact_math(tmp_path):
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-eval-report", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    rep = json.loads(out)
    assert rep["n_seeded"] == 4
    assert rep["n_correct"] == 2
    assert rep["true_catch_rate"] == 0.75
    assert rep["false_positive_rate"] == 0.5
    assert rep["machine_anchored_catch_rate"] == 0.5  # s2, s3
    assert rep["claude_only_catch_rate"] == 0.25  # s1 only

    pm = {m["method"]: m for m in rep["per_method"]}
    assert pm["falsify"]["detection_rate"] == 0.5
    assert pm["falsify"]["marginal_detection_rate"] == 0.25  # s1 only (s3 has 2 methods)
    assert pm["sensitivity-sweep"]["detection_rate"] == 0.25
    assert pm["sensitivity-sweep"]["marginal_detection_rate"] == 0.0  # s3 shared
    assert pm["independent-rederivation"]["detection_rate"] == 0.25
    assert pm["independent-rederivation"]["marginal_detection_rate"] == 0.25  # s2 only


def test_eval_report_empty_corpus_all_none(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["verification-eval-report", "--db", db, "--corpus-id", "nope"])
    assert rc == 0
    rep = json.loads(out)
    assert rep["n_seeded"] == 0
    assert rep["n_correct"] == 0
    assert rep["true_catch_rate"] is None
    assert rep["false_positive_rate"] is None
    assert rep["machine_anchored_catch_rate"] is None
    assert rep["claude_only_catch_rate"] is None
    assert rep["per_method"] == []


def test_eval_report_corpus_scoping(tmp_path):
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    # Add an unrelated item in another corpus; c1 report must be unchanged.
    _run([
        "verification-eval-record", "--db", db, "--id", "other",
        "--corpus-id", "c2", "--kind", "seeded_error",
        "--intended-verdict", "fail", "--produced-verdict", "pass",
    ])
    rc, out = _run(["verification-eval-report", "--db", db, "--corpus-id", "c1"])
    rep = json.loads(out)
    assert rep["n_seeded"] == 4
    assert rep["true_catch_rate"] == 0.75


def test_independence_weights_cli_writes_calibrated_weights(tmp_path):
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["independence-weights", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    res = json.loads(out)
    assert res["n_seeded"] == 4
    assert res["calibrated"] == 0  # 4 < CALIBRATION_MIN_N
    # weight == measured marginal_detection_rate, verbatim.
    assert res["weights"]["falsify"] == 0.25
    assert res["weights"]["independent-rederivation"] == 0.25
    assert res["weights"]["sensitivity-sweep"] == 0.0
    # Persisted to method_weights.
    rows = {r[0]: r[1] for r in sqlite3.connect(db).execute(
        "SELECT method, weight FROM method_weights")}
    assert rows["falsify"] == 0.25


def _seed_ten(db, corpus="big"):
    """Seed >=CALIBRATION_MIN_N seeded items (all caught) for adequacy tests."""
    Store(db)
    for n in range(10):
        rc, _ = _run([
            "verification-eval-record", "--db", db, "--id", f"b{n}",
            "--corpus-id", corpus, "--kind", "seeded_error",
            "--intended-verdict", "fail", "--produced-verdict", "fail",
        ])
        assert rc == 0


def test_eval_report_wilson_ci_and_adequacy(tmp_path):
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["verification-eval-report", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    rep = json.loads(out)
    # true_catch_rate CI: caught=3, n_seeded=4 -> ~[0.301, 0.954].
    ci = rep["true_catch_rate_ci"]
    assert ci is not None
    assert abs(ci[0] - 0.301) < 0.005
    assert abs(ci[1] - 0.954) < 0.005
    # false_positive_rate CI present (fp=1, n_correct=2).
    assert rep["false_positive_rate_ci"] is not None
    assert 0.0 <= rep["false_positive_rate_ci"][0] <= rep["false_positive_rate_ci"][1] <= 1.0
    # n_seeded=4 < CALIBRATION_MIN_N -> not adequate.
    assert rep["adequate"] is False
    # per_method marginal_ci: falsify marginal 0.25 -> Wilson on k=1, n=4.
    pm = {m["method"]: m for m in rep["per_method"]}
    fci = pm["falsify"]["marginal_ci"]
    assert fci is not None
    # k=1, n=4 Wilson ~ [0.045, 0.699].
    assert abs(fci[0] - 0.045) < 0.01
    assert abs(fci[1] - 0.699) < 0.01
    # Existing keys preserved.
    assert rep["true_catch_rate"] == 0.75
    assert pm["falsify"]["marginal_detection_rate"] == 0.25


def test_eval_report_adequate_when_enough_seeded(tmp_path):
    db = str(tmp_path / "o.db")
    _seed_ten(db)
    rc, out = _run(["verification-eval-report", "--db", db, "--corpus-id", "big"])
    assert rc == 0
    rep = json.loads(out)
    assert rep["n_seeded"] == 10
    assert rep["adequate"] is True


def test_eval_report_empty_corpus_ci_none(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["verification-eval-report", "--db", db, "--corpus-id", "nope"])
    rep = json.loads(out)
    assert rep["true_catch_rate_ci"] is None
    assert rep["false_positive_rate_ci"] is None
    assert rep["adequate"] is False


def test_independence_weights_per_method_ci_and_adequacy(tmp_path):
    db = str(tmp_path / "o.db")
    _seed_fixture(db)
    rc, out = _run(["independence-weights", "--db", db, "--corpus-id", "c1"])
    assert rc == 0
    res = json.loads(out)
    # Backward-compat keys preserved.
    assert res["calibrated"] == 0
    assert res["weights"]["falsify"] == 0.25
    # New: top-level adequacy.
    assert res["adequate"] is False
    # New: per_method list carrying ci + n_seeded.
    pm = {m["method"]: m for m in res["per_method"]}
    assert pm["falsify"]["weight"] == 0.25
    assert pm["falsify"]["n_seeded"] == 4
    assert pm["falsify"]["marginal_detection_rate"] == 0.25
    fci = pm["falsify"]["ci"]
    assert fci is not None  # Wilson on k=1, n=4
    assert abs(fci[0] - 0.045) < 0.01
    assert abs(fci[1] - 0.699) < 0.01


def test_independence_weights_adequate_when_enough_seeded(tmp_path):
    db = str(tmp_path / "o.db")
    _seed_ten(db)
    rc, out = _run(["independence-weights", "--db", db, "--corpus-id", "big"])
    res = json.loads(out)
    assert res["n_seeded"] == 10
    assert res["calibrated"] == 1
    assert res["adequate"] is True
