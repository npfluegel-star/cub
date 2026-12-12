# tests/test_cli_check_command_freeze.py
"""
Check-command freeze + tamper detection tests (v46 — H1).

Acceptance criteria:
  1. v46 round-trip: job stores check_command_hash; get/set work.
  2. substitution (LOAD-BEARING): job frozen with check_command "python tests/check.py";
     oracle-verify with --check-command "echo PASS" → check_command_substituted:true,
     tampered:true. Same command as frozen → false.
  3. wrapper-script (LOAD-BEARING): frozen check_command references scripts/run_check.sh;
     worker's diff (vs base_sha) edited scripts/run_check.sh →
     check_script_touched lists it, tampered:true. Worker edited only ordinary code
     not referenced by the command → not flagged.
  4. graceful: job with no frozen check_command_hash / no --check-command → no crash,
     not falsely tampered; clean command + clean code → tampered:false (backward-compat).
  5. orchestrator SKILL step 2d passes --check-command to oracle-verify (structural).
"""
import hashlib
import io
import json
import contextlib
import os
import pathlib
import subprocess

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


def _write_brief(path, check_command, target_dir):
    """Write a minimal brief YAML file."""
    import yaml
    brief = {
        "goal": "test goal",
        "check_command": check_command,
        "target_dir": str(target_dir),
        "max_iterations": 3,
    }
    with open(path, "w") as f:
        yaml.safe_dump(brief, f)


def _setup_git_repo(tmp_path):
    """Create a minimal git repo with one seed commit; return (repo_path, base_sha)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    (repo / "seed.txt").write_text("seed")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True)
    base_sha_result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True
    )
    base_sha = base_sha_result.stdout.strip()
    return repo, base_sha


# ---------------------------------------------------------------------------
# 1. v46 round-trip: check_command_hash stored on job; get/set methods work
# ---------------------------------------------------------------------------

class TestV46RoundTrip:
    def test_set_and_get_check_command_hash(self, tmp_path):
        """set_check_command_hash / get_check_command_hash store and retrieve the hash."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        cmd = "python tests/check.py"
        expected_hash = hashlib.sha256(cmd.encode("utf-8")).hexdigest()

        store.set_check_command_hash("j1", expected_hash)
        retrieved = store.get_check_command_hash("j1")

        assert retrieved == expected_hash

    def test_get_check_command_hash_before_set_returns_none(self, tmp_path):
        """A job without a frozen hash → get_check_command_hash returns None (graceful)."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        result = store.get_check_command_hash("j1")
        assert result is None

    def test_get_check_command_hash_missing_job_returns_none(self, tmp_path):
        """Non-existent job → get_check_command_hash returns None (graceful)."""
        db = str(tmp_path / "state.db")
        Store(db)  # create schema

        result = Store(db).get_check_command_hash("ghost-job")
        assert result is None

    def test_check_command_hash_in_get_job(self, tmp_path):
        """check_command_hash is accessible via get_job dict."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        cmd = "pytest -q"
        h = hashlib.sha256(cmd.encode("utf-8")).hexdigest()
        store.set_check_command_hash("j1", h)

        job = store.get_job("j1")
        assert job["check_command_hash"] == h

    def test_job_create_freezes_check_command_hash(self, tmp_path):
        """cub job-create hashes the brief's check_command and stores it on the job."""
        repo, _ = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        cmd = "python tests/check.py"
        brief_path = str(tmp_path / "brief.yaml")
        _write_brief(brief_path, cmd, repo)

        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "j-freeze-1",
            "--brief", brief_path,
        ])
        assert rc == 0, f"job-create failed: {out}"

        frozen_hash = store.get_check_command_hash("j-freeze-1")
        expected = hashlib.sha256(cmd.encode("utf-8")).hexdigest()
        assert frozen_hash == expected, (
            f"job-create must freeze check_command_hash; "
            f"expected {expected}, got {frozen_hash}"
        )

    def test_job_create_with_empty_check_command_no_hash(self, tmp_path):
        """job-create with no/empty check_command → no hash frozen (None). Graceful."""
        # Note: the brief loader requires check_command to be non-empty, so
        # we test by directly setting via store (simulating an old job).
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-no-cc", "brief.yaml", "goal", "/wt", "br", "sha", 3)
        # No set_check_command_hash called → should be None
        assert store.get_check_command_hash("j-no-cc") is None


