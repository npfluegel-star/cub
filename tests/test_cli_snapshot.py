"""Tests for metric_snapshots store (migration v10) and _compute_snapshot_metrics helper."""
import io
import json
import sqlite3
import contextlib
import pytest
from overseer.store import Store
from overseer import cli
from overseer.cli import _compute_snapshot_metrics


# ── helpers ───────────────────────────────────────────────────────────────────

def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _seed_store(db_path):
    """Seed a store with known, deterministic data for round-trip testing."""
    store = Store(str(db_path))

    # Two passed jobs: j1 with 2 iters, j2 with 4 iters → median = 3.0
    store.create_job("j1", "/fake/brief.yaml", "goal j1", "/wt/j1", "cub/j1", "abc", 5)
    store.update_job_status("j1", "passed")
    store.add_iteration("j1", 1, "", "pass", "ok", "sha1a", confidence=0.7)
    store.add_iteration("j1", 2, "", "pass", "ok", "sha1b", confidence=0.9)

    store.create_job("j2", "/fake/brief.yaml", "goal j2", "/wt/j2", "cub/j2", "abc", 5)
    store.update_job_status("j2", "passed")
    store.add_iteration("j2", 1, "", "pass", "ok", "sha2a", confidence=0.5)
    store.add_iteration("j2", 2, "", "pass", "ok", "sha2b", confidence=0.6)
    store.add_iteration("j2", 3, "", "pass", "ok", "sha2c", confidence=0.7)
    store.add_iteration("j2", 4, "", "pass", "ok", "sha2d", confidence=0.8)

    # One escalated job
    store.create_job("j3", "/fake/brief.yaml", "goal j3", "/wt/j3", "cub/j3", "abc", 5)
    store.update_job_status("j3", "escalated")

    # Calibration: agreement=0.88, n_gold=10
    store.set_agreement(0.88, 10)

    # One active principle
    store.add_principle("p1", "Be precise", "general")

    # Two crosscheck rows: one diverged+adjudicated critic_right, one diverged+pending
    store.add_crosscheck("cc1", "ctx", "art", "pass", "fail", agree=0)
    store.adjudicate_crosscheck("cc1", "critic_right")
    store.add_crosscheck("cc2", "ctx", "art", "pass", "fail", agree=0)

    return store


# ── v10 schema tests ───────────────────────────────────────────────────────────

def test_v10_migration_creates_table(tmp_path):
    """Opening Store creates the metric_snapshots table via migration v10."""
    db = str(tmp_path / "m10.db")
    Store(db)
    conn = sqlite3.connect(db)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "metric_snapshots" in tables


def test_v10_columns_present(tmp_path):
    """metric_snapshots has exactly the required columns (PRAGMA table_info)."""
    db = str(tmp_path / "cols.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(metric_snapshots)").fetchall()}
    expected = {
        "id", "created_at", "agreement", "n_gold", "audit_rate",
        "critic_precision", "critic_value_rate", "principles_count",
        "jobs_passed", "jobs_total", "median_iters_to_done",
    }
    assert expected <= cols


