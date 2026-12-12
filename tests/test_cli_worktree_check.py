# tests/test_cli_worktree_check.py
import json, subprocess
from tests.test_cli_core import _run, _repo  # reuse helpers

def test_check_pass_and_fail(tmp_path):
    repo = _repo(tmp_path)
    rc, out = _run(["check","--worktree",repo,"--check-command","true"]); assert json.loads(out)["passed"] is True
    rc, out = _run(["check","--worktree",repo,"--check-command","false"]); assert json.loads(out)["passed"] is False

def test_commit_and_diff(tmp_path):
    repo = _repo(tmp_path)
    (open(f"{repo}/new.py","w")).write("x=1\n")
    rc, out = _run(["commit","--worktree",repo,"--message","add"]); sha = json.loads(out)["sha"]; assert sha
    rc, out = _run(["diff","--worktree",repo,"--base",f"{sha}~1"]); assert "new.py" in json.loads(out)["diff"]
