# tests/test_cli_core.py
import json, subprocess, sys
from overseer import cli

def _run(args):  # capture JSON stdout from cli.main
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()

def _brief(tmp_path):
    p = tmp_path / "b.yaml"
    p.write_text("goal: G\ncheck_command: 'true'\ntarget_dir: %s\nmax_iterations: 3\n" % _repo(tmp_path))
    return str(p)

def _repo(tmp_path):
    import subprocess
    r = tmp_path / "repo"; r.mkdir(exist_ok=True)
    g = lambda *a: subprocess.run(["git","-C",str(r),*a], check=True, capture_output=True)
    g("init","-q","-b","main"); g("config","user.email","t@t.t"); g("config","user.name","t")
    (r/"s.txt").write_text("s"); g("add","-A"); g("commit","-q","-m","seed")
    return str(r)

def test_brief_show(tmp_path):
    rc, out = _run(["brief-show", _brief(tmp_path)])
    assert rc == 0 and json.loads(out)["goal"] == "G"

def test_job_create_and_status_and_iter(tmp_path):
    db = str(tmp_path/"o.db"); brief = _brief(tmp_path)
    rc, out = _run(["job-create","--db",db,"--job-id","j1","--brief",brief])
    info = json.loads(out); assert rc == 0 and info["job_id"] == "j1" and info["worktree_path"]
    rc, out = _run(["iter-add","--db",db,"--job-id","j1","--n","0","--verdict","fail",
                    "--detail","x","--commit-sha","abc","--confidence","0.3"])
    assert json.loads(out)["needs_review"] == 1  # 0.3 < 0.6 threshold
    rc, out = _run(["job-status","--db",db,"--job-id","j1"]); assert json.loads(out)["status"] == "running"
    rc, out = _run(["job-list","--db",db]); assert [j["job_id"] for j in json.loads(out)] == ["j1"]

def test_no_sdk_import():
    import importlib, overseer
    assert importlib.util.find_spec("overseer.claude_backend") is None


def test_job_list_status_filter(tmp_path):
    """cub job-list --status escalated returns only escalated jobs, not passed ones."""
    db = str(tmp_path / "o.db")
    from overseer.store import Store
    store = Store(db)
    # Seed a passed job and an escalated job directly via store
    store.create_job("j-passed", "brief.yaml", "goal A", "/wt/a", "branch/a", "sha1", 3)
    store.update_job_status("j-passed", "passed")
    store.create_job("j-escalated", "brief.yaml", "goal B", "/wt/b", "branch/b", "sha2", 3)
    store.update_job_status("j-escalated", "escalated")

    rc, out = _run(["job-list", "--db", db, "--status", "escalated"])
    assert rc == 0
    jobs = json.loads(out)
    job_ids = [j["job_id"] for j in jobs]
    assert job_ids == ["j-escalated"], f"Expected only escalated job, got: {job_ids}"
    assert all(j["status"] == "escalated" for j in jobs)
