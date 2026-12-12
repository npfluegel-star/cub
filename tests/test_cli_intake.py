# tests/test_cli_intake.py
import json
from tests.test_cli_core import _run, _repo

def test_order_tasks(tmp_path):
    tasks = json.dumps([{"id":"b","title":"b","goal":"g","constraints":[],"depends_on":["a"]},
                        {"id":"a","title":"a","goal":"g","constraints":[],"depends_on":[]}])
    rc, out = _run(["order-tasks","--tasks-json",tasks]); assert json.loads(out)["ordered"] == ["a","b"]

def test_baseline_guard(tmp_path):
    repo = _repo(tmp_path)
    cj = json.dumps({"check_command":"test -f solution.py","test_files":{}})
    rc, out = _run(["baseline-guard","--target",repo,"--check-json",cj]); assert json.loads(out)["fails"] is True
    cj2 = json.dumps({"check_command":"true","test_files":{}})
    rc, out = _run(["baseline-guard","--target",repo,"--check-json",cj2]); assert json.loads(out)["fails"] is False

def test_materialize(tmp_path):
    repo = _repo(tmp_path)
    files = json.dumps({"check.py": "# acceptance\n"})
    rc, out = _run(["materialize","--target",repo,"--files-json",files])
    assert rc == 0 and json.loads(out)["ok"] is True
    import os
    assert os.path.exists(os.path.join(repo, "check.py"))

def test_advance_target(tmp_path):
    import subprocess
    repo = _repo(tmp_path)
    # Create a branch with a new commit
    g = lambda *a: subprocess.run(["git","-C",repo,*a], check=True, capture_output=True)
    g("checkout","-b","feat/x")
    (tmp_path/"repo"/"new.txt").write_text("hi")
    g("add","-A"); g("commit","-q","-m","feat")
    g("checkout","main")
    rc, out = _run(["advance-target","--target",repo,"--branch","feat/x"])
    assert rc == 0 and json.loads(out)["merged"] is True
    # new.txt should now be on main
    assert os.path.exists(os.path.join(repo, "new.txt"))

import os