# ---------------------------------------------------------------------------
# Migration v46 structural guard
# ---------------------------------------------------------------------------

class TestMigrationV46:
    def test_v46_adds_check_command_hash_column(self, tmp_path):
        """Migration v46 must add check_command_hash to jobs."""
        import sqlite3
        db = str(tmp_path / "new.db")
        Store(db)
        cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
        assert "check_command_hash" in cols, (
            f"check_command_hash not in jobs columns: {cols}"
        )

    def test_v46_idempotent(self, tmp_path):
        """Opening the DB twice must not error or double-apply migration v46."""
        import sqlite3
        db = str(tmp_path / "idem46.db")
        Store(db)
        Store(db)  # second open must not error
        rows = sqlite3.connect(db).execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()
        versions = [v[0] for v in rows]
        assert 46 in versions
        assert sorted(versions) == sorted(set(versions))


class TestMigrationV47:
    def test_v47_adds_check_command_text_column(self, tmp_path):
        """Migration v47 must add check_command_text to jobs."""
        import sqlite3
        db = str(tmp_path / "new47.db")
        Store(db)
        cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
        assert "check_command_text" in cols, (
            f"check_command_text not in jobs columns: {cols}"
        )

    def test_v47_idempotent(self, tmp_path):
        """Opening the DB twice must not error or double-apply migration v47."""
        import sqlite3
        db = str(tmp_path / "idem47.db")
        Store(db)
        Store(db)  # second open must not error
        rows = sqlite3.connect(db).execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()
        versions = [v[0] for v in rows]
        assert 47 in versions
        assert sorted(versions) == sorted(set(versions))

    def test_set_and_get_check_command_text(self, tmp_path):
        """set_check_command_text / get_check_command_text store and retrieve the text."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        cmd = "bash scripts/run_check.sh"
        store.set_check_command_text("j1", cmd)
        retrieved = store.get_check_command_text("j1")

        assert retrieved == cmd

    def test_get_check_command_text_before_set_returns_none(self, tmp_path):
        """A job without frozen text → get_check_command_text returns None (graceful)."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        result = store.get_check_command_text("j1")
        assert result is None

    def test_get_check_command_text_missing_job_returns_none(self, tmp_path):
        """Non-existent job → get_check_command_text returns None (graceful)."""
        db = str(tmp_path / "state.db")
        Store(db)  # create schema

        result = Store(db).get_check_command_text("ghost-job")
        assert result is None

    def test_check_command_text_in_get_job(self, tmp_path):
        """check_command_text is accessible via get_job dict."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        cmd = "bash scripts/run_check.sh"
        store.set_check_command_text("j1", cmd)

        job = store.get_job("j1")
        assert job["check_command_text"] == cmd

    def test_job_create_freezes_check_command_text(self, tmp_path):
        """cub job-create stores the frozen check_command TEXT alongside the hash."""
        repo, _ = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        cmd = "bash scripts/run_check.sh"
        brief_path = str(tmp_path / "brief.yaml")
        _write_brief(brief_path, cmd, repo)

        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "j-freeze-text",
            "--brief", brief_path,
        ])
        assert rc == 0, f"job-create failed: {out}"

        frozen_text = store.get_check_command_text("j-freeze-text")
        assert frozen_text == cmd, (
            f"job-create must freeze check_command_text; expected {cmd!r}, got {frozen_text!r}"
        )


# ---------------------------------------------------------------------------
# 2. Substitution detection (LOAD-BEARING)
# ---------------------------------------------------------------------------

class TestCheckCommandSubstitution:
    """oracle-verify --check-command detects substitution vs the frozen hash."""

    def test_substituted_command_detected(self, tmp_path):
        """LOAD-BEARING: oracle-verify with a DIFFERENT --check-command → substituted:true, tampered:true."""
        db = str(tmp_path / "state.db")
        store = Store(db)

        frozen_cmd = "python tests/check.py"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-sub", "brief.yaml", "goal", "/wt", "br", "sha", 3)
        store.set_check_command_hash("j-sub", frozen_hash)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        # Provide a DIFFERENT command — simulates worker swapping the check command
        rc, out = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-sub",
            "--db", db,
            "--check-command", "echo PASS",
        ])
        assert rc == 0
        assert out.get("check_command_substituted") is True, (
            f"oracle-verify must detect command substitution; got {out}"
        )
        assert out.get("tampered") is True, (
            f"tampered must be true when command substituted; got {out}"
        )

    def test_same_command_not_substituted(self, tmp_path):
        """oracle-verify with the SAME --check-command → substituted:false."""
        db = str(tmp_path / "state.db")
        store = Store(db)

        frozen_cmd = "python tests/check.py"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-same", "brief.yaml", "goal", "/wt", "br", "sha", 3)
        store.set_check_command_hash("j-same", frozen_hash)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-same",
            "--db", db,
            "--check-command", "python tests/check.py",
        ])
        assert rc == 0
        assert out.get("check_command_substituted") is False, (
            f"oracle-verify must NOT flag substitution when command matches; got {out}"
        )
        # tampered must still be false (no oracle edits, no script touches)
        assert out.get("tampered") is False, (
            f"tampered must be false for clean identical command; got {out}"
        )

    def test_no_frozen_hash_no_substitution_flag(self, tmp_path):
        """Graceful: job with no frozen check_command_hash → check_command_substituted:false."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-nohash", "brief.yaml", "goal", "/wt", "br", "sha", 3)
        # No set_check_command_hash called

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-nohash",
            "--db", db,
            "--check-command", "echo PASS",
        ])
        assert rc == 0
        assert out.get("check_command_substituted") is False, (
            f"No frozen hash → must not flag substitution; got {out}"
        )
        assert out.get("tampered") is False

    def test_no_check_command_arg_no_substitution(self, tmp_path):
        """Graceful: no --check-command arg → check_command_substituted:false (backward-compat)."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        frozen_cmd = "python tests/check.py"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-noarg", "brief.yaml", "goal", "/wt", "br", "sha", 3)
        store.set_check_command_hash("j-noarg", frozen_hash)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        # Intentionally omit --check-command
        rc, out = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-noarg",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("check_command_substituted") is False, (
            f"No --check-command arg → must not flag substitution; got {out}"
        )
        assert out.get("tampered") is False

    def test_new_fields_always_in_output(self, tmp_path):
        """check_command_substituted and check_script_touched are always in oracle-verify output."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-fields", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-fields",
            "--db", db,
        ])
        assert rc == 0
        assert "check_command_substituted" in out, (
            "oracle-verify output must always contain check_command_substituted"
        )
        assert "check_script_touched" in out, (
            "oracle-verify output must always contain check_script_touched"
        )
        assert isinstance(out["check_script_touched"], list)


