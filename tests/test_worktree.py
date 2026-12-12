import subprocess
from pathlib import Path
from overseer.worktree import create_worktree, commit_all, get_diff


def _init_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@t.t")
    run("config", "user.name", "t")
    (repo / "seed.txt").write_text("seed\n")
    run("add", "-A")
    run("commit", "-q", "-m", "init")
    return repo


def test_create_worktree_returns_base_sha_and_makes_dir(tmp_path):
    repo = _init_repo(tmp_path)
    wt = tmp_path / "wt"
    base = create_worktree(str(repo), "overseer/job1", str(wt))
    assert len(base) == 40
    assert (wt / "seed.txt").exists()


def test_commit_all_and_diff(tmp_path):
    repo = _init_repo(tmp_path)
    wt = tmp_path / "wt"
    base = create_worktree(str(repo), "overseer/job1", str(wt))
    (Path(wt) / "new.py").write_text("print('hi')\n")
    sha = commit_all(str(wt), "iteration 0")
    assert len(sha) == 40
    diff = get_diff(str(wt), base)
    assert "new.py" in diff


def test_commit_all_noop_when_clean(tmp_path):
    repo = _init_repo(tmp_path)
    wt = tmp_path / "wt"
    create_worktree(str(repo), "overseer/job1", str(wt))
    sha1 = commit_all(str(wt), "first")  # nothing changed since branch
    sha2 = commit_all(str(wt), "second")
    assert sha1 == sha2
