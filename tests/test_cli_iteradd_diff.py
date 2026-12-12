# tests/test_cli_iteradd_diff.py
"""
TDD tests for cub iter-add diff computation from --worktree/--base args.
"""
import subprocess

from overseer import cli
from overseer.store import Store


def _run(args):
    """Capture JSON stdout from cli.main"""
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _make_git_repo(path):
    """Create a real git repo with an initial commit."""
    path.mkdir(exist_ok=True)
    g = lambda *a: subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t.t")
    g("config", "user.name", "t")
    hello = path / "hello.py"
    hello.write_text('print("hello")\n')
    g("add", "-A")
    g("commit", "-q", "-m", "initial")
    # Return base SHA
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def test_iter_add_diff_from_worktree(tmp_path):
    """iter-add should compute a real diff when --worktree and --base are given."""
    db = str(tmp_path / "o.db")
    Store(db)

    # Create a real git repo with an initial commit
    repo = tmp_path / "repo"
    base_sha = _make_git_repo(repo)

    # Create a worktree
    wt = tmp_path / "wt"
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", str(wt), "HEAD"],
        check=True, capture_output=True
    )

    # Make a change in the worktree
    (wt / "hello.py").write_text('print("world")\n')

    # Stage and commit in the worktree
    subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(wt), "commit", "-q", "-m", "change hello to world"],
        check=True, capture_output=True,
        env={**__import__("os").environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.t"}
    )

    # Get the commit SHA
    commit_sha = subprocess.run(
        ["git", "-C", str(wt), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True
    ).stdout.strip()

    # Call cub iter-add with --worktree and --base (no --diff)
    rc, out = _run([
        "iter-add", "--db", db, "--job-id", "j1", "--n", "0",
        "--verdict", "pass", "--detail", "looks good", "--commit-sha", commit_sha,
        "--worktree", str(wt), "--base", base_sha
    ])
    assert rc == 0, f"iter-add failed: {out}"

    # Verify the stored diff contains "hello" and "world"
    iters = Store(db).get_iterations("j1")
    assert len(iters) == 1
    diff = iters[0].get("diff", "")
    assert "hello" in diff, f"Expected 'hello' in diff, got: {repr(diff)}"
    assert "world" in diff, f"Expected 'world' in diff, got: {repr(diff)}"


def test_iter_add_diff_explicit(tmp_path):
    """iter-add with --diff 'x' stores exactly 'x' (backward compat)."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run([
        "iter-add", "--db", db, "--job-id", "j2", "--n", "0",
        "--verdict", "pass", "--detail", "ok", "--commit-sha", "abc",
        "--diff", "x"
    ])
    assert rc == 0

    iters = Store(db).get_iterations("j2")
    assert len(iters) == 1
    assert iters[0].get("diff") == "x", f"Expected 'x', got: {repr(iters[0].get('diff'))}"


def test_iter_add_diff_empty_string(tmp_path):
    """iter-add with --diff '' stores exactly '' (backward compat)."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run([
        "iter-add", "--db", db, "--job-id", "j3", "--n", "0",
        "--verdict", "fail", "--detail", "no changes", "--commit-sha", "def",
        "--diff", ""
    ])
    assert rc == 0

    iters = Store(db).get_iterations("j3")
    assert len(iters) == 1
    assert iters[0].get("diff") == "", f"Expected '', got: {repr(iters[0].get('diff'))}"


def test_iter_add_partial_worktree_base_errors(tmp_path):
    """--worktree without --base (or vice versa) returns error, does not store empty diff silently."""
    db = str(tmp_path / "o.db")
    Store(db)

    # --worktree only
    rc, out = _run([
        "iter-add", "--db", db, "--job-id", "j4", "--n", "0",
        "--verdict", "pass", "--detail", "ok", "--commit-sha", "abc",
        "--worktree", "/tmp/some-wt"
    ])
    assert rc == 1, f"Expected rc=1 for --worktree without --base, got {rc}"
    assert "error" in out.lower() or "together" in out.lower(), f"Expected error message, got: {out}"

    # --base only
    rc2, out2 = _run([
        "iter-add", "--db", db, "--job-id", "j5", "--n", "0",
        "--verdict", "pass", "--detail", "ok", "--commit-sha", "abc",
        "--base", "abc123"
    ])
    assert rc2 == 1, f"Expected rc=1 for --base without --worktree, got {rc2}"
