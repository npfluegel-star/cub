# tests/test_store_dashboard.py
from overseer.store import Store


def _s(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g1", "/wt", "br", "sha", 5)
    s.create_job("j2", "b.yaml", "g2", "/wt", "br", "sha", 5)
    s.update_job_status("j2", "passed")
    return s


def test_list_jobs_all_and_filtered(tmp_path):
    s = _s(tmp_path)
    assert {j["job_id"] for j in s.list_jobs()} == {"j1", "j2"}
    assert [j["job_id"] for j in s.list_jobs(status="passed")] == ["j2"]


def test_get_principle_stats(tmp_path):
    s = _s(tmp_path)
    s.add_principle("p1", "x", "stop-gate"); s.set_calibrated("p1", 1)
    s.add_principle("p2", "y", "stop-gate")  # active, not calibrated -> shaky
    stats = s.get_principle_stats()
    assert stats == {"calibrated": 1, "shaky": 1, "total_active": 2}


def test_wal_mode_enabled(tmp_path):
    import sqlite3
    db = str(tmp_path / "o.db"); Store(db)
    mode = sqlite3.connect(db).execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
