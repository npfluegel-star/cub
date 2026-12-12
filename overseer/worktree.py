import subprocess


def _git(cwd: str, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", cwd, *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def create_worktree(target_dir: str, branch: str, worktree_path: str) -> str:
    base_sha = _git(target_dir, "rev-parse", "HEAD")
    _git(target_dir, "worktree", "add", "-b", branch, worktree_path)
    return base_sha


def commit_all(worktree_path: str, message: str) -> str:
    _git(worktree_path, "add", "-A")
    status = _git(worktree_path, "status", "--porcelain")
    if status:
        _git(worktree_path, "commit", "-q", "-m", message)
    return _git(worktree_path, "rev-parse", "HEAD")


def get_diff(worktree_path: str, base_sha: str) -> str:
    return _git(worktree_path, "diff", base_sha, "--", ".")
