# tests/test_plain_mode.py
"""Tests for plain-files mode (no git).

Covers:
- snapshot_dir + plain_diff semantics
- Migration v19 (plain, snapshot columns)
- create_job plain round-trip
- cub job-create --plain on a non-git temp folder (no git calls)
- cub diff / cub commit on a plain job
- git-mode job-create backward-compat (non-plain real git repo)
"""

import json
import os
import subprocess
import time
import io
import contextlib

import pytest

from overseer.plainmode import snapshot_dir, plain_diff
from overseer.store import Store
from overseer import cli


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args):
    """Run cli.main and capture JSON stdout."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _make_plain_folder(tmp_path):
    """Create a plain (non-git) folder with some initial files."""
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "intro.md").write_text("# Intro\nHello world\n")
    (folder / "plan.md").write_text("# Plan\nDo things\n")
    return folder


def _make_git_repo(tmp_path):
    """Create a minimal git repo for backward-compat tests."""
    repo = tmp_path / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a],
                                  check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t.t")
    g("config", "user.name", "t")
    (repo / "seed.txt").write_text("seed\n")
    g("add", "-A")
    g("commit", "-q", "-m", "init")
    return repo


def _brief_for(folder, tmp_path):
    """Write a brief YAML pointing at the given folder."""
    p = tmp_path / "brief.yaml"
    p.write_text(
        f"goal: Knowledge work\n"
        f"check_command: 'true'\n"
        f"target_dir: {folder}\n"
        f"max_iterations: 3\n"
    )
    return str(p)


# ---------------------------------------------------------------------------
# 1. snapshot_dir
# ---------------------------------------------------------------------------

class TestSnapshotDir:
    def test_basic(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        assert set(snap.keys()) == {"intro.md", "plan.md"}

    def test_values_are_mtime_size_tuples(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        for v in snap.values():
            mtime, size = v
            assert isinstance(mtime, float)
            assert isinstance(size, int) and size > 0

    def test_skips_dotgit(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        git_dir = folder / ".git"
        git_dir.mkdir()
        (git_dir / "config").write_text("fake git config")
        snap = snapshot_dir(str(folder))
        assert not any(".git" in p for p in snap), f"Unexpected .git entry in {snap}"

    def test_skips_dotcub(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        cub_dir = folder / ".cub"
        cub_dir.mkdir()
        (cub_dir / "state.db").write_text("db")
        snap = snapshot_dir(str(folder))
        assert not any(".cub" in p for p in snap)

    def test_skips_hidden_files(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        (folder / ".hidden").write_text("secret")
        snap = snapshot_dir(str(folder))
        assert ".hidden" not in snap

    def test_deterministic_order(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap1 = snapshot_dir(str(folder))
        snap2 = snapshot_dir(str(folder))
        assert list(snap1.keys()) == list(snap2.keys())

    def test_nested_files(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        sub = folder / "sub"
        sub.mkdir()
        (sub / "nested.md").write_text("nested")
        snap = snapshot_dir(str(folder))
        assert "sub/nested.md" in snap


# ---------------------------------------------------------------------------
# 2. plain_diff
# ---------------------------------------------------------------------------

class TestPlainDiff:
    def test_new_file_appears(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        (folder / "memo.md").write_text("# Memo\nNew content\n")
        diff = plain_diff(str(folder), snap)
        assert "NEW: memo.md" in diff
        assert "# Memo" in diff

    def test_modified_file_appears(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        # Force mtime bump by sleeping briefly and rewriting.
        time.sleep(0.01)
        intro = folder / "intro.md"
        intro.write_text("# Intro\nModified content\n")
        # Touch mtime explicitly to ensure difference
        os.utime(str(intro), (time.time() + 1, time.time() + 1))
        diff = plain_diff(str(folder), snap)
        assert "MODIFIED: intro.md" in diff

    def test_unchanged_file_not_in_diff(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        # Add a new file but leave plan.md untouched
        (folder / "memo.md").write_text("new\n")
        diff = plain_diff(str(folder), snap)
        # plan.md should not appear as modified
        assert "plan.md" not in diff

    def test_deleted_file_listed(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        (folder / "plan.md").unlink()
        diff = plain_diff(str(folder), snap)
        assert "DELETED: plan.md" in diff

    def test_no_changes_returns_no_changes(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        diff = plain_diff(str(folder), snap)
        assert diff == "(no changes)"

    def test_dotgit_not_in_diff(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        snap = snapshot_dir(str(folder))
        git_dir = folder / ".git"
        git_dir.mkdir()
        (git_dir / "HEAD").write_text("ref: refs/heads/main")
        diff = plain_diff(str(folder), snap)
        assert ".git" not in diff

    def test_content_capped_per_file(self, tmp_path):
        folder = tmp_path / "big"
        folder.mkdir()
        snap = snapshot_dir(str(folder))
        # Write a file with more than 200 lines
        big = folder / "big.md"
        big.write_text("\n".join(f"line {i}" for i in range(300)) + "\n")
        diff = plain_diff(str(folder), snap)
        assert "truncated" in diff.lower()


# ---------------------------------------------------------------------------
# 3. Migration v19 + store round-trip
# ---------------------------------------------------------------------------

class TestMigrationV19:
    def test_v19_columns_exist(self, tmp_path):
        import sqlite3
        db = str(tmp_path / "o.db")
        Store(db)
        conn = sqlite3.connect(db)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        conn.close()
        assert "plain" in cols, f"'plain' column missing from jobs; cols={cols}"
        assert "snapshot" in cols, f"'snapshot' column missing from jobs; cols={cols}"

    def test_plain_defaults_to_zero(self, tmp_path):
        db = str(tmp_path / "o.db")
        s = Store(db)
        s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
        job = s.get_job("j1")
        assert job["plain"] == 0
        assert job["snapshot"] is None

    def test_plain_job_round_trip(self, tmp_path):
        db = str(tmp_path / "o.db")
        s = Store(db)
        snap = {"notes/memo.md": [1234567890.0, 42]}  # JSON stores lists, not tuples
        s.create_job("j-plain", "b.yaml", "g", "/notes", "", "", 3,
                     plain=1, snapshot=snap)
        job = s.get_job("j-plain")
        assert job["plain"] == 1
        assert job["snapshot"] == snap
        assert job["branch"] == ""
        assert job["base_sha"] == ""

    def test_list_jobs_includes_plain(self, tmp_path):
        db = str(tmp_path / "o.db")
        s = Store(db)
        # JSON stores lists not tuples; use list form so round-trip matches
        s.create_job("j-plain", "b.yaml", "g", "/notes", "", "", 3, plain=1, snapshot={"a.md": [1.0, 10]})
        s.create_job("j-git", "b.yaml", "g", "/wt", "br", "sha", 3)
        jobs = s.list_jobs()
        by_id = {j["job_id"]: j for j in jobs}
        assert by_id["j-plain"]["plain"] == 1
        assert by_id["j-plain"]["snapshot"] == {"a.md": [1.0, 10]}
        assert by_id["j-git"]["plain"] == 0
        assert by_id["j-git"]["snapshot"] is None


# ---------------------------------------------------------------------------
# 4. cub job-create --plain on a NON-git temp folder (no git calls)
# ---------------------------------------------------------------------------

class TestJobCreatePlain:
    def test_plain_flag_on_nongit_folder(self, tmp_path):
        """--plain flag: succeeds on a non-git folder, no git errors."""
        folder = _make_plain_folder(tmp_path)
        brief = _brief_for(folder, tmp_path)
        db = str(tmp_path / "o.db")

        rc, out = _run(["job-create", "--db", db, "--job-id", "j-plain1",
                        "--brief", brief, "--plain"])
        assert rc == 0, f"job-create --plain failed: {out}"
        info = json.loads(out)
        assert info["job_id"] == "j-plain1"
        assert info["plain"] is True
        assert info["worktree_path"] == str(folder)
        assert info["branch"] is None
        assert info["base_sha"] is None

    def test_auto_plain_on_nongit_folder(self, tmp_path):
        """Auto-detect: non-git folder triggers plain mode without --plain flag."""
        folder = _make_plain_folder(tmp_path)
        brief = _brief_for(folder, tmp_path)
        db = str(tmp_path / "o.db")

        rc, out = _run(["job-create", "--db", db, "--job-id", "j-auto",
                        "--brief", brief])
        assert rc == 0, f"auto-detect plain failed: {out}"
        info = json.loads(out)
        assert info["plain"] is True

    def test_plain_job_stored_with_snapshot(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        brief = _brief_for(folder, tmp_path)
        db = str(tmp_path / "o.db")

        _run(["job-create", "--db", db, "--job-id", "j-snap",
              "--brief", brief, "--plain"])
        store = Store(db)
        job = store.get_job("j-snap")
        assert job is not None
        assert job["plain"] == 1
        assert isinstance(job["snapshot"], dict)
        # The initial files should be in the snapshot
        assert "intro.md" in job["snapshot"]
        assert "plan.md" in job["snapshot"]

    def test_no_git_worktree_created(self, tmp_path):
        """Verify no -cub- worktree dir is created next to the folder."""
        folder = _make_plain_folder(tmp_path)
        brief = _brief_for(folder, tmp_path)
        db = str(tmp_path / "o.db")

        _run(["job-create", "--db", db, "--job-id", "j-nowt",
              "--brief", brief, "--plain"])
        wt_path = str(folder) + "-cub-j-nowt"
        assert not os.path.exists(wt_path), f"Unexpected worktree created at {wt_path}"


# ---------------------------------------------------------------------------
# 5. cub diff + cub commit plain-aware
# ---------------------------------------------------------------------------

class TestDiffCommitPlain:
    def _setup_plain_job(self, tmp_path):
        folder = _make_plain_folder(tmp_path)
        brief = _brief_for(folder, tmp_path)
        db = str(tmp_path / "o.db")
        _run(["job-create", "--db", db, "--job-id", "jpd", "--brief", brief, "--plain"])
        return folder, db

    def test_diff_plain_returns_file_diff(self, tmp_path):
        folder, db = self._setup_plain_job(tmp_path)
        # Add a new file after snapshot was taken
        (folder / "memo.md").write_text("# Memo\nresearch notes\n")

        rc, out = _run(["diff", "--worktree", str(folder),
                        "--db", db, "--job-id", "jpd"])
        assert rc == 0, f"cub diff failed: {out}"
        result = json.loads(out)
        assert "memo.md" in result["diff"]
        assert "NEW:" in result["diff"]

    def test_diff_plain_no_changes(self, tmp_path):
        folder, db = self._setup_plain_job(tmp_path)
        # No changes after job creation
        rc, out = _run(["diff", "--worktree", str(folder),
                        "--db", db, "--job-id", "jpd"])
        assert rc == 0
        result = json.loads(out)
        assert result["diff"] == "(no changes)"

    def test_commit_plain_is_noop(self, tmp_path):
        folder, db = self._setup_plain_job(tmp_path)
        rc, out = _run(["commit", "--worktree", str(folder),
                        "--message", "iter 0",
                        "--db", db, "--job-id", "jpd"])
        assert rc == 0, f"cub commit plain failed: {out}"
        result = json.loads(out)
        assert result.get("ok") is True
        assert result.get("plain") is True
        assert result.get("sha") is None


# ---------------------------------------------------------------------------
# 6. Git-mode backward-compat (non-plain, real git repo)
# ---------------------------------------------------------------------------

class TestGitModeBackwardCompat:
    def test_git_mode_still_works(self, tmp_path):
        """Git-mode job-create on a real git repo still creates a worktree."""
        repo = _make_git_repo(tmp_path)
        brief = _brief_for(repo, tmp_path)
        db = str(tmp_path / "o.db")

        rc, out = _run(["job-create", "--db", db, "--job-id", "jgit",
                        "--brief", brief])
        assert rc == 0, f"git-mode job-create failed: {out}"
        info = json.loads(out)
        assert "plain" not in info or info.get("plain") is not True
        assert info["branch"] is not None and info["branch"] != ""
        assert info["base_sha"] is not None and info["base_sha"] != ""
        # Worktree dir should exist
        assert os.path.isdir(info["worktree_path"])

    def test_git_mode_plain_column_is_zero(self, tmp_path):
        repo = _make_git_repo(tmp_path)
        brief = _brief_for(repo, tmp_path)
        db = str(tmp_path / "o.db")

        _run(["job-create", "--db", db, "--job-id", "jgit2", "--brief", brief])
        store = Store(db)
        job = store.get_job("jgit2")
        assert job["plain"] == 0
        assert job["snapshot"] is None

    def test_diff_git_mode_still_works(self, tmp_path):
        """cub diff --worktree --base without --job-id still works (git mode)."""
        repo = _make_git_repo(tmp_path)
        brief = _brief_for(repo, tmp_path)
        db = str(tmp_path / "o.db")

        rc, out = _run(["job-create", "--db", db, "--job-id", "jgit3", "--brief", brief])
        info = json.loads(out)
        wt = info["worktree_path"]
        base = info["base_sha"]

        # Write a file in the worktree and commit
        (tmp_path / "wt" / "new.py").parent.mkdir(parents=True, exist_ok=True)
        import pathlib
        pathlib.Path(wt + "/new.py").write_text("print('hi')\n")

        # Use git-mode diff (no --db/--job-id)
        rc, out = _run(["diff", "--worktree", wt, "--base", base])
        assert rc == 0
        result = json.loads(out)
        # diff may be empty if nothing committed yet — just check it runs
        assert "diff" in result


# ---------------------------------------------------------------------------
# 7. git binary absent -> auto-detect falls back to plain mode (no crash)
# ---------------------------------------------------------------------------

class TestGitAbsentFallback:
    """When the git binary is not installed, job-create must NOT crash.

    We monkeypatch the subprocess.run used by the auto-detect block so it
    raises FileNotFoundError, simulating a VM where git is not on PATH.
    The job must be created in plain mode (plain=True) without an exception.
    """

    def test_git_absent_falls_back_to_plain(self, tmp_path, monkeypatch):
        """FileNotFoundError from subprocess -> plain mode, no crash."""
        folder = _make_plain_folder(tmp_path)
        brief = _brief_for(folder, tmp_path)
        db = str(tmp_path / "o.db")

        import subprocess
        original_run = subprocess.run

        def _fake_run(cmd, **kwargs):
            # Only intercept the git rev-parse call used by auto-detect.
            if cmd and cmd[0] == "git" and "rev-parse" in cmd:
                raise FileNotFoundError("git: No such file or directory")
            return original_run(cmd, **kwargs)

        # Patch both the top-level subprocess.run and the alias used inside
        # the auto-detect block (imported as _sp inside the if-block, which
        # resolves to the same subprocess module object).
        monkeypatch.setattr(subprocess, "run", _fake_run)

        rc, out = _run(["job-create", "--db", db, "--job-id", "j-nobin",
                        "--brief", brief])
        assert rc == 0, f"job-create crashed when git binary absent: {out}"
        info = json.loads(out)
        assert info["plain"] is True, f"Expected plain=True, got: {info}"
        assert info["branch"] is None
        assert info["base_sha"] is None

    def test_git_absent_oserror_falls_back_to_plain(self, tmp_path, monkeypatch):
        """OSError from subprocess -> plain mode, no crash."""
        folder = _make_plain_folder(tmp_path)
        brief = _brief_for(folder, tmp_path)
        db = str(tmp_path / "o.db")

        import subprocess
        original_run = subprocess.run

        def _fake_run(cmd, **kwargs):
            if cmd and cmd[0] == "git" and "rev-parse" in cmd:
                raise OSError("git exec failed")
            return original_run(cmd, **kwargs)

        monkeypatch.setattr(subprocess, "run", _fake_run)

        rc, out = _run(["job-create", "--db", db, "--job-id", "j-oserr",
                        "--brief", brief])
        assert rc == 0, f"job-create crashed on OSError: {out}"
        info = json.loads(out)
        assert info["plain"] is True