def test_v10_in_migrations_table(tmp_path):
    """Version 10 is recorded in schema_migrations after Store init."""
    db = str(tmp_path / "v10.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert 10 in versions


# ── add_snapshot / list_snapshots round-trip ──────────────────────────────────

def test_add_snapshot_and_retrieve(tmp_path):
    """add_snapshot inserts a row; list_snapshots retrieves it with correct values."""
    store = Store(str(tmp_path / "snap.db"))
    store.add_snapshot(
        id="s1",
        agreement=0.88,
        n_gold=10,
        audit_rate=0.05,
        critic_precision=0.75,
        critic_value_rate=0.90,
        principles_count=5,
        jobs_passed=3,
        jobs_total=7,
        median_iters_to_done=2.5,
    )
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    s = snaps[0]
    assert s["id"] == "s1"
    assert s["agreement"] == pytest.approx(0.88)
    assert s["n_gold"] == 10
    assert s["audit_rate"] == pytest.approx(0.05)
    assert s["critic_precision"] == pytest.approx(0.75)
    assert s["critic_value_rate"] == pytest.approx(0.90)
    assert s["principles_count"] == 5
    assert s["jobs_passed"] == 3
    assert s["jobs_total"] == 7
    assert s["median_iters_to_done"] == pytest.approx(2.5)
    assert s["created_at"] > 0  # stamped with time.time()


def test_list_snapshots_ordered_asc(tmp_path):
    """list_snapshots returns rows ordered by created_at ASC."""
    import time
    store = Store(str(tmp_path / "order.db"))
    store.add_snapshot("s1", 0.80, 5, 0.1, None, None, 1, 1, 2, 1.0)
    time.sleep(0.01)
    store.add_snapshot("s2", 0.85, 8, 0.05, None, None, 2, 2, 3, 2.0)
    time.sleep(0.01)
    store.add_snapshot("s3", 0.90, 12, 0.05, 0.7, 0.9, 3, 3, 4, 3.0)

    snaps = store.list_snapshots()
    assert [s["id"] for s in snaps] == ["s1", "s2", "s3"]


def test_list_snapshots_limit(tmp_path):
    """list_snapshots(limit=N) returns the last N rows (most recent) in ASC order."""
    import time
    store = Store(str(tmp_path / "limit.db"))
    for i in range(5):
        store.add_snapshot(f"s{i}", 0.80 + i * 0.01, i, 0.1, None, None, i, i, i + 1, float(i))
        time.sleep(0.01)

    snaps = store.list_snapshots(limit=3)
    assert len(snaps) == 3
    # Should be the last 3: s2, s3, s4 (ASC order)
    assert [s["id"] for s in snaps] == ["s2", "s3", "s4"]


def test_list_snapshots_limit_none_returns_all(tmp_path):
    """list_snapshots(limit=None) returns all rows."""
    store = Store(str(tmp_path / "all.db"))
    for i in range(4):
        store.add_snapshot(f"s{i}", 0.80, i, 0.1, None, None, i, i, i + 1, float(i))
    snaps = store.list_snapshots(limit=None)
    assert len(snaps) == 4


def test_list_snapshots_empty(tmp_path):
    """list_snapshots on empty DB returns empty list, no crash."""
    store = Store(str(tmp_path / "empty.db"))
    assert store.list_snapshots() == []


# ── _compute_snapshot_metrics tests ───────────────────────────────────────────

EXPECTED_KEYS = {
    "agreement", "n_gold", "audit_rate", "critic_precision", "critic_value_rate",
    "principles_count", "jobs_passed", "jobs_total", "median_iters_to_done",
    "memory_count", "active_grade_fraction", "selfplay_blindspots",
    "calibration_ece", "calibration_method", "policy_lift",
}


def test_compute_snapshot_metrics_returns_exact_keys(tmp_path):
    """_compute_snapshot_metrics returns exactly the required keys (including active_grade_fraction)."""
    store = _seed_store(tmp_path / "keys.db")
    result = _compute_snapshot_metrics(store)
    assert set(result.keys()) == EXPECTED_KEYS


def test_compute_snapshot_metrics_values_match_cub_metrics(tmp_path):
    """Values from _compute_snapshot_metrics match cub metrics --json for the same store."""
    db = str(tmp_path / "match.db")
    store = _seed_store(tmp_path / "match.db")

    # Call the helper directly
    snap = _compute_snapshot_metrics(store)

    # Run cub metrics --json on the same DB
    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    # n_gold (the blended autonomy.agreement key was removed; snapshot keeps legacy agreement)
    assert "agreement" not in data["autonomy"]
    assert snap["n_gold"] == data["autonomy"]["n_gold"]

    # audit_rate
    assert snap["audit_rate"] == pytest.approx(data["autonomy"]["audit_rate"])

    # critic precision and value_rate
    assert snap["critic_precision"] == pytest.approx(data["critic"]["precision"])
    assert snap["critic_value_rate"] == pytest.approx(data["critic"]["value_rate"])

    # jobs
    assert snap["jobs_passed"] == data["jobs"]["by_status"].get("passed", 0)
    assert snap["jobs_total"] == data["jobs"]["total"]

    # median_iters_to_done
    assert snap["median_iters_to_done"] == pytest.approx(data["iterations_to_done"]["median"])


def test_compute_snapshot_metrics_no_calibration(tmp_path):
    """With no calibration: agreement=None, n_gold=None, audit_rate≈1/3."""
    store = Store(str(tmp_path / "nocal.db"))
    result = _compute_snapshot_metrics(store)
    assert result["agreement"] is None
    assert result["n_gold"] is None
    assert result["audit_rate"] == pytest.approx(1 / 3)


def test_compute_snapshot_metrics_no_jobs(tmp_path):
    """With no jobs: jobs_passed=0, jobs_total=0, median_iters_to_done=None (no data)."""
    store = Store(str(tmp_path / "nojobs.db"))
    result = _compute_snapshot_metrics(store)
    assert result["jobs_passed"] == 0
    assert result["jobs_total"] == 0
    assert result["median_iters_to_done"] is None


def test_compute_snapshot_metrics_principles_count(tmp_path):
    """principles_count counts only active principles."""
    store = Store(str(tmp_path / "prn.db"))
    store.add_principle("p1", "Principle 1", "general")
    store.add_principle("p2", "Principle 2", "general")
    store.retire_principle("p2")

    result = _compute_snapshot_metrics(store)
    assert result["principles_count"] == 1  # only p1 is active


def test_compute_snapshot_metrics_no_crosscheck(tmp_path):
    """With no crosscheck rows: critic_precision=None, critic_value_rate=None."""
    store = Store(str(tmp_path / "nocc.db"))
    result = _compute_snapshot_metrics(store)
    assert result["critic_precision"] is None
    assert result["critic_value_rate"] is None


# ── cub snapshot CLI tests ─────────────────────────────────────────────────────

def test_cub_snapshot_inserts_row(tmp_path):
    """cub snapshot --db <db> inserts a row and returns it with id + created_at + 10 signals."""
    db = str(tmp_path / "snap_cli.db")
    store = _seed_store(tmp_path / "snap_cli.db")

    rc, out = _run(["snapshot", "--db", db])
    assert rc == 0
    data = json.loads(out)

    # Must have an id and created_at
    assert "id" in data
    assert data.get("created_at", 0) > 0

    # Must include all 10 signals (including memory_count)
    for key in ("agreement", "n_gold", "audit_rate", "critic_precision",
                 "critic_value_rate", "principles_count", "jobs_passed",
                 "jobs_total", "median_iters_to_done", "memory_count"):
        assert key in data, f"missing key: {key}"

    # Values must match what _compute_snapshot_metrics returns for the same store
    expected = _compute_snapshot_metrics(store)
    assert data["agreement"] == pytest.approx(expected["agreement"])
    assert data["n_gold"] == expected["n_gold"]
    assert data["audit_rate"] == pytest.approx(expected["audit_rate"])
    assert data["jobs_passed"] == expected["jobs_passed"]
    assert data["jobs_total"] == expected["jobs_total"]
    assert data["principles_count"] == expected["principles_count"]
    assert data["median_iters_to_done"] == pytest.approx(expected["median_iters_to_done"])
    assert data["memory_count"] == expected["memory_count"]

    # Row must be persisted in the store
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["id"] == data["id"]


def test_cub_snapshot_multiple_inserts(tmp_path):
    """Each call to cub snapshot creates a new distinct row."""
    db = str(tmp_path / "multi.db")
    Store(db)  # initialise schema
    _run(["snapshot", "--db", db])
    _run(["snapshot", "--db", db])
    store = Store(db)
    snaps = store.list_snapshots()
    assert len(snaps) == 2
    assert snaps[0]["id"] != snaps[1]["id"]


# ── cub trend CLI tests ────────────────────────────────────────────────────────

def _seed_trend_store(db_path, snapshots):
    """Insert raw snapshots into the store for trend testing.

    snapshots: list of dicts with 9 signal keys (Nones allowed).
    """
    import time as _time
    store = Store(str(db_path))
    for i, s in enumerate(snapshots):
        snap_id = f"ts{i}"
        store.add_snapshot(
            id=snap_id,
            agreement=s.get("agreement"),
            n_gold=s.get("n_gold"),
            audit_rate=s.get("audit_rate"),
            critic_precision=s.get("critic_precision"),
            critic_value_rate=s.get("critic_value_rate"),
            principles_count=s.get("principles_count"),
            jobs_passed=s.get("jobs_passed"),
            jobs_total=s.get("jobs_total"),
            median_iters_to_done=s.get("median_iters_to_done"),
        )
        _time.sleep(0.01)  # ensure distinct created_at ordering
    return store


def test_cub_trend_empty_db(tmp_path):
    """With no snapshots: n_snapshots=0, empty signals dict, no crash."""
    db = str(tmp_path / "empty_trend.db")
    Store(db)  # init schema

    rc, out = _run(["trend", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["n_snapshots"] == 0
    assert data["signals"] == {}
    assert data["span_seconds"] == 0


def test_cub_trend_improving_series(tmp_path):
    """Improving series: agreement up, audit_rate down, principles up, median_iters down → improving=True."""
    db_path = tmp_path / "improving.db"
    snapshots = [
        {
            "agreement": 0.70, "n_gold": 5, "audit_rate": 0.333, "critic_precision": 0.5,
            "critic_value_rate": 0.6, "principles_count": 1, "jobs_passed": 2, "jobs_total": 4,
            "median_iters_to_done": 5.0,
        },
        {
            "agreement": 0.85, "n_gold": 10, "audit_rate": 0.125, "critic_precision": 0.7,
            "critic_value_rate": 0.8, "principles_count": 3, "jobs_passed": 5, "jobs_total": 7,
            "median_iters_to_done": 3.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["n_snapshots"] == 2
    sigs = data["signals"]

    # Higher-is-better signals that went up → improving
    assert sigs["agreement"]["improving"] is True
    assert sigs["agreement"]["delta"] == pytest.approx(0.15, abs=1e-6)

    # Lower-is-better signals that went down → improving
    assert sigs["audit_rate"]["improving"] is True
    assert sigs["audit_rate"]["delta"] < 0

    assert sigs["median_iters_to_done"]["improving"] is True
    assert sigs["median_iters_to_done"]["delta"] < 0

    # principles_count went up → improving
    assert sigs["principles_count"]["improving"] is True

    # pass_rate: 2/4=0.5 → 5/7≈0.714 → improving
    assert sigs["pass_rate"]["improving"] is True


def test_cub_trend_declining_series(tmp_path):
    """Declining series → all relevant improving flags are False."""
    db_path = tmp_path / "declining.db"
    snapshots = [
        {
            "agreement": 0.90, "n_gold": 12, "audit_rate": 0.05, "critic_precision": 0.8,
            "critic_value_rate": 0.9, "principles_count": 5, "jobs_passed": 8, "jobs_total": 10,
            "median_iters_to_done": 2.0,
        },
        {
            "agreement": 0.70, "n_gold": 12, "audit_rate": 0.333, "critic_precision": 0.5,
            "critic_value_rate": 0.6, "principles_count": 3, "jobs_passed": 4, "jobs_total": 10,
            "median_iters_to_done": 5.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    assert sigs["agreement"]["improving"] is False
    assert sigs["audit_rate"]["improving"] is False
    assert sigs["median_iters_to_done"]["improving"] is False
    assert sigs["principles_count"]["improving"] is False
    assert sigs["pass_rate"]["improving"] is False


def test_cub_trend_null_signal_fewer_than_2_points(tmp_path):
    """A signal with fewer than 2 non-null data points → delta=null, improving=null (n/a)."""
    db_path = tmp_path / "nullsig.db"
    # Only one snapshot → no trend possible
    snapshots = [
        {
            "agreement": 0.85, "n_gold": 5, "audit_rate": 0.05,
            "critic_precision": None, "critic_value_rate": None,  # null signals
            "principles_count": 2, "jobs_passed": 3, "jobs_total": 5,
            "median_iters_to_done": 2.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    # All signals have < 2 non-null points (only 1 snapshot)
    for sig in ("agreement", "audit_rate", "critic_precision", "critic_value_rate",
                 "principles_count", "median_iters_to_done", "pass_rate"):
        assert sigs[sig]["delta"] is None, f"expected delta=null for {sig}"
        assert sigs[sig]["improving"] is None, f"expected improving=null for {sig}"


def test_cub_trend_null_values_across_snapshots(tmp_path):
    """Signals that are null in all snapshots stay null even with 2 snapshots."""
    db_path = tmp_path / "nullall.db"
    snapshots = [
        {
            "agreement": 0.7, "n_gold": 5, "audit_rate": 0.1,
            "critic_precision": None, "critic_value_rate": None,
            "principles_count": 1, "jobs_passed": 1, "jobs_total": 2,
            "median_iters_to_done": 3.0,
        },
        {
            "agreement": 0.8, "n_gold": 8, "audit_rate": 0.05,
            "critic_precision": None, "critic_value_rate": None,
            "principles_count": 2, "jobs_passed": 2, "jobs_total": 3,
            "median_iters_to_done": 2.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    sigs = json.loads(out)["signals"]

    # critic_precision and critic_value_rate are null in both → still n/a
    assert sigs["critic_precision"]["delta"] is None
    assert sigs["critic_value_rate"]["delta"] is None

    # agreement has 2 non-null points → has trend
    assert sigs["agreement"]["delta"] == pytest.approx(0.1, abs=1e-6)
    assert sigs["agreement"]["improving"] is True


def test_cub_trend_last_flag(tmp_path):
    """--last N limits to the last N snapshots."""
    db_path = tmp_path / "last.db"
    snapshots = [
        {"agreement": 0.60, "n_gold": 5, "audit_rate": 0.3, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 1, "jobs_passed": 1, "jobs_total": 2,
         "median_iters_to_done": 5.0},
        {"agreement": 0.70, "n_gold": 6, "audit_rate": 0.2, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 2, "jobs_passed": 2, "jobs_total": 3,
         "median_iters_to_done": 4.0},
        {"agreement": 0.80, "n_gold": 8, "audit_rate": 0.1, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 3, "jobs_passed": 3, "jobs_total": 4,
         "median_iters_to_done": 3.0},
    ]
    _seed_trend_store(db_path, snapshots)

    # With --last 2, only the last 2 snapshots (0.70→0.80) are used
    rc, out = _run(["trend", "--db", str(db_path), "--last", "2", "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["n_snapshots"] == 2
    sigs = data["signals"]
    assert sigs["agreement"]["first"] == pytest.approx(0.70, abs=1e-6)
    assert sigs["agreement"]["latest"] == pytest.approx(0.80, abs=1e-6)


def test_cub_trend_text_output(tmp_path):
    """Without --json, trend produces a human-readable text block."""
    db_path = tmp_path / "text.db"
    snapshots = [
        {"agreement": 0.70, "n_gold": 5, "audit_rate": 0.3, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 1, "jobs_passed": 1, "jobs_total": 2,
         "median_iters_to_done": 5.0},
        {"agreement": 0.85, "n_gold": 8, "audit_rate": 0.05, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 3, "jobs_passed": 3, "jobs_total": 4,
         "median_iters_to_done": 3.0},
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path)])
    assert rc == 0
    assert "Self-improvement trend" in out
    assert "2 snapshot" in out
    # Improving signals get checkmark
    assert "✓" in out
    # n/a signals should appear for null ones
    assert "n/a" in out or "n-a" in out or "n/a" in out


def test_cub_trend_median_iters_none_in_both_snapshots(tmp_path):
    """Two snapshots both with median_iters_to_done=None → trend delta=null, improving=null (not delta=0)."""
    db_path = tmp_path / "no_passed.db"
    # Both snapshots have no passed jobs → median_iters_to_done=None
    snapshots = [
        {
            "agreement": 0.70, "n_gold": 5, "audit_rate": 0.333, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 1, "jobs_passed": 0, "jobs_total": 2,
            "median_iters_to_done": None,
        },
        {
            "agreement": 0.80, "n_gold": 8, "audit_rate": 0.125, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 2, "jobs_passed": 0, "jobs_total": 3,
            "median_iters_to_done": None,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    # median_iters_to_done: all values are None → fewer than 2 non-null points → null/"n/a"
    assert sigs["median_iters_to_done"]["delta"] is None, (
        "expected delta=null for median_iters_to_done when all snapshots have no passed jobs"
    )
    assert sigs["median_iters_to_done"]["improving"] is None, (
        "expected improving=null for median_iters_to_done when all snapshots have no passed jobs"
    )

    # Text output must show n/a for median_iters_to_done, no crash, no delta=0
    rc2, out2 = _run(["trend", "--db", str(db_path)])
    assert rc2 == 0
    # Should contain n/a for median_iters_to_done (not a numeric delta of 0)
    assert "n/a" in out2


# ── cub trend regression detection tests ─────────────────────────────────────

def test_trend_regression_declining_series(tmp_path):
    """Declining series: agreement drops + audit_rate rises → regressing=True with those signals in regressions."""
    db_path = tmp_path / "reg_declining.db"
    snapshots = [
        {
            "agreement": 0.90, "n_gold": 10, "audit_rate": 0.05, "critic_precision": 0.8,
            "critic_value_rate": 0.9, "principles_count": 5, "jobs_passed": 8, "jobs_total": 10,
            "median_iters_to_done": 2.0,
        },
        {
            "agreement": 0.70, "n_gold": 10, "audit_rate": 0.333, "critic_precision": 0.8,
            "critic_value_rate": 0.9, "principles_count": 5, "jobs_passed": 8, "jobs_total": 10,
            "median_iters_to_done": 2.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)

    assert data["regressing"] is True
    assert "agreement" in data["regressions"]
    assert "audit_rate" in data["regressions"]


def test_trend_regression_improving_series(tmp_path):
    """Improving series → regressing=False, regressions=[]."""
    db_path = tmp_path / "reg_improving.db"
    snapshots = [
        {
            "agreement": 0.70, "n_gold": 5, "audit_rate": 0.333, "critic_precision": 0.5,
            "critic_value_rate": 0.6, "principles_count": 1, "jobs_passed": 2, "jobs_total": 4,
            "median_iters_to_done": 5.0,
        },
        {
            "agreement": 0.85, "n_gold": 10, "audit_rate": 0.125, "critic_precision": 0.7,
            "critic_value_rate": 0.8, "principles_count": 3, "jobs_passed": 5, "jobs_total": 7,
            "median_iters_to_done": 3.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)

    assert data["regressing"] is False
    assert data["regressions"] == []


def test_trend_regression_min_regression_suppresses_small_move(tmp_path):
    """--min-regression 0.5 suppresses a small wrong-way move but flags a large one."""
    db_path = tmp_path / "reg_minreg.db"
    # agreement drops by 0.05 (small), audit_rate rises by 0.30 (large)
    snapshots = [
        {
            "agreement": 0.80, "n_gold": 10, "audit_rate": 0.05, "critic_precision": 0.8,
            "critic_value_rate": 0.9, "principles_count": 5, "jobs_passed": 8, "jobs_total": 10,
            "median_iters_to_done": 2.0,
        },
        {
            "agreement": 0.75, "n_gold": 10, "audit_rate": 0.35, "critic_precision": 0.8,
            "critic_value_rate": 0.9, "principles_count": 5, "jobs_passed": 8, "jobs_total": 10,
            "median_iters_to_done": 2.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    # With --min-regression 0.5: agreement drop 0.05 suppressed, audit_rate rise 0.30 also suppressed
    rc, out = _run(["trend", "--db", str(db_path), "--min-regression", "0.5", "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["regressing"] is False
    assert "agreement" not in data["regressions"]

    # Without threshold (default 0.0): both are flagged
    rc2, out2 = _run(["trend", "--db", str(db_path), "--json"])
    assert rc2 == 0
    data2 = json.loads(out2)
    assert data2["regressing"] is True
    assert "agreement" in data2["regressions"]
    assert "audit_rate" in data2["regressions"]


def test_trend_regression_null_signals_never_regress(tmp_path):
    """Signals with null delta (n/a) never appear in regressions."""
    db_path = tmp_path / "reg_null.db"
    # critic_precision and critic_value_rate are null in both snapshots
    snapshots = [
        {
            "agreement": 0.80, "n_gold": 5, "audit_rate": 0.05,
            "critic_precision": None, "critic_value_rate": None,
            "principles_count": 3, "jobs_passed": 4, "jobs_total": 5,
            "median_iters_to_done": 2.0,
        },
        {
            "agreement": 0.70, "n_gold": 5, "audit_rate": 0.10,
            "critic_precision": None, "critic_value_rate": None,
            "principles_count": 3, "jobs_passed": 4, "jobs_total": 5,
            "median_iters_to_done": 2.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)

    assert "critic_precision" not in data["regressions"]
    assert "critic_value_rate" not in data["regressions"]


def test_trend_regression_empty_db(tmp_path):
    """No snapshots → regressing=False, regressions=[]."""
    db = str(tmp_path / "reg_empty.db")
    Store(db)

    rc, out = _run(["trend", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["regressing"] is False
    assert data["regressions"] == []


def test_trend_regression_text_shows_alert(tmp_path):
    """Text output shows ⚠️ REGRESSING line when signals are regressing."""
    db_path = tmp_path / "reg_text.db"
    snapshots = [
        {
            "agreement": 0.90, "n_gold": 10, "audit_rate": 0.05, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 5, "jobs_passed": 8, "jobs_total": 10,
            "median_iters_to_done": 2.0,
        },
        {
            "agreement": 0.70, "n_gold": 10, "audit_rate": 0.333, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 5, "jobs_passed": 8, "jobs_total": 10,
            "median_iters_to_done": 2.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path)])
    assert rc == 0
    assert "REGRESSING" in out
    assert "agreement" in out
    assert "audit_rate" in out


def test_trend_regression_text_no_regressions(tmp_path):
    """Text output shows 'No regressions.' when all signals are improving or flat."""
    db_path = tmp_path / "reg_text_ok.db"
    snapshots = [
        {
            "agreement": 0.70, "n_gold": 5, "audit_rate": 0.333, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 1, "jobs_passed": 2, "jobs_total": 4,
            "median_iters_to_done": 5.0,
        },
        {
            "agreement": 0.85, "n_gold": 10, "audit_rate": 0.125, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 3, "jobs_passed": 5, "jobs_total": 7,
            "median_iters_to_done": 3.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path)])
    assert rc == 0
    assert "No regressions" in out
    assert "REGRESSING" not in out


def test_trend_regression_existing_json_keys_unchanged(tmp_path):
    """Adding regression fields does not remove existing JSON keys."""
    db_path = tmp_path / "reg_compat.db"
    snapshots = [
        {
            "agreement": 0.80, "n_gold": 5, "audit_rate": 0.1, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 2, "jobs_passed": 3, "jobs_total": 5,
            "median_iters_to_done": 3.0,
        },
        {
            "agreement": 0.85, "n_gold": 8, "audit_rate": 0.05, "critic_precision": None,
            "critic_value_rate": None, "principles_count": 3, "jobs_passed": 4, "jobs_total": 6,
            "median_iters_to_done": 2.0,
        },
    ]
    _seed_trend_store(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)

    # Existing keys must still be present
    assert "n_snapshots" in data
    assert "span_seconds" in data
    assert "signals" in data
    # New keys
    assert "regressing" in data
    assert "regressions" in data


# ── command file + manifest tests ─────────────────────────────────────────────

def test_cub_improve_command_file_exists():
    """cub/commands/cub-improve.md must exist with correct frontmatter."""
    import pathlib
    p = pathlib.Path("cub/commands/cub-improve.md")
    assert p.exists(), "cub/commands/cub-improve.md does not exist"
    body = p.read_text()
    assert "description" in body
    # argument-hint must include [db]
    assert "[db]" in body
    # must run cub snapshot and cub trend
    assert "cub snapshot" in body
    assert "cub trend" in body


def test_manifest_lists_12_commands_including_improve():
    """plugin.json must list 19 commands, including cub-improve."""
    import json, pathlib
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 23 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-improve" in cmd_str, "plugin.json must list cub-improve"


# ── AC1: store.count_memory ───────────────────────────────────────────────────

def test_count_memory_all_projects_empty(tmp_path):
    """count_memory() with no notes returns 0."""
    store = Store(str(tmp_path / "cm_empty.db"))
    assert store.count_memory() == 0


def test_count_memory_all_projects(tmp_path):
    """count_memory() counts active notes across all projects."""
    store = Store(str(tmp_path / "cm_all.db"))
    store.add_memory("proj_a", "decision", "Title A1", "content a1")
    store.add_memory("proj_a", "decision", "Title A2", "content a2")
    store.add_memory("proj_b", "convention", "Title B1", "content b1")
    assert store.count_memory() == 3


def test_count_memory_specific_project(tmp_path):
    """count_memory(project=...) counts only active notes for that project."""
    store = Store(str(tmp_path / "cm_proj.db"))
    store.add_memory("proj_a", "decision", "Title A1", "content a1")
    store.add_memory("proj_a", "decision", "Title A2", "content a2")
    store.add_memory("proj_b", "convention", "Title B1", "content b1")
    assert store.count_memory(project="proj_a") == 2
    assert store.count_memory(project="proj_b") == 1
    assert store.count_memory(project="proj_c") == 0


def test_count_memory_excludes_retired(tmp_path):
    """count_memory() does not count retired notes."""
    store = Store(str(tmp_path / "cm_retired.db"))
    _, created = store.add_memory("proj", "decision", "Title 1", "content 1")
    row2, _ = store.add_memory("proj", "decision", "Title 2", "content 2")
    store.retire_memory(row2["id"])
    # Only note 1 is active
    assert store.count_memory() == 1
    assert store.count_memory(project="proj") == 1


# ── AC2: _compute_snapshot_metrics has memory_count ──────────────────────────

def test_compute_snapshot_metrics_has_memory_count(tmp_path):
    """_compute_snapshot_metrics returns memory_count key."""
    store = Store(str(tmp_path / "sm_mc.db"))
    result = _compute_snapshot_metrics(store)
    assert "memory_count" in result
    assert result["memory_count"] == 0


def test_compute_snapshot_metrics_memory_count_nonzero(tmp_path):
    """memory_count reflects actual active notes in store."""
    store = Store(str(tmp_path / "sm_mc2.db"))
    store.add_memory("proj", "decision", "T1", "c1")
    store.add_memory("proj", "decision", "T2", "c2")
    result = _compute_snapshot_metrics(store)
    assert result["memory_count"] == 2


# ── AC3: migration v14 adds memory_count column ───────────────────────────────

def test_v14_migration_adds_memory_count_column(tmp_path):
    """Migration v14 adds memory_count INTEGER column to metric_snapshots."""
    db = str(tmp_path / "v14.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(metric_snapshots)").fetchall()}
    assert "memory_count" in cols


def test_v14_in_migrations_table(tmp_path):
    """Version 14 is recorded in schema_migrations after Store init."""
    db = str(tmp_path / "v14_mig.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert 14 in versions


def test_add_snapshot_persists_memory_count(tmp_path):
    """add_snapshot with memory_count persists it; list_snapshots returns it."""
    store = Store(str(tmp_path / "mc_snap.db"))
    store.add_snapshot(
        id="s_mc",
        agreement=0.88,
        n_gold=10,
        audit_rate=0.05,
        critic_precision=0.75,
        critic_value_rate=0.90,
        principles_count=5,
        jobs_passed=3,
        jobs_total=7,
        median_iters_to_done=2.5,
        memory_count=42,
    )
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["memory_count"] == 42


def test_add_snapshot_memory_count_default_none(tmp_path):
    """add_snapshot without memory_count defaults to None (backward compat)."""
    store = Store(str(tmp_path / "mc_none.db"))
    store.add_snapshot(
        id="s_none",
        agreement=0.80,
        n_gold=5,
        audit_rate=0.1,
        critic_precision=None,
        critic_value_rate=None,
        principles_count=2,
        jobs_passed=1,
        jobs_total=3,
        median_iters_to_done=2.0,
    )
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["memory_count"] is None


# ── AC4: cub snapshot records memory_count; cub metrics includes it ───────────

def test_cub_snapshot_records_memory_count(tmp_path):
    """cub snapshot persists memory_count in the stored row."""
    db = str(tmp_path / "snap_mc.db")
    store = Store(db)
    store.add_memory("proj", "decision", "T1", "c1")
    store.add_memory("proj", "decision", "T2", "c2")

    rc, out = _run(["snapshot", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert "memory_count" in data
    assert data["memory_count"] == 2

    # Persisted in store
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["memory_count"] == 2


def test_cub_metrics_json_includes_memory_count(tmp_path):
    """cub metrics --json output includes memory_count in the memory block."""
    db = str(tmp_path / "met_mc.db")
    store = Store(db)
    store.add_memory("proj", "decision", "T1", "c1")
    store.add_memory("proj", "decision", "T2", "c2")

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "memory" in data
    assert data["memory"]["memory_count"] == 2


def test_cub_metrics_text_includes_memory_count(tmp_path):
    """cub metrics text output includes memory_count."""
    db = str(tmp_path / "met_mc_text.db")
    store = Store(db)
    store.add_memory("proj", "decision", "T1", "c1")

    rc, out = _run(["metrics", "--db", db])
    assert rc == 0
    assert "memory_count" in out
    assert "1" in out


# ── AC5: trend treats memory_count as higher_is_better=True ──────────────────

def _seed_trend_store_with_memory(db_path, snapshots):
    """Insert snapshots with memory_count for trend testing."""
    import time as _time
    store = Store(str(db_path))
    for i, s in enumerate(snapshots):
        store.add_snapshot(
            id=f"tmc{i}",
            agreement=s.get("agreement"),
            n_gold=s.get("n_gold"),
            audit_rate=s.get("audit_rate"),
            critic_precision=s.get("critic_precision"),
            critic_value_rate=s.get("critic_value_rate"),
            principles_count=s.get("principles_count"),
            jobs_passed=s.get("jobs_passed"),
            jobs_total=s.get("jobs_total"),
            median_iters_to_done=s.get("median_iters_to_done"),
            memory_count=s.get("memory_count"),
        )
        _time.sleep(0.01)
    return store


def test_trend_memory_count_higher_is_better_improving(tmp_path):
    """Rising memory_count → improving=True (higher is better)."""
    db_path = tmp_path / "trend_mc_imp.db"
    snapshots = [
        {"agreement": 0.80, "n_gold": 5, "audit_rate": 0.1, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 2, "jobs_passed": 2, "jobs_total": 4,
         "median_iters_to_done": 3.0, "memory_count": 5},
        {"agreement": 0.85, "n_gold": 8, "audit_rate": 0.05, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 3, "jobs_passed": 3, "jobs_total": 5,
         "median_iters_to_done": 2.0, "memory_count": 12},
    ]
    _seed_trend_store_with_memory(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    assert "memory_count" in sigs
    assert sigs["memory_count"]["improving"] is True
    assert sigs["memory_count"]["delta"] == pytest.approx(7.0)


def test_trend_memory_count_rising_is_not_regression(tmp_path):
    """Rising memory_count must NOT appear in regressions list."""
    db_path = tmp_path / "trend_mc_noreg.db"
    snapshots = [
        {"agreement": 0.80, "n_gold": 5, "audit_rate": 0.1, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 2, "jobs_passed": 2, "jobs_total": 4,
         "median_iters_to_done": 3.0, "memory_count": 3},
        {"agreement": 0.85, "n_gold": 8, "audit_rate": 0.05, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 3, "jobs_passed": 3, "jobs_total": 5,
         "median_iters_to_done": 2.0, "memory_count": 10},
    ]
    _seed_trend_store_with_memory(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "memory_count" not in data["regressions"]


# ── AC6: null-safe for old snapshots (memory_count=None) ─────────────────────

def test_trend_memory_count_null_safe(tmp_path):
    """Old snapshots with memory_count=None are treated as missing data points (no crash)."""
    db_path = tmp_path / "trend_mc_null.db"
    # Snapshots without memory_count (simulating old rows via default None)
    snapshots = [
        {"agreement": 0.70, "n_gold": 5, "audit_rate": 0.3, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 1, "jobs_passed": 1, "jobs_total": 2,
         "median_iters_to_done": 5.0, "memory_count": None},
        {"agreement": 0.80, "n_gold": 8, "audit_rate": 0.1, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 2, "jobs_passed": 2, "jobs_total": 3,
         "median_iters_to_done": 3.0, "memory_count": None},
    ]
    _seed_trend_store_with_memory(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    # memory_count is null in both → fewer than 2 non-null points → null
    assert "memory_count" in sigs
    assert sigs["memory_count"]["delta"] is None
    assert sigs["memory_count"]["improving"] is None
    # Should not appear in regressions
    assert "memory_count" not in data["regressions"]


def test_trend_memory_count_mixed_null_and_value(tmp_path):
    """One old snapshot (null) + one new snapshot (with value): trend available when 2 non-null exist."""
    db_path = tmp_path / "trend_mc_mixed.db"
    snapshots = [
        {"agreement": 0.70, "n_gold": 5, "audit_rate": 0.3, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 1, "jobs_passed": 1, "jobs_total": 2,
         "median_iters_to_done": 5.0, "memory_count": None},
        {"agreement": 0.80, "n_gold": 8, "audit_rate": 0.1, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 2, "jobs_passed": 2, "jobs_total": 3,
         "median_iters_to_done": 3.0, "memory_count": 5},
        {"agreement": 0.85, "n_gold": 10, "audit_rate": 0.05, "critic_precision": None,
         "critic_value_rate": None, "principles_count": 3, "jobs_passed": 3, "jobs_total": 4,
         "median_iters_to_done": 2.0, "memory_count": 10},
    ]
    _seed_trend_store_with_memory(db_path, snapshots)

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    # Two non-null memory_count values: 5 → 10 (improving)
    assert sigs["memory_count"]["improving"] is True
    assert sigs["memory_count"]["delta"] == pytest.approx(5.0)


# ── SP3: selfplay_blindspots metric ──────────────────────────────────────────

def test_compute_snapshot_metrics_has_selfplay_blindspots(tmp_path):
    """SP3: _compute_snapshot_metrics returns selfplay_blindspots key."""
    store = Store(str(tmp_path / "sp_blindspots.db"))
    result = _compute_snapshot_metrics(store)
    assert "selfplay_blindspots" in result, \
        "_compute_snapshot_metrics must include selfplay_blindspots"
    assert result["selfplay_blindspots"] == 0, \
        "selfplay_blindspots must be 0 when no surfaced probes exist"


def test_compute_snapshot_metrics_counts_surfaced_probes(tmp_path):
    """SP3: selfplay_blindspots counts only probes with status='surfaced' AND source='selfplay'."""
    store = Store(str(tmp_path / "sp_surfaced.db"))
    # Add a principle so probes have a valid principle_id
    store.add_principle("p1", "Principle one", "general")
    # Add two surfaced probes tagged as self-play (blind spots found by /cub-selfplay)
    store.add_probe("sp1", "p1", "scenario A", "answer A", "fail", 0,
                    "pass", 0.8, "surfaced", source="selfplay")
    store.add_probe("sp2", "p1", "scenario B", "answer B", "fail", 0,
                    "pass", 0.7, "surfaced", source="selfplay")
    # Add one pending probe (not a self-play blind spot)
    store.add_probe("sp3", "p1", "scenario C", "answer C", "pass", 0,
                    None, 0.0, "pending")

    result = _compute_snapshot_metrics(store)
    assert result["selfplay_blindspots"] == 2, \
        "selfplay_blindspots must count only source='selfplay' surfaced probes (not pending or untagged)"


def test_v24_migration_adds_selfplay_blindspots_column(tmp_path):
    """SP3: migration v24 adds selfplay_blindspots INTEGER column to metric_snapshots."""
    import sqlite3
    db = str(tmp_path / "v24.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(metric_snapshots)").fetchall()}
    assert "selfplay_blindspots" in cols, \
        "migration v24 must add selfplay_blindspots column to metric_snapshots"


def test_v24_in_migrations_table(tmp_path):
    """SP3: version 24 is recorded in schema_migrations after Store init."""
    import sqlite3
    db = str(tmp_path / "v24_mig.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert 24 in versions, "migration v24 must be recorded in schema_migrations"


def test_add_snapshot_persists_selfplay_blindspots(tmp_path):
    """SP3: add_snapshot with selfplay_blindspots persists it; list_snapshots returns it."""
    store = Store(str(tmp_path / "sp_snap.db"))
    store.add_snapshot(
        id="s_sp",
        agreement=0.88,
        n_gold=10,
        audit_rate=0.05,
        critic_precision=0.75,
        critic_value_rate=0.90,
        principles_count=5,
        jobs_passed=3,
        jobs_total=7,
        median_iters_to_done=2.5,
        selfplay_blindspots=3,
    )
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["selfplay_blindspots"] == 3, \
        "selfplay_blindspots must be persisted in the snapshot row"


def test_trend_selfplay_blindspots_lower_is_better_improving(tmp_path):
    """SP3: declining selfplay_blindspots (fewer blind spots) → improving=True (lower is better)."""
    import time as _time
    db_path = tmp_path / "trend_sp_imp.db"
    store = Store(str(db_path))
    store.add_snapshot(
        id="ts0", agreement=0.80, n_gold=5, audit_rate=0.1, critic_precision=None,
        critic_value_rate=None, principles_count=2, jobs_passed=2, jobs_total=4,
        median_iters_to_done=3.0, selfplay_blindspots=8,
    )
    _time.sleep(0.01)
    store.add_snapshot(
        id="ts1", agreement=0.85, n_gold=8, audit_rate=0.05, critic_precision=None,
        critic_value_rate=None, principles_count=3, jobs_passed=3, jobs_total=5,
        median_iters_to_done=2.0, selfplay_blindspots=2,
    )

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    assert "selfplay_blindspots" in sigs, "trend must include selfplay_blindspots signal"
    assert sigs["selfplay_blindspots"]["improving"] is True, \
        "declining selfplay_blindspots must be improving=True (lower is better)"
    assert sigs["selfplay_blindspots"]["delta"] == pytest.approx(-6.0), \
        "delta must be negative (fewer blind spots)"


def test_trend_selfplay_blindspots_rising_is_regression(tmp_path):
    """SP3: rising selfplay_blindspots (more blind spots) → improving=False and in regressions list."""
    import time as _time
    db_path = tmp_path / "trend_sp_reg.db"
    store = Store(str(db_path))
    store.add_snapshot(
        id="ts0", agreement=0.80, n_gold=5, audit_rate=0.1, critic_precision=None,
        critic_value_rate=None, principles_count=2, jobs_passed=2, jobs_total=4,
        median_iters_to_done=3.0, selfplay_blindspots=2,
    )
    _time.sleep(0.01)
    store.add_snapshot(
        id="ts1", agreement=0.85, n_gold=8, audit_rate=0.05, critic_precision=None,
        critic_value_rate=None, principles_count=3, jobs_passed=3, jobs_total=5,
        median_iters_to_done=2.0, selfplay_blindspots=7,
    )

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    assert sigs["selfplay_blindspots"]["improving"] is False, \
        "rising selfplay_blindspots must be improving=False"
    assert "selfplay_blindspots" in data["regressions"], \
        "rising selfplay_blindspots must appear in regressions list"


def test_cub_snapshot_includes_selfplay_blindspots(tmp_path):
    """SP3: cub snapshot CLI must include selfplay_blindspots in its output (source='selfplay' only)."""
    db = str(tmp_path / "snap_sp.db")
    store = Store(db)
    # Seed a surfaced probe tagged as self-play so selfplay_blindspots > 0
    store.add_principle("p1", "Principle", "general")
    store.add_probe("sp1", "p1", "scenario", "answer", "fail", 0, "pass", 0.9, "surfaced",
                    source="selfplay")

    rc, out = _run(["snapshot", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert "selfplay_blindspots" in data, \
        "cub snapshot output must include selfplay_blindspots"
    assert data["selfplay_blindspots"] == 1, \
        "selfplay_blindspots must equal the count of source='selfplay' surfaced probes"


# ── SP3 de-conflation: selfplay_blindspots excludes learn-loop surfaced probes ──

def test_selfplay_blindspots_deconflation(tmp_path):
    """The core fix: selfplay_blindspots counts only source='selfplay' probes.

    Seed one learn-loop surfaced probe (source=None) and one self-play surfaced probe
    (source='selfplay'). selfplay_blindspots must be 1 (not 2).
    """
    store = Store(str(tmp_path / "deconflate.db"))
    store.add_principle("p1", "Principle one", "general")

    # Learn-loop contrast probe set to surfaced (source=None — old behavior, no tag)
    store.add_probe("ll_probe", "p1", "learn-loop scenario", "answer", "fail", 1,
                    "pass", 0.7, "surfaced")  # source defaults to None

    # Self-play probe: tagged distinctly
    store.add_probe("sp_probe", "p1", "self-play scenario", "answer", "fail", 0,
                    "pass", 0.8, "surfaced", source="selfplay")

    result = _compute_snapshot_metrics(store)
    assert result["selfplay_blindspots"] == 1, (
        "selfplay_blindspots must be 1 (only the source='selfplay' probe), "
        "not 2 — learn-loop surfaced probe (source=None) must be excluded"
    )


def test_selfplay_blindspots_source_null_excluded(tmp_path):
    """Existing surfaced probes with source=None are excluded from selfplay_blindspots."""
    store = Store(str(tmp_path / "null_src.db"))
    store.add_principle("p1", "Principle", "general")
    # Several surfaced probes with no source (legacy / learn-loop)
    store.add_probe("a", "p1", "scn_a", "ans_a", "fail", 1, "pass", 0.8, "surfaced")
    store.add_probe("b", "p1", "scn_b", "ans_b", "fail", 1, "pass", 0.7, "surfaced")
    store.add_probe("c", "p1", "scn_c", "ans_c", "fail", 1, "pass", 0.6, "surfaced")

    result = _compute_snapshot_metrics(store)
    assert result["selfplay_blindspots"] == 0, \
        "source=None surfaced probes must not be counted in selfplay_blindspots"


def test_probe_add_cli_with_source(tmp_path):
    """CLI probe-add --source selfplay persists source correctly."""
    import io, contextlib
    from overseer import cli

    db = str(tmp_path / "cli_src.db")
    store = Store(db)
    store.add_principle("p1", "Principle", "general")

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main([
            "probe-add", "--db", db,
            "--id", "cli_sp1",
            "--principle-id", "p1",
            "--scenario", "test scenario",
            "--candidate-answer", "test answer",
            "--intended-verdict", "fail",
            "--reviewer-verdict", "pass",
            "--reviewer-confidence", "0.8",
            "--status", "surfaced",
            "--source", "selfplay",
        ])
    assert rc == 0
    probe = store.get_probe("cli_sp1")
    assert probe["source"] == "selfplay", "CLI --source selfplay must persist source='selfplay'"


def test_probe_add_cli_without_source_defaults_none(tmp_path):
    """CLI probe-add without --source leaves source=None (backward-compat)."""
    import io, contextlib
    from overseer import cli

    db = str(tmp_path / "cli_nosrc.db")
    store = Store(db)
    store.add_principle("p1", "Principle", "general")

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main([
            "probe-add", "--db", db,
            "--id", "cli_nosrc1",
            "--principle-id", "p1",
            "--scenario", "test scenario",
            "--candidate-answer", "test answer",
            "--intended-verdict", "pass",
            "--status", "pending",
        ])
    assert rc == 0
    probe = store.get_probe("cli_nosrc1")
    assert probe["source"] is None, "CLI probe-add without --source must default to source=None"


# ── T1c: calibration_ece + calibration_method in snapshot and trend ───────────

def _seed_calibrator(db):
    """Seed 30 overconfident examples and run calibrate-confidence.
    Returns the calibration row (method, ece_after, etc.).
    """
    import json as _json
    store = Store(db)
    # 30 examples: conf=0.9, only half correct
    for i in range(30):
        human_label = "pass" if i < 15 else "fail"
        store.add_dataset_example(
            f"cc{i}", "ctx", "art", "pass", 0.9, human_label,
            "good", "real_run", held_out=1,
            graded_by="human", human_competence="backed",
        )
    # Run calibrate-confidence via CLI
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(["calibrate-confidence", "--db", db])
    assert rc == 0
    return _json.loads(buf.getvalue()), store


def test_compute_snapshot_metrics_has_calibration_ece(tmp_path):
    """T1c: _compute_snapshot_metrics returns calibration_ece and calibration_method keys."""
    store = Store(str(tmp_path / "cal_snap.db"))
    result = _compute_snapshot_metrics(store)
    assert "calibration_ece" in result
    assert "calibration_method" in result


def test_compute_snapshot_metrics_calibration_ece_null_when_absent(tmp_path):
    """T1c: No calibrator fitted → calibration_ece=None, calibration_method=None."""
    store = Store(str(tmp_path / "no_cal.db"))
    result = _compute_snapshot_metrics(store)
    assert result["calibration_ece"] is None
    assert result["calibration_method"] is None


def test_compute_snapshot_metrics_calibration_ece_set_when_calibrator_present(tmp_path):
    """T1c: After fitting calibrator → calibration_ece = stored ece_after (not null)."""
    db = str(tmp_path / "with_cal.db")
    cal_result, store = _seed_calibrator(db)
    # The calibrator must have been fitted
    assert cal_result["method"] in ("platt", "isotonic"), f"calibrator not fitted: {cal_result}"

    result = _compute_snapshot_metrics(store)
    assert result["calibration_ece"] is not None
    assert result["calibration_ece"] == pytest.approx(cal_result["ece_after"])
    assert result["calibration_method"] == cal_result["method"]


def test_v34_migration_adds_calibration_ece_column(tmp_path):
    """T1c: migration v34 must add calibration_ece and calibration_method columns to metric_snapshots."""
    db = str(tmp_path / "v34.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(metric_snapshots)")}
    assert "calibration_ece" in cols, "migration v34 must add calibration_ece column"
    assert "calibration_method" in cols, "migration v34 must add calibration_method column"


def test_v34_in_migrations_table(tmp_path):
    """T1c: version 34 is recorded in schema_migrations after Store init."""
    db = str(tmp_path / "v34_mig.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert 34 in versions, "migration v34 must be recorded in schema_migrations"


def test_add_snapshot_persists_calibration_ece(tmp_path):
    """T1c: add_snapshot with calibration_ece persists it; list_snapshots returns it."""
    store = Store(str(tmp_path / "cal_ece_snap.db"))
    store.add_snapshot(
        id="s_cal",
        agreement=0.88,
        n_gold=10,
        audit_rate=0.05,
        critic_precision=0.75,
        critic_value_rate=0.90,
        principles_count=5,
        jobs_passed=3,
        jobs_total=7,
        median_iters_to_done=2.5,
        calibration_ece=0.08,
        calibration_method="platt",
    )
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["calibration_ece"] == pytest.approx(0.08)
    assert snaps[0]["calibration_method"] == "platt"


def test_cub_snapshot_captures_calibration_ece(tmp_path):
    """T1c: cub snapshot captures calibration_ece from the stored calibrator."""
    db = str(tmp_path / "snap_cal.db")
    cal_result, store = _seed_calibrator(db)
    assert cal_result["method"] in ("platt", "isotonic")

    rc, out = _run(["snapshot", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert "calibration_ece" in data, "cub snapshot output must include calibration_ece"
    assert "calibration_method" in data, "cub snapshot output must include calibration_method"
    assert data["calibration_ece"] == pytest.approx(cal_result["ece_after"])
    assert data["calibration_method"] == cal_result["method"]

    # Persisted in store
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["calibration_ece"] == pytest.approx(cal_result["ece_after"])


def test_trend_calibration_ece_lower_is_better(tmp_path):
    """T1c: declining calibration_ece → improving=True (lower ECE = better calibrated)."""
    import time as _time
    db_path = tmp_path / "trend_cal.db"
    store = Store(str(db_path))
    store.add_snapshot(
        id="t0", agreement=0.80, n_gold=5, audit_rate=0.1, critic_precision=None,
        critic_value_rate=None, principles_count=2, jobs_passed=2, jobs_total=4,
        median_iters_to_done=3.0, calibration_ece=0.20,
    )
    _time.sleep(0.01)
    store.add_snapshot(
        id="t1", agreement=0.85, n_gold=8, audit_rate=0.05, critic_precision=None,
        critic_value_rate=None, principles_count=3, jobs_passed=3, jobs_total=5,
        median_iters_to_done=2.0, calibration_ece=0.08,
    )

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    assert "calibration_ece" in sigs, "trend must include calibration_ece signal"
    assert sigs["calibration_ece"]["improving"] is True, \
        "declining calibration_ece must be improving=True (lower ECE is better)"
    assert sigs["calibration_ece"]["delta"] == pytest.approx(-0.12)


def test_trend_calibration_ece_rising_is_regression(tmp_path):
    """T1c: rising calibration_ece (worse calibration) → improving=False, in regressions."""
    import time as _time
    db_path = tmp_path / "trend_cal_reg.db"
    store = Store(str(db_path))
    store.add_snapshot(
        id="t0", agreement=0.80, n_gold=5, audit_rate=0.1, critic_precision=None,
        critic_value_rate=None, principles_count=2, jobs_passed=2, jobs_total=4,
        median_iters_to_done=3.0, calibration_ece=0.05,
    )
    _time.sleep(0.01)
    store.add_snapshot(
        id="t1", agreement=0.85, n_gold=8, audit_rate=0.05, critic_precision=None,
        critic_value_rate=None, principles_count=3, jobs_passed=3, jobs_total=5,
        median_iters_to_done=2.0, calibration_ece=0.18,
    )

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    assert sigs["calibration_ece"]["improving"] is False, \
        "rising calibration_ece must be improving=False"
    assert "calibration_ece" in data["regressions"], \
        "rising calibration_ece must appear in regressions list"


def test_trend_calibration_ece_null_safe(tmp_path):
    """T1c: calibration_ece=None in all snapshots → delta=null, no crash."""
    import time as _time
    db_path = tmp_path / "trend_cal_null.db"
    store = Store(str(db_path))
    store.add_snapshot(
        id="t0", agreement=0.80, n_gold=5, audit_rate=0.1, critic_precision=None,
        critic_value_rate=None, principles_count=2, jobs_passed=2, jobs_total=4,
        median_iters_to_done=3.0, calibration_ece=None,
    )
    _time.sleep(0.01)
    store.add_snapshot(
        id="t1", agreement=0.85, n_gold=8, audit_rate=0.05, critic_precision=None,
        critic_value_rate=None, principles_count=3, jobs_passed=3, jobs_total=5,
        median_iters_to_done=2.0, calibration_ece=None,
    )

    rc, out = _run(["trend", "--db", str(db_path), "--json"])
    assert rc == 0
    data = json.loads(out)
    sigs = data["signals"]

    assert "calibration_ece" in sigs
    assert sigs["calibration_ece"]["delta"] is None
    assert sigs["calibration_ece"]["improving"] is None
    assert "calibration_ece" not in data["regressions"]
