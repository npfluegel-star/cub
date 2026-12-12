# tests/test_store_durability.py
import time
from overseer.store import Store


def _running(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    return s


def test_heartbeat_and_recover(tmp_path):
    s = _running(tmp_path)
    s.update_heartbeat("j1")
    assert s.get_job("j1")["heartbeat_at"] is not None
    assert s.recover_stale_jobs(stale_seconds=10000) == []  # fresh heartbeat -> not stale
    # force stale
    import sqlite3
    c = sqlite3.connect(str(tmp_path / "o.db")); c.execute("UPDATE jobs SET heartbeat_at=? WHERE job_id='j1'", (time.time() - 9999,)); c.commit(); c.close()
    assert s.recover_stale_jobs(stale_seconds=180) == ["j1"]
    assert s.get_job("j1")["status"] == "interrupted"


def test_recover_treats_null_heartbeat_as_stale(tmp_path):
    s = _running(tmp_path)  # never heartbeat -> NULL
    assert s.recover_stale_jobs(stale_seconds=180) == ["j1"]


def test_list_resumable(tmp_path):
    s = _running(tmp_path); s.recover_stale_jobs()
    assert [j["job_id"] for j in s.list_resumable()] == ["j1"]


def test_checkpoint_and_turn_count(tmp_path):
    s = _running(tmp_path)
    s.add_iteration("j1", 0, "r", "fail", "x", "sha0")
    s.set_iteration_checkpoint("j1", 0, "deadbeef")
    it = s.latest_iteration("j1")
    assert it["checkpoint_sha"] == "deadbeef" and it["checkpoint_at"] is not None
    s.increment_turn_count("j1", 5); s.increment_turn_count("j1", 3)
    assert s.get_job("j1")["turn_count"] == 8