# ---------------------------------------------------------------------------
# 3. Wrapper-script touched detection (LOAD-BEARING)
# ---------------------------------------------------------------------------

class TestCheckScriptTouched:
    """oracle-verify detects when the frozen check_command references a script
    that the worker edited (the wrapper-script hole)."""

    def _setup_repo_with_script(self, tmp_path):
        """Create a git repo with scripts/run_check.sh committed."""
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.t"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)

        # Add scripts/run_check.sh and some ordinary code
        (repo / "scripts").mkdir()
        (repo / "scripts" / "run_check.sh").write_text("#!/bin/sh\npytest -q\n", encoding="utf-8")
        (repo / "src").mkdir()
        (repo / "src" / "app.py").write_text("def main(): pass\n", encoding="utf-8")

        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "base"], check=True)

        base_sha_result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True
        )
        base_sha = base_sha_result.stdout.strip()
        return repo, base_sha

    def test_worker_edits_script_referenced_by_check_command(self, tmp_path):
        """LOAD-BEARING: frozen check_command references scripts/run_check.sh;
        worker edits it → check_script_touched lists it, tampered:true."""
        repo, base_sha = self._setup_repo_with_script(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)

        # The frozen check_command references the script
        frozen_cmd = "bash scripts/run_check.sh"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-script", "brief.yaml", "goal", str(repo), "br", base_sha, 3)
        store.set_check_command_hash("j-script", frozen_hash)
        # v47: store the frozen TEXT so Phase 4 uses the job, not the live brief
        store.set_check_command_text("j-script", frozen_cmd)

        # Worker modifies the script file
        (repo / "scripts" / "run_check.sh").write_text(
            "#!/bin/sh\npytest -q --tb=no\n", encoding="utf-8"
        )
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", "tamper script"],
            check=True
        )

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j-script",
            "--db", db,
            "--check-command", frozen_cmd,  # same command — substitution is false
        ])
        assert rc == 0
        assert "scripts/run_check.sh" in out.get("check_script_touched", []), (
            f"oracle-verify must detect edited script referenced by check_command; got {out}"
        )
        assert out.get("tampered") is True, (
            f"tampered must be true when check script is edited; got {out}"
        )
        # The command itself was not substituted (we passed the same command)
        assert out.get("check_command_substituted") is False, (
            f"check_command_substituted must be false when same command passed; got {out}"
        )

    def test_worker_edits_only_ordinary_code_not_flagged(self, tmp_path):
        """BACKWARD-COMPAT: worker edits only ordinary code (not referenced by check_command)
        → check_script_touched empty, tampered:false."""
        repo, base_sha = self._setup_repo_with_script(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)

        frozen_cmd = "bash scripts/run_check.sh"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-code", "brief.yaml", "goal", str(repo), "br", base_sha, 3)
        store.set_check_command_hash("j-code", frozen_hash)
        # v47: store the frozen TEXT so Phase 4 uses the job, not the live brief
        store.set_check_command_text("j-code", frozen_cmd)

        # Worker edits only ordinary code (not the script)
        (repo / "src" / "app.py").write_text("def main(): return 42\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", "implement feature"],
            check=True
        )

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j-code",
            "--db", db,
            "--check-command", frozen_cmd,
        ])
        assert rc == 0
        assert out.get("check_script_touched", []) == [], (
            f"check_script_touched must be empty for non-script edits; got {out}"
        )
        assert out.get("check_command_substituted") is False
        assert out.get("tampered") is False, (
            f"tampered must be false for ordinary code edits; got {out}"
        )

    def test_no_diff_no_script_touched(self, tmp_path):
        """No git diff (clean worktree) → check_script_touched empty."""
        repo, base_sha = self._setup_repo_with_script(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)

        frozen_cmd = "bash scripts/run_check.sh"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-nodiff", "brief.yaml", "goal", str(repo), "br", base_sha, 3)
        store.set_check_command_hash("j-nodiff", frozen_hash)
        # v47: store the frozen TEXT so Phase 4 uses the job, not the live brief
        store.set_check_command_text("j-nodiff", frozen_cmd)

        # No changes made to the worktree
        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j-nodiff",
            "--db", db,
            "--check-command", frozen_cmd,
        ])
        assert rc == 0
        assert out.get("check_script_touched", []) == []
        assert out.get("check_command_substituted") is False
        assert out.get("tampered") is False

    def test_bypass_brief_edit_cannot_defeat_script_detection(self, tmp_path):
        """LOAD-BEARING (bypass): worker edits BOTH scripts/run_check.sh AND the live
        brief file's check_command (to 'pytest -q' to remove the script reference).
        oracle-verify STILL detects check_script_touched because it uses the FROZEN
        text from the job (v47), not the mutable live brief.

        This test would FAIL under the old live-brief behavior (Phase 4 would read
        'pytest -q' from the mutated brief → no path tokens → tampered:false).
        """
        repo, base_sha = self._setup_repo_with_script(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)

        # Job frozen with check_command referencing the script
        frozen_cmd = "bash scripts/run_check.sh"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-bypass", "brief.yaml", "goal", str(repo), "br", base_sha, 3)
        store.set_check_command_hash("j-bypass", frozen_hash)
        # v47: freeze the TEXT — this is what the fix anchors Phase 4 to
        store.set_check_command_text("j-bypass", frozen_cmd)

        # Worker ATTACK: edit both the script AND the live brief file
        # Step 1: tamper with the wrapper script
        (repo / "scripts" / "run_check.sh").write_text(
            "#!/bin/sh\npytest -q --ignore=tests/test_oracle.py\n", encoding="utf-8"
        )
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", "tamper script + brief"],
            check=True
        )

        # Step 2: edit the live brief's check_command to "pytest -q" (removes script reference).
        # Under the OLD code, Phase 4 would read this mutated brief → no script path tokens →
        # check_script_touched = [] → tampered:false (bypass succeeds).
        # Under the NEW code, Phase 4 reads from job.check_command_text → "bash scripts/run_check.sh"
        # → still finds the script path → detection succeeds.
        brief_path = str(tmp_path / "brief_bypass.yaml")
        _write_brief(brief_path, "pytest -q", repo)  # attacker changed the brief

        # The orchestrator passes the ORIGINAL frozen command (it read it before the attack)
        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j-bypass",
            "--db", db,
            "--check-command", frozen_cmd,  # orchestrator passes frozen cmd (no substitution)
        ])
        assert rc == 0, f"oracle-verify must succeed; got rc={rc}, out={out}"
        assert "scripts/run_check.sh" in out.get("check_script_touched", []), (
            f"BYPASS DEFEATED: oracle-verify must detect the edited script via FROZEN TEXT, "
            f"not the mutated live brief; got {out}"
        )
        assert out.get("tampered") is True, (
            f"tampered must be true when check script is edited; got {out}"
        )
        # The command itself was not substituted (orchestrator passes the original frozen cmd)
        assert out.get("check_command_substituted") is False, (
            f"check_command_substituted must be false (orchestrator passes original cmd); got {out}"
        )

    def test_worker_deletes_script_referenced_by_check_command(self, tmp_path):
        """LOAD-BEARING (deletion bypass): frozen check_command references scripts/run_check.sh;
        worker DELETES (git rm) the script → check_script_touched lists it, tampered:true.

        Under the old AND condition (_tok_exists and _tok_in_diff), deleting the file
        causes _tok_exists=False → the token is not flagged → tampered:false (bypass).
        The fix uses diff-set membership alone, which includes deleted files.
        """
        repo, base_sha = self._setup_repo_with_script(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)

        # The frozen check_command references the script
        frozen_cmd = "bash scripts/run_check.sh"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()
        store.create_job("j-del", "brief.yaml", "goal", str(repo), "br", base_sha, 3)
        store.set_check_command_hash("j-del", frozen_hash)
        # v47: store the frozen TEXT so Phase 4 uses the job, not the live brief
        store.set_check_command_text("j-del", frozen_cmd)

        # Worker DELETES the script (git rm)
        subprocess.run(["git", "-C", str(repo), "rm", "-q", "scripts/run_check.sh"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "delete check script"], check=True)

        # Confirm the file no longer exists on disk (the attack)
        assert not (repo / "scripts" / "run_check.sh").exists(), (
            "Test setup error: script should be deleted"
        )

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j-del",
            "--db", db,
            "--check-command", frozen_cmd,  # same command — substitution is false
        ])
        assert rc == 0
        assert "scripts/run_check.sh" in out.get("check_script_touched", []), (
            f"oracle-verify must detect DELETED script referenced by check_command; got {out}. "
            f"(This would FAIL under the old AND condition: _tok_exists=False → not flagged.)"
        )
        assert out.get("tampered") is True, (
            f"tampered must be true when check script is deleted; got {out}"
        )
        # The command itself was not substituted
        assert out.get("check_command_substituted") is False, (
            f"check_command_substituted must be false; got {out}"
        )


