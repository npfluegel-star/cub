import pytest
from overseer.store import Store


def test_create_and_get_job(tmp_path):
    store = Store(str(tmp_path / "o.db"))
    store.create_job("j1", "b.yaml", "do thing", "/wt", "overseer/j1", "abc123", 5)
    job = store.get_job("j1")
    assert job["status"] == "running"
    assert job["goal"] == "do thing"
    assert job["base_sha"] == "abc123"
    assert job["max_iterations"] == 5
    # Assert full key set is present (includes v1 durability + v2 batch_id + v12 deps + v15 program_id + v17 escalation_count + v19 plain/snapshot + v27 high_stakes/above_paygrade + v45 oracle_paths/oracle_checksums + v46 check_command_hash + v47 check_command_text)
    assert set(job) == {"job_id", "brief_path", "goal", "status", "worktree_path", "branch", "base_sha", "max_iterations", "created_at", "updated_at",
                        "pid", "heartbeat_at", "max_wall_seconds", "max_wall_seconds_total", "max_turns_per_iteration", "turn_count", "batch_id", "deps", "program_id", "escalation_count",
                        "plain", "snapshot", "high_stakes", "above_paygrade", "oracle_paths", "oracle_checksums", "check_command_hash", "check_command_text"}


def test_get_missing_job_returns_none(tmp_path):
    store = Store(str(tmp_path / "o.db"))
    assert store.get_job("nope") is None


def test_iterations_round_trip_and_latest(tmp_path):
    store = Store(str(tmp_path / "o.db"))
    store.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    store.add_iteration("j1", 0, "report0", "fail", "needs x", "sha0")
    store.add_iteration("j1", 1, "report1", "pass", "looks good", "sha1")
    its = store.get_iterations("j1")
    assert [i["n"] for i in its] == [0, 1]
    assert store.latest_iteration("j1")["verdict"] == "pass"


def test_update_status_persists_across_connections(tmp_path):
    db = str(tmp_path / "o.db")
    store = Store(db)
    store.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    store.update_job_status("j1", "passed")
    assert Store(db).get_job("j1")["status"] == "passed"


def test_update_status_missing_job_raises(tmp_path):
    store = Store(str(tmp_path / "o.db"))
    with pytest.raises(KeyError):
        store.update_job_status("nonexistent", "passed")
