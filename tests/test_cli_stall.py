# tests/test_cli_stall.py
import json
from overseer.store import Store
from tests.test_cli_core import _run

def _job_with_iters(tmp_path, diffs):
    db = str(tmp_path/"o.db"); s = Store(db)
    s.create_job("j1","b.yaml","g","/wt","br","sha",10)
    for i, d in enumerate(diffs):
        s.add_iteration("j1", i, "rep", "fail", "x", f"sha{i}", confidence=0.5, diff=d)
    return db

def test_progressing_not_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a", "+a\n+b", "+a\n+b\n+c"])
    rc, out = _run(["stall-check","--db",db,"--job-id","j1"]); assert json.loads(out)["stalled"] is False

def test_identical_diffs_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a\n+b", "+a\n+b"])
    d = json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])
    assert d["stalled"] is True and "no diff change" in d["reason"]

def test_empty_latest_diff_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a", ""])
    d = json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])
    assert d["stalled"] is True and "empty diff" in d["reason"]

def test_single_iter_not_stalled(tmp_path):
    db = _job_with_iters(tmp_path, ["+a"])
    assert json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])["stalled"] is False

def test_no_iters_not_stalled(tmp_path):
    db = str(tmp_path/"o.db"); s = Store(db); s.create_job("j1","b.yaml","g","/wt","br","sha",10)
    assert json.loads(_run(["stall-check","--db",db,"--job-id","j1"])[1])["stalled"] is False

def test_window_3(tmp_path):
    db = _job_with_iters(tmp_path, ["+a\n+b","+a\n+b","+a\n+b"])
    assert json.loads(_run(["stall-check","--db",db,"--job-id","j1","--window","3"])[1])["stalled"] is True
