# tests/test_cli_state.py
import json, os
from overseer import cli

def _run(args, db):
    import io, contextlib
    os.environ["CUB_STATE_DB"] = db
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()

def test_set_get_roundtrip(tmp_path):
    db = str(tmp_path/"s.db"); P = "/proj/a"
    _run(["state-set","--project",P,"--goal","ship X","--next-action","write tests"], db)
    rc, out = _run(["state-get","--project",P,"--format","json"], db)
    d = json.loads(out); assert d["goal"]=="ship X" and d["next_action"]=="write tests" and d["status"]=="active"

def test_plan_and_decisions(tmp_path):
    db = str(tmp_path/"s.db"); P = "/proj/b"
    _run(["state-set","--project",P,"--goal","g"], db)
    _run(["state-plan-add","--project",P,"--item","step one"], db)
    _run(["state-plan-add","--project",P,"--item","step two"], db)
    _run(["state-plan-check","--project",P,"--item","step one"], db)
    _run(["state-decision-add","--project",P,"--text","use sqlite"], db)
    rc, out = _run(["state-get","--project",P,"--format","json"], db)
    d = json.loads(out)
    assert [(p["item"],p["done"]) for p in d["plan"]] == [("step one",1),("step two",0)]
    assert d["decisions"][0]["text"] == "use sqlite"

def test_text_blob_and_active_only(tmp_path):
    db = str(tmp_path/"s.db")
    _run(["state-set","--project","/proj/a","--goal","GA","--next-action","NA"], db)
    _run(["state-set","--project","/proj/done","--goal","GD","--status","done"], db)
    rc, out = _run(["state-get","--project","/proj/a","--format","text"], db)
    assert "GA" in out and "NA" in out
    rc, out = _run(["state-list"], db)
    assert "/proj/a" in out and "/proj/done" not in out  # state-list shows ACTIVE only

def test_state_get_missing_is_empty(tmp_path):
    rc, out = _run(["state-get","--project","/nope","--format","text"], str(tmp_path/"s.db"))
    assert rc == 0 and out == ""  # no record -> empty (hook relies on this)

def test_migration_v4(tmp_path):
    import sqlite3
    from overseer.store import Store
    db = str(tmp_path/"s.db"); Store(db)
    tabs = {r[0] for r in sqlite3.connect(db).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"session_state","session_plan","session_decision"} <= tabs
