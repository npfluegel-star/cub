from overseer.store import Store


def test_create_job_with_batch_and_list(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b_abc")
    s.create_job("j2", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b_abc")
    s.create_job("j3", "b.yaml", "g", "/wt", "br", "sha", 5)  # no batch
    assert s.get_job("j1")["batch_id"] == "b_abc"
    assert s.get_job("j3")["batch_id"] is None
    assert [j["job_id"] for j in s.list_jobs_by_batch("b_abc")] == ["j1", "j2"]


def test_batch_id_column_migrated(tmp_path):
    import sqlite3
    db = str(tmp_path / "o.db"); Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
    assert "batch_id" in cols
