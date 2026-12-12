"""Tests for contextual-bandit DATA + POLICY layer (decision_log, policy_value, policy_lift)."""
import io
import json
import random
import sqlite3
import contextlib
import pytest

from overseer.store import Store
from overseer import cli
from overseer.cli import _policy_pick, _compute_snapshot_metrics, MIN_PULLS


# ── helpers ────────────────────────────────────────────────────────────────────

def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


# ── Migration v35: decision_log table ─────────────────────────────────────────

def test_migration_35_creates_decision_log(tmp_path):
    db = str(tmp_path / "m35.db")
    Store(db)
    conn = sqlite3.connect(db)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    assert "decision_log" in tables

    cols = {r[1] for r in conn.execute("PRAGMA table_info(decision_log)").fetchall()}
    expected = {"id", "job_id", "n", "decision_point", "context", "action",
                "outcome", "reward", "created_at"}
    assert expected <= cols, f"missing columns: {expected - cols}"


def test_migration_35_in_schema_migrations(tmp_path):
    db = str(tmp_path / "m35v.db")
    Store(db)
    versions = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT version FROM schema_migrations"
    ).fetchall()}
    assert 35 in versions


# ── Migration v36: policy_value table ─────────────────────────────────────────

def test_migration_36_creates_policy_value(tmp_path):
    db = str(tmp_path / "m36.db")
    Store(db)
    conn = sqlite3.connect(db)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    assert "policy_value" in tables

    cols = {r[1] for r in conn.execute("PRAGMA table_info(policy_value)").fetchall()}
    expected = {"decision_point", "action", "mean_reward", "n", "updated_at"}
    assert expected <= cols, f"missing columns: {expected - cols}"


def test_migration_36_adds_policy_lift_to_metric_snapshots(tmp_path):
    db = str(tmp_path / "m36pf.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(metric_snapshots)"
    ).fetchall()}
    assert "policy_lift" in cols, f"policy_lift missing from metric_snapshots; cols={cols}"


def test_migration_36_in_schema_migrations(tmp_path):
    db = str(tmp_path / "m36v.db")
    Store(db)
    versions = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT version FROM schema_migrations"
    ).fetchall()}
    assert 36 in versions


# ── Store: add_decision_log / set_decision_log_outcome / list_decision_log round-trip ────

def test_add_decision_log_round_trip(tmp_path):
    store = Store(str(tmp_path / "d.db"))
    row = store.add_decision_log(
        id="dec1",
        job_id="j1",
        n=1,
        decision_point="route",
        context={"task_type": "coding"},
        action="specialist",
    )
    assert row["id"] == "dec1"
    assert row["job_id"] == "j1"
    assert row["n"] == 1
    assert row["decision_point"] == "route"
    assert row["context"] == {"task_type": "coding"}
    assert row["action"] == "specialist"
    assert row["outcome"] is None
    assert row["reward"] is None
    assert row["created_at"] is not None


def test_set_decision_log_outcome_backfill(tmp_path):
    store = Store(str(tmp_path / "d.db"))
    store.add_decision_log("dec2", "j1", 1, "check_pattern", {}, "fast")
    store.set_decision_log_outcome("dec2", "passed", 1.0)

    rows = store.list_decision_log()
    dec = next(r for r in rows if r["id"] == "dec2")
    assert dec["outcome"] == "passed"
    assert dec["reward"] == pytest.approx(1.0)


def test_list_decision_log_filter_by_decision_point(tmp_path):
    store = Store(str(tmp_path / "d.db"))
    store.add_decision_log("d1", "j1", 1, "route", {}, "specialist")
    store.add_decision_log("d2", "j1", 2, "high_stakes", {}, "on")
    store.add_decision_log("d3", "j2", 1, "route", {}, "general")

    route_rows = store.list_decision_log(decision_point="route")
    assert len(route_rows) == 2
    assert all(r["decision_point"] == "route" for r in route_rows)


def test_list_decision_log_filter_by_job_id(tmp_path):
    store = Store(str(tmp_path / "d.db"))
    store.add_decision_log("d1", "j1", 1, "route", {}, "specialist")
    store.add_decision_log("d2", "j2", 1, "route", {}, "general")
    store.add_decision_log("d3", "j1", 2, "audit_rate", {}, "high")

    j1_rows = store.list_decision_log(job_id="j1")
    assert len(j1_rows) == 2
    assert all(r["job_id"] == "j1" for r in j1_rows)


