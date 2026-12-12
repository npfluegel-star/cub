from fastapi.testclient import TestClient
from overseer.store import Store
from overseer.dashboard.app import create_app


def _seed(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.create_job("j1", "b.yaml", "Build the thing", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0", confidence=0.9)
    return db


def test_job_board_lists_jobs(tmp_path):
    c = TestClient(create_app(_seed(tmp_path)))
    r = c.get("/")
    assert r.status_code == 200 and "j1" in r.text and "Build the thing" in r.text


def test_job_detail_shows_iterations(tmp_path):
    c = TestClient(create_app(_seed(tmp_path)))
    r = c.get("/jobs/j1")
    assert r.status_code == 200 and "pass" in r.text


def test_job_detail_unknown_404(tmp_path):
    c = TestClient(create_app(_seed(tmp_path)))
    assert c.get("/jobs/nope").status_code == 404