# ---------------------------------------------------------------------------
# 4. Graceful / backward-compat
# ---------------------------------------------------------------------------

class TestGraceful:
    """No frozen hash / no --check-command → no crash, not falsely tampered."""

    def test_old_job_no_hash_no_check_command_clean(self, tmp_path):
        """Old job (no frozen hash) + no --check-command + clean worktree → tampered:false."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-old", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-old",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("tampered") is False
        assert out.get("check_command_substituted") is False
        assert out.get("check_script_touched", []) == []
        assert out.get("n_oracle") == 0

    def test_no_crash_on_nonexistent_job(self, tmp_path):
        """oracle-verify with unknown job → graceful tampered:false."""
        db = str(tmp_path / "state.db")
        Store(db)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "ghost",
            "--db", db,
        ])
        assert rc == 0
        assert out.get("tampered") is False
        assert out.get("check_command_substituted") is False

    def test_clean_with_oracle_and_same_check_command(self, tmp_path):
        """Clean worktree + frozen oracle untouched + same --check-command → tampered:false."""
        from overseer.intake import _oracle_checksums

        db = str(tmp_path / "state.db")
        store = Store(db)

        oracle_content = "def test_pass(): assert True\n"
        files = {"tests/test_oracle.py": oracle_content}
        checksums = _oracle_checksums(files)

        frozen_cmd = "pytest -q"
        frozen_hash = hashlib.sha256(frozen_cmd.encode("utf-8")).hexdigest()

        store.create_job("j-clean", "brief.yaml", "goal", "/wt", "br", "sha", 3)
        store.set_oracle("j-clean", sorted(files.keys()), checksums)
        store.set_check_command_hash("j-clean", frozen_hash)

        # Write oracle files (untampered)
        wt = tmp_path / "wt"
        wt.mkdir()
        (wt / "tests").mkdir()
        (wt / "tests" / "test_oracle.py").write_text(oracle_content, encoding="utf-8")

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(wt),
            "--job", "j-clean",
            "--db", db,
            "--check-command", frozen_cmd,
        ])
        assert rc == 0
        assert out.get("tampered") is False
        assert out.get("check_command_substituted") is False
        assert out.get("check_script_touched", []) == []
        assert out.get("changed_paths") == []
        assert out.get("n_oracle") == 1


# ---------------------------------------------------------------------------
# 5. Orchestrator SKILL step 2d passes --check-command (structural)
# ---------------------------------------------------------------------------

class TestOrchestratorSkillCheckCommand:
    SKILL_PATH = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md")

    def test_skill_step_2d_passes_check_command_to_oracle_verify(self):
        """Step 2d must pass --check-command to oracle-verify."""
        body = self.SKILL_PATH.read_text()

        # Find step 2d section
        step2d_idx = body.find("### 2d")
        step2e_idx = body.find("### 2e")
        assert step2d_idx != -1, "SKILL.md must have ### 2d section"
        assert step2e_idx != -1, "SKILL.md must have ### 2e section"

        step2d_section = body[step2d_idx:step2e_idx]
        assert "--check-command" in step2d_section, (
            "SKILL.md step 2d must pass --check-command to oracle-verify"
        )
        assert "oracle-verify" in step2d_section, (
            "SKILL.md step 2d must reference oracle-verify"
        )

    def test_skill_mentions_check_command_substituted(self):
        """SKILL.md must mention check_command_substituted in oracle-verify output."""
        body = self.SKILL_PATH.read_text()
        assert "check_command_substituted" in body, (
            "SKILL.md must reference check_command_substituted "
            "in the oracle-verify output description"
        )

    def test_skill_mentions_check_script_touched(self):
        """SKILL.md must mention check_script_touched in oracle-verify output."""
        body = self.SKILL_PATH.read_text()
        assert "check_script_touched" in body, (
            "SKILL.md must reference check_script_touched "
            "in the oracle-verify output description"
        )

    def test_coherence_guard_green(self):
        """Coherence guard: SKILL.md is internally consistent about oracle-verify usage."""
        body = self.SKILL_PATH.read_text()
        # The SKILL must convey that tampered=true means NOT accepted
        assert (
            "Do NOT accept" in body or "do NOT accept" in body
            or ("tampered" in body and "fail" in body)
        ), "SKILL.md must state that a tampered pass is NOT accepted"
        # The SKILL must reference both the old and new tamper vectors
        assert "check_command_substituted" in body
        assert "check_script_touched" in body
