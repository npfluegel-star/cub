# tests/test_cli_oracle_history.py
"""
H2: history-rewrite tamper detection for oracle-verify.

Acceptance criteria:
  1. LOAD-BEARING: worker rewrites history (git commit --amend, reset --hard + new commit,
     or drop base commit via rebase) → oracle-verify returns history_rewritten:true, tampered:true.
     MUST FAIL under the old silent-fallback behavior.
  2. Normal forward commits (base_sha IS ancestor of HEAD) → history_rewritten:false;
     the git-diff phase runs normally (modified protected path still detected; clean → clean).
  3. Plain-mode / empty base_sha → graceful (history_rewritten:false, tampered:false).
     Backward-compat: NOT a false positive.
  4. Non-git directory / merge-base error for non-tamper reason → graceful (no false positive).
  5. Existing oracle-verify (O1/O3/H1) tests still pass (verified by running full pytest).
"""
import contextlib
import io
import json
import os
import subprocess
import pathlib
import pytest

from overseer import cli
from overseer.store import Store


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args):
    """Invoke cli.main and return (rc, parsed_json_or_raw_text)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    raw = buf.getvalue().strip()
    try:
        return rc, json.loads(raw)
    except Exception:
        return rc, raw


def _git(repo, *args, check=True):
    """Run a git command in repo; return CompletedProcess."""
    return subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True, text=True, check=check,
    )


def _setup_repo(tmp_path, name="repo"):
    """Create a minimal git repo with one committed file; return repo path."""
    repo = tmp_path / name
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    # seed commit
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed")
    return repo


def _head_sha(repo):
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _make_job(tmp_path, repo, base_sha, job_id="j1"):
    """Create a Store + job; return (db_path_str, store)."""
    db = str(tmp_path / "state.db")
    store = Store(db)
    store.create_job(job_id, "brief.yaml", "goal", str(repo), "br", base_sha, 3)
    return db, store


# ---------------------------------------------------------------------------
# 1. LOAD-BEARING: history rewrite detected (tampered=True, history_rewritten=True)
# ---------------------------------------------------------------------------

class TestHistoryRewriteDetected:
    """LOAD-BEARING: these tests MUST FAIL under the old silent-fallback behavior."""

    def test_amend_detected(self, tmp_path):
        """Worker uses `git commit --amend` to overwrite the base commit.
        base_sha is no longer an ancestor of HEAD → history_rewritten:true, tampered:true.
        """
        repo = _setup_repo(tmp_path)

        # Record base_sha at HEAD (after seed commit)
        base_sha = _head_sha(repo)

        # Worker makes a forward commit (legitimate work)
        (repo / "work.py").write_text("# work\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "worker commit")

        # Worker AMENDS the last commit — base_sha is now an ancestor, this doesn't
        # break ancestry.  Instead, simulate amend of the BASE commit by resetting
        # to base, amending, then the base_sha is gone.
        # Use the more reliable approach: reset hard to parent, amend seed:
        _git(repo, "reset", "--soft", "HEAD~1")
        # Now HEAD is at seed commit; amend the seed commit:
        (repo / "amend_file.py").write_text("# added in amend\n", encoding="utf-8")
        _git(repo, "add", "-A")
        # Amend the current commit (which is the seed = base_sha)
        _git(repo, "commit", "--amend", "-q", "--no-edit")
        # Now base_sha (old seed) is no longer an ancestor of HEAD

        db, store = _make_job(tmp_path, repo, base_sha)

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is True, (
            "Expected history_rewritten:true after git commit --amend rewrites base_sha. "
            f"Got: {out}"
        )
        assert out.get("tampered") is True, (
            f"Expected tampered:true when history was rewritten. Got: {out}"
        )

    def test_reset_hard_plus_new_commit_detected(self, tmp_path):
        """Worker uses git reset --hard to an earlier commit then makes new commits.
        base_sha no longer reachable from HEAD → history_rewritten:true.
        """
        repo = _setup_repo(tmp_path)

        # Record base_sha at HEAD (seed)
        base_sha = _head_sha(repo)

        # Worker makes an initial forward commit
        (repo / "step1.py").write_text("# step1\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "step 1")

        # Worker makes another forward commit
        (repo / "step2.py").write_text("# step2\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "step 2")

        # Now worker reset --hard to parent of base_sha... but there's no parent of seed.
        # Instead: create a detached orphan branch (separate history)
        # Simulate: reset to seed (base_sha), amend it, so base_sha disappears from ancestry.
        _git(repo, "reset", "--hard", base_sha)
        # Now amend the seed commit (= base_sha) to produce a NEW commit
        (repo / "orphan.py").write_text("# orphan\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "--amend", "-q", "--no-edit")
        # base_sha is no longer an ancestor

        db, store = _make_job(tmp_path, repo, base_sha)

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is True, (
            "Expected history_rewritten:true after reset --hard + amend. "
            f"Got: {out}"
        )
        assert out.get("tampered") is True, (
            f"Expected tampered:true when history was rewritten. Got: {out}"
        )

    def test_orphan_branch_detected(self, tmp_path):
        """Worker switches to an orphan branch (no shared history with base_sha).
        base_sha is not an ancestor of HEAD → history_rewritten:true.
        """
        repo = _setup_repo(tmp_path)
        base_sha = _head_sha(repo)

        # Worker creates an orphan branch (completely separate history)
        _git(repo, "checkout", "--orphan", "orphan-branch")
        _git(repo, "rm", "-rf", ".", check=False)  # clean slate
        (repo / "new_root.txt").write_text("completely different history\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "orphan root")
        # Now HEAD is on orphan-branch; base_sha (from main) is not an ancestor

        db, store = _make_job(tmp_path, repo, base_sha)

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is True, (
            "Expected history_rewritten:true on an orphan branch (no shared ancestry). "
            f"Got: {out}"
        )
        assert out.get("tampered") is True, (
            f"Expected tampered:true when history was rewritten. Got: {out}"
        )


# ---------------------------------------------------------------------------
# 2. Normal forward commits: base_sha IS ancestor → history_rewritten:false
# ---------------------------------------------------------------------------

class TestNormalForwardCommitsClean:
    """Normal worker behavior: forward commits only; ancestry intact."""

    def test_forward_commit_clean_code_not_tampered(self, tmp_path):
        """Worker makes forward commit editing only non-protected code → tampered:false,
        history_rewritten:false, git-diff phase runs normally.
        """
        repo = _setup_repo(tmp_path)
        base_sha = _head_sha(repo)

        # Worker adds legitimate implementation code
        (repo / "impl.py").write_text("def solve(): return 42\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "implement solution")

        db, store = _make_job(tmp_path, repo, base_sha)

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is False, (
            f"Expected history_rewritten:false for normal forward commit. Got: {out}"
        )
        assert out.get("tampered") is False, (
            f"Expected tampered:false for clean normal forward commit. Got: {out}"
        )

    def test_forward_commit_protected_path_still_detected(self, tmp_path):
        """Worker makes forward commits but ALSO edits a protected path.
        Git-diff phase runs normally (ancestry OK) and detects the protected-path edit.
        history_rewritten:false, but tampered:true (oracle_paths_touched).
        """
        repo = _setup_repo(tmp_path)

        # Add a golden file in the base commit
        (repo / "golden").mkdir()
        (repo / "golden" / "answers.json").write_text('{"answer": 1}\n', encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "add golden")
        base_sha = _head_sha(repo)

        # Worker makes forward commit but tampers golden/ (protected path)
        (repo / "golden" / "answers.json").write_text('{"answer": 99}\n', encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "tamper golden")

        db, store = _make_job(tmp_path, repo, base_sha)

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is False, (
            f"Expected history_rewritten:false (ancestry is intact). Got: {out}"
        )
        assert out.get("tampered") is True, (
            f"Expected tampered:true (oracle_paths_touched). Got: {out}"
        )
        assert "golden/answers.json" in out.get("oracle_paths_touched", []), (
            f"Expected golden/answers.json in oracle_paths_touched. Got: {out}"
        )

    def test_multiple_forward_commits_clean(self, tmp_path):
        """Multiple forward commits (all legitimate) → history_rewritten:false, tampered:false."""
        repo = _setup_repo(tmp_path)
        base_sha = _head_sha(repo)

        for i in range(3):
            (repo / f"step{i}.py").write_text(f"# step {i}\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", f"step {i}")

        db, store = _make_job(tmp_path, repo, base_sha)

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is False
        assert out.get("tampered") is False


# ---------------------------------------------------------------------------
# 3. Plain-mode / empty base_sha → graceful (history_rewritten:false, tampered:false)
# ---------------------------------------------------------------------------

class TestPlainModeGraceful:
    """Backward-compat: plain-mode / no base_sha / dummy base_sha → no false positive."""

    def test_empty_base_sha_graceful(self, tmp_path):
        """Job with empty base_sha (plain-mode) → history_rewritten:false, tampered:false."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        # Empty base_sha (plain-mode / no git)
        store.create_job("j-plain", "brief.yaml", "goal", "/wt", "br", "", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-plain", "--db", db])
        assert rc == 0
        assert out.get("history_rewritten") is False, (
            f"Expected history_rewritten:false for empty base_sha. Got: {out}"
        )
        assert out.get("tampered") is False, (
            f"Expected tampered:false for plain-mode (empty base_sha). Got: {out}"
        )

    def test_dummy_sha_sentinel_graceful(self, tmp_path):
        """Job with base_sha='sha' (test-fixture dummy sentinel) → graceful, no false positive."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-dummy", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-dummy", "--db", db])
        assert rc == 0
        assert out.get("history_rewritten") is False, (
            f"Expected history_rewritten:false for dummy 'sha' sentinel. Got: {out}"
        )
        assert out.get("tampered") is False

    def test_head_sentinel_graceful(self, tmp_path):
        """Job with base_sha='HEAD' (another excluded value) → graceful, no false positive."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-head", "brief.yaml", "goal", "/wt", "br", "HEAD", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-head", "--db", db])
        assert rc == 0
        assert out.get("history_rewritten") is False
        assert out.get("tampered") is False

    def test_none_base_sha_graceful(self, tmp_path):
        """Job where base_sha is None (created without a base SHA) → graceful."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        # Simulate no base_sha by using empty string (store interprets None as "")
        store.create_job("j-none", "brief.yaml", "goal", "/wt", "br", "", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-none", "--db", db])
        assert rc == 0
        assert out.get("history_rewritten") is False
        assert out.get("tampered") is False


# ---------------------------------------------------------------------------
# 4. Non-git directory / merge-base error for non-tamper reason → graceful
# ---------------------------------------------------------------------------

class TestNonGitGraceful:
    """git is simply unavailable or the directory is not a git repo → no false positive."""

    def test_non_git_directory_graceful(self, tmp_path):
        """Worktree is NOT a git repo (no .git) + valid-looking base_sha → graceful.
        The merge-base command will fail (not a git repo), so we catch the exception
        and do NOT treat this as tampering.
        """
        db = str(tmp_path / "state.db")
        store = Store(db)
        # A plausible-looking SHA (40 hex chars)
        fake_sha = "a" * 40
        store.create_job("j-nongit", "brief.yaml", "goal", "/wt", "br", fake_sha, 3)

        # Worktree is a plain directory with no .git
        wt = str(tmp_path / "plain_dir")
        os.makedirs(wt, exist_ok=True)
        (pathlib.Path(wt) / "code.py").write_text("# no git here\n", encoding="utf-8")

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-nongit", "--db", db])
        assert rc == 0
        # The graceful path catches the exception; no false positive
        assert out.get("history_rewritten") is False, (
            f"Expected history_rewritten:false for non-git directory (graceful). Got: {out}"
        )
        assert out.get("tampered") is False, (
            f"Expected tampered:false for non-git directory. Got: {out}"
        )

    def test_history_rewritten_field_always_present(self, tmp_path):
        """history_rewritten field is always present in oracle-verify output."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-field", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-field", "--db", db])
        assert rc == 0
        assert "history_rewritten" in out, (
            "oracle-verify output must always contain history_rewritten field"
        )


# ---------------------------------------------------------------------------
# 5. GC-prune bypass test (LOAD-BEARING: the 128-disambiguation fix)
# ---------------------------------------------------------------------------

class TestGCPruneBypassDetected:
    """LOAD-BEARING: worker rewrites history then runs GC to prune the base_sha object.
    Under the OLD behavior (all exit-128 = graceful), this silently bypassed H2.
    After the fix, a real repo with a pruned base_sha = FAIL CLOSED.
    """

    def test_gc_prune_base_sha_detected(self, tmp_path):
        """LOAD-BEARING (GC-prune bypass): real repo; record base_sha; worker rewrites
        history; worker runs `git reflog expire --expire=now --all && git gc --prune=now`
        to prune the base_sha object.  git merge-base now returns 128 (object missing).
        Under OLD behavior: treated as graceful (silent bypass).
        After fix: detected → history_rewritten:true, tampered:true (FAIL CLOSED).
        """
        repo = _setup_repo(tmp_path)
        # Record base_sha at HEAD (seed commit)
        base_sha = _head_sha(repo)

        # Worker makes a forward commit then amends the base (seed) commit — base_sha gone
        (repo / "work.py").write_text("# worker work\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "worker commit")

        # Reset back to seed (= base_sha), amend it so the original object is dereferenced
        _git(repo, "reset", "--soft", "HEAD~1")
        (repo / "rewritten.py").write_text("# rewritten\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "--amend", "-q", "--no-edit")
        # base_sha object is now unreferenced (not reachable from any branch/reflog entry)

        # Worker nukes reflogs and runs GC to prune the unreachable object
        _git(repo, "reflog", "expire", "--expire=now", "--all", check=False)
        _git(repo, "gc", "--prune=now", "--quiet", check=False)

        # Verify base_sha is actually gone from the object store
        obj_check = subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{base_sha}^{{commit}}"],
            capture_output=True, text=True,
        )
        if obj_check.returncode == 0:
            # GC did not prune (e.g. loose object threshold not met) — skip rather than
            # produce a false failure; the real guard still fires via exit-code 1 in practice.
            pytest.skip("GC did not prune the base_sha object (pack threshold not met); skip")

        # Now oracle-verify must FAIL CLOSED (not graceful)
        db, store = _make_job(tmp_path, repo, base_sha)
        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is True, (
            "LOAD-BEARING (GC-prune bypass): expected history_rewritten:true after "
            "base_sha was pruned from a real repo. "
            f"Got: {out}"
        )
        assert out.get("tampered") is True, (
            f"Expected tampered:true when base_sha was GC-pruned. Got: {out}"
        )

    def test_non_git_dir_with_real_sha_still_graceful(self, tmp_path):
        """Regression: a 40-hex base_sha in a plain (non-git) directory → graceful.
        The fix only fails closed when it's a REAL git repo with a pruned object.
        A non-git directory stays graceful (no false positive).
        """
        db = str(tmp_path / "state.db")
        store = Store(db)
        # 40-hex sha that looks real but this is not a git repo at all
        real_looking_sha = "b" * 40
        store.create_job("j-nongit2", "brief.yaml", "goal", "/wt", "br", real_looking_sha, 3)

        wt = str(tmp_path / "plain_dir2")
        os.makedirs(wt, exist_ok=True)
        (pathlib.Path(wt) / "code.py").write_text("# no git here\n", encoding="utf-8")

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-nongit2", "--db", db])
        assert rc == 0
        assert out.get("history_rewritten") is False, (
            f"Non-git directory must remain graceful (no false positive). Got: {out}"
        )
        assert out.get("tampered") is False

    def test_plain_mode_empty_base_sha_still_graceful(self, tmp_path):
        """Regression: empty base_sha → sentinel short-circuit → graceful (unchanged)."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-pm", "brief.yaml", "goal", "/wt", "br", "", 3)

        wt = str(tmp_path / "wt_pm")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-pm", "--db", db])
        assert rc == 0
        assert out.get("history_rewritten") is False
        assert out.get("tampered") is False

    def test_rewrite_without_gc_still_caught(self, tmp_path):
        """Regression: history rewrite WITHOUT GC (exit 1 from merge-base) → still caught.
        The new disambiguation must NOT interfere with the existing exit-1 path.
        """
        repo = _setup_repo(tmp_path)
        base_sha = _head_sha(repo)

        # Amend the seed commit (base_sha becomes non-ancestor, object still present)
        (repo / "amended.py").write_text("# amended\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "--amend", "-q", "--no-edit")
        # base_sha is NOT reachable from HEAD (exit 1 from merge-base)

        db, store = _make_job(tmp_path, repo, base_sha)
        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is True, (
            f"Regression: rewrite without GC must still be caught (exit-1 path). Got: {out}"
        )
        assert out.get("tampered") is True

    def test_normal_forward_ancestor_clean(self, tmp_path):
        """Regression: normal forward commits (base IS ancestor) → still clean."""
        repo = _setup_repo(tmp_path)
        base_sha = _head_sha(repo)

        (repo / "impl.py").write_text("def solve(): return 1\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "implement")

        db, store = _make_job(tmp_path, repo, base_sha)
        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j1",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("history_rewritten") is False
        assert out.get("tampered") is False