def test_list_decision_log_combined_filter(tmp_path):
    store = Store(str(tmp_path / "d.db"))
    store.add_decision_log("d1", "j1", 1, "route", {}, "specialist")
    store.add_decision_log("d2", "j2", 1, "route", {}, "specialist")
    store.add_decision_log("d3", "j1", 2, "high_stakes", {}, "on")

    rows = store.list_decision_log(decision_point="route", job_id="j1")
    assert len(rows) == 1
    assert rows[0]["id"] == "d1"


# ── CLI: decision-log-add / decision-outcome / decision-list ──────────────────

def test_cli_decision_log_add(tmp_path):
    db = str(tmp_path / "c.db")
    ctx_json = json.dumps({"task_type": "research"})
    rc, out = _run([
        "decision-log-add", "--db", db,
        "--id", "dec10",
        "--decision-point", "route",
        "--action", "research-specialist",
        "--job-id", "j99",
        "--n", "3",
        "--context", ctx_json,
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["id"] == "dec10"
    assert data["decision_point"] == "route"
    assert data["action"] == "research-specialist"
    assert data["job_id"] == "j99"
    assert data["n"] == 3
    # O4 merge: provided key preserved; day_of_week+hour also added
    assert data["context"].get("task_type") == "research", f"provided key lost: {data['context']}"
    assert "day_of_week" in data["context"], f"day_of_week missing: {data['context']}"
    assert "hour" in data["context"], f"hour missing: {data['context']}"
    assert data["outcome"] is None
    assert data["reward"] is None


def test_cli_decision_log_add_no_optional(tmp_path):
    db = str(tmp_path / "c.db")
    rc, out = _run([
        "decision-log-add", "--db", db,
        "--id", "dec11",
        "--decision-point", "high_stakes",
        "--action", "on",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["job_id"] is None
    assert data["n"] is None


def test_cli_decision_outcome(tmp_path):
    db = str(tmp_path / "c.db")
    _run(["decision-log-add", "--db", db, "--id", "dec20",
          "--decision-point", "check_pattern", "--action", "fast"])
    rc, out = _run(["decision-outcome", "--db", db,
                    "--id", "dec20", "--outcome", "passed", "--reward", "0.9"])
    assert rc == 0
    data = json.loads(out)
    assert data["outcome"] == "passed"
    assert data["reward"] == pytest.approx(0.9)

    # Verify it was actually stored
    store = Store(db)
    rows = store.list_decision_log()
    dec = next(r for r in rows if r["id"] == "dec20")
    assert dec["reward"] == pytest.approx(0.9)


def test_cli_decision_list_all(tmp_path):
    db = str(tmp_path / "c.db")
    _run(["decision-log-add", "--db", db, "--id", "da1",
          "--decision-point", "route", "--action", "a"])
    _run(["decision-log-add", "--db", db, "--id", "da2",
          "--decision-point", "audit_rate", "--action", "b"])
    rc, out = _run(["decision-list", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert len(data) == 2


def test_cli_decision_list_filter(tmp_path):
    db = str(tmp_path / "c.db")
    _run(["decision-log-add", "--db", db, "--id", "df1",
          "--decision-point", "route", "--action", "a", "--job-id", "j1"])
    _run(["decision-log-add", "--db", db, "--id", "df2",
          "--decision-point", "route", "--action", "b", "--job-id", "j2"])
    _run(["decision-log-add", "--db", db, "--id", "df3",
          "--decision-point", "high_stakes", "--action", "on", "--job-id", "j1"])

    rc, out = _run(["decision-list", "--db", db, "--decision-point", "route"])
    assert rc == 0
    data = json.loads(out)
    assert len(data) == 2

    rc, out = _run(["decision-list", "--db", db, "--job-id", "j1"])
    assert rc == 0
    data = json.loads(out)
    assert len(data) == 2


# ── CLI: policy-update ────────────────────────────────────────────────────────

def _seed_decisions(store, decision_point, actions_rewards):
    """Seed decision_log rows with given (action, reward) pairs and set outcomes."""
    for i, (action, reward) in enumerate(actions_rewards):
        dec_id = f"d_{decision_point}_{action}_{i}"
        store.add_decision_log(dec_id, "j1", i, decision_point, {}, action)
        store.set_decision_log_outcome(dec_id, "passed", reward)


def test_policy_update_aggregates_mean_reward(tmp_path):
    db = str(tmp_path / "pu.db")
    store = Store(db)
    # action A: rewards [0.9, 0.8, 0.85, 0.9, 0.95] → mean ≈ 0.88
    _seed_decisions(store, "route", [
        ("A", 0.9), ("A", 0.8), ("A", 0.85), ("A", 0.9), ("A", 0.95),
        ("B", 0.3), ("B", 0.2), ("B", 0.4),
    ])

    rc, out = _run(["policy-update", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert "updated" in data

    # Verify policy_value rows
    pv = store.list_policy_values(decision_point="route")
    by_action = {r["action"]: r for r in pv}
    assert "A" in by_action and "B" in by_action
    assert by_action["A"]["mean_reward"] == pytest.approx((0.9+0.8+0.85+0.9+0.95)/5, abs=1e-6)
    assert by_action["B"]["mean_reward"] == pytest.approx((0.3+0.2+0.4)/3, abs=1e-6)
    assert by_action["A"]["n"] == 5
    assert by_action["B"]["n"] == 3


def test_policy_update_only_rows_with_reward(tmp_path):
    db = str(tmp_path / "pu2.db")
    store = Store(db)
    store.add_decision_log("no_reward", "j1", 1, "route", {}, "C")  # no reward
    store.add_decision_log("with_reward", "j1", 2, "route", {}, "D")
    store.set_decision_log_outcome("with_reward", "passed", 0.7)

    rc, _ = _run(["policy-update", "--db", db])
    assert rc == 0

    pv = store.list_policy_values(decision_point="route")
    actions = {r["action"] for r in pv}
    assert "D" in actions
    assert "C" not in actions  # no reward → not aggregated


def test_policy_update_decision_point_filter(tmp_path):
    db = str(tmp_path / "pu3.db")
    store = Store(db)
    _seed_decisions(store, "route", [("A", 0.8), ("A", 0.9)])
    _seed_decisions(store, "high_stakes", [("on", 0.5), ("off", 0.3)])

    rc, out = _run(["policy-update", "--db", db, "--decision-point", "route"])
    assert rc == 0
    data = json.loads(out)
    updated_dps = {u["decision_point"] for u in data["updated"]}
    assert updated_dps == {"route"}


# ── CLI: policy-recommend ─────────────────────────────────────────────────────

def _setup_policy(store, decision_point, actions_rewards):
    """Seed decisions + populate policy_value directly."""
    _seed_decisions(store, decision_point, actions_rewards)
    # Manually compute and upsert
    from collections import defaultdict
    buckets: dict = defaultdict(list)
    for action, reward in actions_rewards:
        buckets[action].append(reward)
    for action, rewards in buckets.items():
        store.upsert_policy_value(decision_point, action, sum(rewards)/len(rewards), len(rewards))


def test_policy_recommend_exploit_best_action(tmp_path):
    """With seeded rng forcing exploit (no epsilon-explore), best action is recommended."""
    db = str(tmp_path / "pr.db")
    store = Store(db)
    # action A: mean ~0.9, n=5 (>= MIN_PULLS) → should be recommended
    # action B: mean ~0.3, n=5
    _setup_policy(store, "route", [
        ("A", 0.9), ("A", 0.8), ("A", 0.85), ("A", 0.9), ("A", 0.95),
        ("B", 0.3), ("B", 0.2), ("B", 0.4), ("B", 0.3), ("B", 0.35),
    ])

    # Test deterministically using _policy_pick directly with seeded rng
    values = [
        {"action": "A", "mean_reward": (0.9+0.8+0.85+0.9+0.95)/5, "n": 5},
        {"action": "B", "mean_reward": (0.3+0.2+0.4+0.3+0.35)/5, "n": 5},
    ]
    # epsilon=0 → never explore randomly; all n >= MIN_PULLS → no under-sampled
    rng = random.Random(42)
    result = _policy_pick(values, epsilon=0.0, rng=rng)
    assert result["recommended_action"] == "A"
    assert result["should_explore"] is False
    assert "exploit" in result["reason"]


def test_policy_recommend_should_explore_when_under_sampled(tmp_path):
    """should_explore=True when any action has n < MIN_PULLS."""
    values = [
        {"action": "A", "mean_reward": 0.9, "n": 5},
        {"action": "B", "mean_reward": 0.3, "n": MIN_PULLS - 1},  # under-sampled
    ]
    rng = random.Random(42)
    result = _policy_pick(values, epsilon=0.0, rng=rng)
    assert result["should_explore"] is True
    assert "under-sampled" in result["reason"]
    # Still returns best action
    assert result["recommended_action"] == "A"


def test_policy_recommend_should_explore_epsilon(tmp_path):
    """With epsilon=1.0, should_explore is always True."""
    values = [
        {"action": "A", "mean_reward": 0.9, "n": 10},
        {"action": "B", "mean_reward": 0.3, "n": 10},
    ]
    rng = random.Random(99)
    result = _policy_pick(values, epsilon=1.0, rng=rng)
    assert result["should_explore"] is True


def test_policy_recommend_no_data_returns_null(tmp_path):
    """With no policy data, return null action + should_explore=True + fallback reason."""
    result = _policy_pick([], epsilon=0.1, rng=random.Random(1))
    assert result["recommended_action"] is None
    assert result["should_explore"] is True
    assert result["reason"] == "no policy data"


def test_cli_policy_recommend_no_data(tmp_path):
    """CLI policy-recommend with no data returns null + should_explore=True."""
    db = str(tmp_path / "pr.db")
    Store(db)  # init empty
    rc, out = _run(["policy-recommend", "--db", db, "--decision-point", "route"])
    assert rc == 0
    data = json.loads(out)
    assert data["recommended_action"] is None
    assert data["should_explore"] is True
    assert data["reason"] == "no policy data"


def test_cli_policy_recommend_returns_best(tmp_path):
    """CLI policy-recommend returns highest-mean action (exploit) when all n >= MIN_PULLS."""
    db = str(tmp_path / "pr.db")
    store = Store(db)
    _setup_policy(store, "route", [
        ("A", 0.9), ("A", 0.85), ("A", 0.9), ("A", 0.95), ("A", 0.8),  # n=5, mean=0.88
        ("B", 0.3), ("B", 0.25), ("B", 0.35), ("B", 0.3), ("B", 0.3),  # n=5, mean=0.30
    ])

    # Use epsilon=0 so no random exploration; deterministic
    rc, out = _run(["policy-recommend", "--db", db,
                    "--decision-point", "route", "--epsilon", "0.0"])
    assert rc == 0
    data = json.loads(out)
    assert data["recommended_action"] == "A"
    assert data["mean_reward"] == pytest.approx(0.88, abs=0.01)
    assert data["should_explore"] is False


# ── _policy_pick pure helper deterministic test ───────────────────────────────

def test_policy_pick_deterministic_with_seeded_rng():
    """_policy_pick is deterministic given the same seeded rng."""
    values = [
        {"action": "X", "mean_reward": 0.7, "n": 5},
        {"action": "Y", "mean_reward": 0.4, "n": 5},
    ]
    rng1 = random.Random(7)
    rng2 = random.Random(7)
    r1 = _policy_pick(values, epsilon=0.5, rng=rng1)
    r2 = _policy_pick(values, epsilon=0.5, rng=rng2)
    assert r1 == r2


def test_policy_pick_exploit_vs_explore_seeded():
    """With seeded rng, we can verify deterministic explore vs exploit transitions."""
    values = [
        {"action": "A", "mean_reward": 0.9, "n": 10},
        {"action": "B", "mean_reward": 0.3, "n": 10},
    ]
    # epsilon=0.0 → never epsilon-explore, n >= MIN_PULLS → should_explore=False
    rng = random.Random(42)
    result = _policy_pick(values, epsilon=0.0, rng=rng)
    assert result["should_explore"] is False
    assert result["recommended_action"] == "A"

    # epsilon=1.0 → always epsilon-explore
    rng2 = random.Random(42)
    result2 = _policy_pick(values, epsilon=1.0, rng=rng2)
    assert result2["should_explore"] is True
    assert result2["recommended_action"] == "A"  # still returns best action


# ── policy_lift in snapshot ───────────────────────────────────────────────────

def test_policy_lift_positive_when_policy_beats_average(tmp_path):
    """policy_lift > 0 when the policy's best actions have higher mean reward than average."""
    store = Store(str(tmp_path / "lift.db"))

    # Add decisions: action A (good, reward~0.9) and action B (bad, reward~0.2)
    # Policy picks A (mean=0.9). Overall mean = (0.9*5 + 0.2*5)/10 = 0.55
    # Lift = 0.9 - 0.55 = 0.35 > 0
    _seed_decisions(store, "route", [
        ("A", 0.9), ("A", 0.9), ("A", 0.9), ("A", 0.9), ("A", 0.9),
        ("B", 0.2), ("B", 0.2), ("B", 0.2), ("B", 0.2), ("B", 0.2),
    ])
    # Set up policy_value (policy recommends A)
    store.upsert_policy_value("route", "A", 0.9, 5)
    store.upsert_policy_value("route", "B", 0.2, 5)

    lift = store.compute_policy_lift()
    assert lift is not None
    assert lift > 0, f"Expected positive lift, got {lift}"
    assert lift == pytest.approx(0.9 - 0.55, abs=1e-6)


def test_policy_lift_null_when_no_policy_data(tmp_path):
    store = Store(str(tmp_path / "lift2.db"))
    lift = store.compute_policy_lift()
    assert lift is None


def test_policy_lift_null_when_no_rewards(tmp_path):
    """policy_lift is None when policy_value exists but no decision_log rows have rewards."""
    store = Store(str(tmp_path / "lift3.db"))
    store.add_decision_log("d1", "j1", 1, "route", {}, "A")  # no reward
    store.upsert_policy_value("route", "A", 0.9, 5)
    lift = store.compute_policy_lift()
    assert lift is None


def test_policy_lift_in_compute_snapshot_metrics(tmp_path):
    """_compute_snapshot_metrics includes policy_lift key."""
    store = Store(str(tmp_path / "sm.db"))
    metrics = _compute_snapshot_metrics(store)
    assert "policy_lift" in metrics
    # With no data, policy_lift should be None
    assert metrics["policy_lift"] is None


def test_policy_lift_positive_in_snapshot_metrics(tmp_path):
    """_compute_snapshot_metrics returns positive policy_lift when policy beats average."""
    store = Store(str(tmp_path / "sm2.db"))

    _seed_decisions(store, "route", [
        ("A", 0.8), ("A", 0.8), ("A", 0.8),
        ("B", 0.2), ("B", 0.2), ("B", 0.2),
    ])
    store.upsert_policy_value("route", "A", 0.8, 3)
    store.upsert_policy_value("route", "B", 0.2, 3)

    metrics = _compute_snapshot_metrics(store)
    assert metrics["policy_lift"] is not None
    assert metrics["policy_lift"] > 0


def test_snapshot_stores_policy_lift(tmp_path):
    """add_snapshot stores policy_lift; list_snapshots returns it."""
    store = Store(str(tmp_path / "ss.db"))
    store.add_snapshot(
        id="s1",
        agreement=None, n_gold=None, audit_rate=0.33,
        critic_precision=None, critic_value_rate=None,
        principles_count=0, jobs_passed=0, jobs_total=0,
        median_iters_to_done=None,
        policy_lift=0.42,
    )
    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0]["policy_lift"] == pytest.approx(0.42)


def test_snapshot_policy_lift_null_stored(tmp_path):
    """add_snapshot with policy_lift=None stores NULL; list_snapshots returns it."""
    store = Store(str(tmp_path / "ss2.db"))
    store.add_snapshot(
        id="s2",
        agreement=None, n_gold=None, audit_rate=0.33,
        critic_precision=None, critic_value_rate=None,
        principles_count=0, jobs_passed=0, jobs_total=0,
        median_iters_to_done=None,
        policy_lift=None,
    )
    snaps = store.list_snapshots()
    assert snaps[0]["policy_lift"] is None
