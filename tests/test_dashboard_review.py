from fastapi.testclient import TestClient
from overseer.store import Store
from overseer.dashboard.app import create_app


def _seed(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0", confidence=0.3, needs_review=1)
    s.add_principle("p1", "x", "stop-gate")
    s.add_probe("pr1", "p1", "scn", "cand", "fail", 1, "pass", 0.4, "surfaced")
    return db, s


def test_review_lists_queues(tmp_path):
    db, _ = _seed(tmp_path); c = TestClient(create_app(db))
    r = c.get("/review")
    assert r.status_code == 200 and "j1" in r.text and "pr1" in r.text


def test_feedback_post_removes_from_queue(tmp_path):
    db, s = _seed(tmp_path); c = TestClient(create_app(db))
    r = c.post("/review/feedback", data={"job_id": "j1", "n": "0", "verdict": "pass", "note": "fine"},
               follow_redirects=False)
    assert r.status_code in (302, 303)
    assert s.list_feedback()[0]["human_verdict"] == "pass" and len(s.list_gold_items()) == 1


def test_grade_post_records_gold(tmp_path):
    db, s = _seed(tmp_path); c = TestClient(create_app(db))
    r = c.post("/review/grade", data={"probe_id": "pr1", "verdict": "fail"}, follow_redirects=False)
    assert r.status_code in (302, 303) and len(s.list_gold_items()) == 1


def test_principles_page(tmp_path):
    db, s = _seed(tmp_path); s.set_calibrated("p1", 1); c = TestClient(create_app(db))
    assert c.get("/principles").status_code == 200
