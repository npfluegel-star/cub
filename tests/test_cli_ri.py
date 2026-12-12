# tests/test_cli_ri.py
import json
from overseer.store import Store
from tests.test_cli_core import _run

def test_feedback_list_all(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_feedback("fb1", "j1", 0, "pass", note="good")
    s.add_feedback("fb2", "j1", 1, "fail", note="bad")
    rc, out = _run(["feedback-list", "--db", db])
    assert rc == 0
    items = json.loads(out)
    assert len(items) == 2
    assert items[0]["id"] == "fb1"
    assert items[1]["id"] == "fb2"

def test_feedback_list_undistilled(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_feedback("fb1", "j1", 0, "pass", note="good")
    s.add_feedback("fb2", "j1", 1, "fail", note="bad")
    s.mark_feedback_distilled("fb1")
    rc, out = _run(["feedback-list", "--db", db, "--undistilled"])
    assert rc == 0
    items = json.loads(out)
    assert len(items) == 1
    assert items[0]["id"] == "fb2"

def test_feedback_mark_distilled(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_feedback("fb1", "j1", 0, "pass", note="")
    rc, out = _run(["feedback-mark-distilled", "--db", db, "--id", "fb1"])
    assert rc == 0 and json.loads(out) == {"ok": True}
    # Confirm it's now distilled
    rc2, out2 = _run(["feedback-list", "--db", db, "--undistilled"])
    assert json.loads(out2) == []

def test_feedback_add_idempotent_duplicate_id(tmp_path):
    """feedback-add with the same --id twice must not crash; second call returns added:false, one DB row."""
    db = str(tmp_path / "o.db")
    Store(db)
    # First insert
    rc1, out1 = _run(["feedback-add", "--db", db, "--id", "cc-abc123",
                      "--job-id", "crosscheck-abc123", "--n", "0",
                      "--human-verdict", "fail", "--note", "reviewer missed real error"])
    assert rc1 == 0
    result1 = json.loads(out1)
    assert result1["id"] == "cc-abc123"
    assert result1["added"] is True

    # Second insert with the same id — must be a clean no-op, not a crash
    rc2, out2 = _run(["feedback-add", "--db", db, "--id", "cc-abc123",
                      "--job-id", "crosscheck-abc123", "--n", "0",
                      "--human-verdict", "fail", "--note", "reviewer missed real error"])
    assert rc2 == 0
    result2 = json.loads(out2)
    assert result2["id"] == "cc-abc123"
    assert result2["added"] is False

    # Only one row in the DB
    items_rc, items_out = _run(["feedback-list", "--db", db])
    assert items_rc == 0
    items = json.loads(items_out)
    assert len(items) == 1
    assert items[0]["id"] == "cc-abc123"


def test_score_tally():
    pairs = json.dumps([["pass","pass"],["fail","pass"],["fail","fail"]])
    rc, out = _run(["score-tally","--pairs-json",pairs])
    assert abs(json.loads(out)["overall"] - 2/3) < 1e-9 and json.loads(out)["n"] == 3

def test_principle_add_list(tmp_path):
    db = str(tmp_path/"o.db"); Store(db)
    _run(["principle-add","--db",db,"--id","p1","--text","x","--domain","stop-gate"])
    rc, out = _run(["principles-list","--db",db]); assert [p["id"] for p in json.loads(out)] == ["p1"]

def test_probe_grade_creates_gold(tmp_path):
    db = str(tmp_path/"o.db"); s = Store(db)
    s.add_principle("p1","x","stop-gate"); s.add_probe("pr1","p1","scn","cand","fail",1,"pass",0.4,"surfaced")
    rc, out = _run(["probe-grade","--db",db,"--probe-id","pr1","--verdict","fail"])
    assert rc == 0 and len(s.list_gold_items()) == 1

def test_reviewable(tmp_path):
    db = str(tmp_path/"o.db"); s = Store(db)
    s.create_job("j1","brief.yaml","do the thing","/wt","cub/j1","abc123",5)
    # low-confidence iteration sets needs_review=1
    rc, out = _run(["iter-add","--db",db,"--job-id","j1","--n","0",
                    "--verdict","fail","--detail","needs work",
                    "--commit-sha","deadbeef","--confidence","0.3"])
    assert rc == 0 and json.loads(out)["needs_review"] == 1
    rc, out = _run(["reviewable","--db",db])
    assert rc == 0
    items = json.loads(out)
    assert len(items) == 1
    assert items[0]["job_id"] == "j1" and items[0]["n"] == 0 and items[0]["needs_review"] == 1
