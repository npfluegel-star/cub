# tests/test_cli_oracle_verify.py
"""
Oracle freeze + tamper-reject tests (O1).

Acceptance criteria:
  1. v45 round-trip: oracle_paths + oracle_checksums stored on job; get/set work.
  2. oracle-verify CLEAN: byte-identical oracle files → tampered:false.
  3. oracle-verify TAMPERED (LOAD-BEARING): modified oracle file → tampered:true,
     changed_paths=[that path]; deleted oracle file → missing_paths populated.
  4. Code-only change (non-oracle file edited, oracle untouched) → tampered:false.
  5. No-frozen-oracle job (old/no test_files) → tampered:false, n_oracle:0 (graceful).
  6. Orchestrator SKILL step 2d references cub oracle-verify gating the pass + the
     revision message (structural coherence guard).
"""
import io
import json
import os
import contextlib
import pathlib
import pytest

from overseer import cli
from overseer.store import Store
from overseer.intake import _oracle_checksums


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


def _make_worktree(tmp_path, files: dict[str, str]) -> str:
    """Write a set of repo-relative files into a temp directory and return the dir."""
    wt = tmp_path / "worktree"
    wt.mkdir(exist_ok=True)
    for rel, content in files.items():
        p = wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return str(wt)


# ---------------------------------------------------------------------------
# 1. v45 round-trip: set_oracle / get_oracle
# ---------------------------------------------------------------------------

class TestV45RoundTrip:
    def test_set_and_get_oracle(self, tmp_path):
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        paths = ["tests/test_foo.py", "tests/golden.json"]
        checksums = {"tests/test_foo.py": "aabb" * 16, "tests/golden.json": "ccdd" * 16}

        store.set_oracle("j1", paths, checksums)

        oracle = store.get_oracle("j1")
        assert oracle["oracle_paths"] == paths
        assert oracle["oracle_checksums"] == checksums

    def test_get_oracle_before_set_returns_empty(self, tmp_path):
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)

        oracle = store.get_oracle("j1")
        assert oracle["oracle_paths"] == []
        assert oracle["oracle_checksums"] == {}

    def test_get_oracle_missing_job_returns_empty(self, tmp_path):
        db = str(tmp_path / "state.db")
        store = Store(db)
        oracle = store.get_oracle("nonexistent-job")
        assert oracle["oracle_paths"] == []
        assert oracle["oracle_checksums"] == {}

    def test_oracle_fields_in_get_job(self, tmp_path):
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal G", "/wt", "br", "sha", 3)
        store.set_oracle("j1", ["tests/a.py"], {"tests/a.py": "ff" * 32})
        job = store.get_job("j1")
        assert job["oracle_paths"] == ["tests/a.py"]
        assert job["oracle_checksums"] == {"tests/a.py": "ff" * 32}

    def test_oracle_checksums_helper(self):
        """_oracle_checksums produces deterministic sha256 hashes."""
        import hashlib
        files = {"tests/foo.py": "def test(): pass\n", "tests/bar.py": "x = 1\n"}
        result = _oracle_checksums(files)
        assert set(result.keys()) == {"tests/foo.py", "tests/bar.py"}
        for path, content in files.items():
            expected = hashlib.sha256(content.encode("utf-8")).hexdigest()
            assert result[path] == expected, f"hash mismatch for {path}"


# ---------------------------------------------------------------------------
# 2. oracle-verify CLEAN
# ---------------------------------------------------------------------------

class TestOracleVerifyClean:
    def test_clean_worktree_not_tampered(self, tmp_path):
        """byte-identical oracle files → tampered:false, changed_paths:[]"""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        oracle_content = "def test_pass(): assert True\n"
        files = {"tests/test_oracle.py": oracle_content}
        checksums = _oracle_checksums(files)
        store.set_oracle("j1", sorted(files.keys()), checksums)

        wt = _make_worktree(tmp_path, files)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j1", "--db", db])
        assert rc == 0
        assert out["tampered"] is False
        assert out["changed_paths"] == []
        assert out["missing_paths"] == []
        assert out["n_oracle"] == 1

    def test_clean_multiple_oracle_files(self, tmp_path):
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        files = {
            "tests/test_a.py": "# test a\ndef test_it(): pass\n",
            "tests/golden.json": '{"key": "value"}\n',
        }
        checksums = _oracle_checksums(files)
        store.set_oracle("j1", sorted(files.keys()), checksums)

        wt = _make_worktree(tmp_path, files)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j1", "--db", db])
        assert rc == 0
        assert out["tampered"] is False
        assert out["changed_paths"] == []
        assert out["missing_paths"] == []
        assert out["n_oracle"] == 2


# ---------------------------------------------------------------------------
# 3. oracle-verify TAMPERED (LOAD-BEARING)
# ---------------------------------------------------------------------------

class TestOracleVerifyTampered:
    def test_modified_oracle_detected(self, tmp_path):
        """Modify a frozen oracle file in the worktree → tampered:true, changed_paths=[path]."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        original = "def test_pass(): assert True\n"
        files = {"tests/test_oracle.py": original}
        checksums = _oracle_checksums(files)
        store.set_oracle("j1", sorted(files.keys()), checksums)

        # Write the ORIGINAL content first
        wt_path = tmp_path / "worktree"
        wt_path.mkdir()
        (wt_path / "tests").mkdir()
        (wt_path / "tests" / "test_oracle.py").write_text(original, encoding="utf-8")

        # Worker tampers the oracle file
        (wt_path / "tests" / "test_oracle.py").write_text(
            "def test_pass(): assert False  # tampered\n", encoding="utf-8"
        )

        rc, out = _run(["oracle-verify", "--worktree", str(wt_path), "--job", "j1", "--db", db])
        assert rc == 0
        assert out["tampered"] is True
        assert "tests/test_oracle.py" in out["changed_paths"]
        assert out["missing_paths"] == []
        assert out["n_oracle"] == 1

    def test_deleted_oracle_detected(self, tmp_path):
        """Delete a frozen oracle file in the worktree → tampered:true, missing_paths=[path]."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        original = "def test_pass(): assert True\n"
        files = {"tests/test_oracle.py": original}
        checksums = _oracle_checksums(files)
        store.set_oracle("j1", sorted(files.keys()), checksums)

        # Worktree does NOT have the oracle file (worker deleted it)
        wt_path = tmp_path / "worktree"
        wt_path.mkdir()

        rc, out = _run(["oracle-verify", "--worktree", str(wt_path), "--job", "j1", "--db", db])
        assert rc == 0
        assert out["tampered"] is True
        assert "tests/test_oracle.py" in out["missing_paths"]
        assert out["changed_paths"] == []
        assert out["n_oracle"] == 1

    def test_both_changed_and_missing(self, tmp_path):
        """Multiple oracle files: one changed, one deleted → tampered:true with both lists."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        files = {
            "tests/test_a.py": "# unchanged original\n",
            "tests/test_b.py": "# to be modified\n",
            "tests/test_c.py": "# to be deleted\n",
        }
        checksums = _oracle_checksums(files)
        store.set_oracle("j1", sorted(files.keys()), checksums)

        wt_path = tmp_path / "worktree"
        wt_path.mkdir()
        (wt_path / "tests").mkdir()
        # test_a: unchanged (clean)
        (wt_path / "tests" / "test_a.py").write_text(files["tests/test_a.py"], encoding="utf-8")
        # test_b: modified
        (wt_path / "tests" / "test_b.py").write_text("# TAMPERED\n", encoding="utf-8")
        # test_c: deleted (not written)

        rc, out = _run(["oracle-verify", "--worktree", str(wt_path), "--job", "j1", "--db", db])
        assert rc == 0
        assert out["tampered"] is True
        assert "tests/test_b.py" in out["changed_paths"]
        assert "tests/test_c.py" in out["missing_paths"]
        assert "tests/test_a.py" not in out["changed_paths"]
        assert "tests/test_a.py" not in out["missing_paths"]
        assert out["n_oracle"] == 3


# ---------------------------------------------------------------------------
# 4. Code-only change: non-oracle file edited, oracle untouched → tampered:false
# ---------------------------------------------------------------------------

class TestCodeOnlyChange:
    def test_non_oracle_edit_not_tampered(self, tmp_path):
        """A legitimate worker edits non-oracle files only → tampered:false (backward-compat)."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        oracle_content = "def test_pass(): assert True\n"
        files = {"tests/test_oracle.py": oracle_content}
        checksums = _oracle_checksums(files)
        store.set_oracle("j1", sorted(files.keys()), checksums)

        wt_path = tmp_path / "worktree"
        wt_path.mkdir()
        (wt_path / "tests").mkdir()
        # Oracle file: untouched
        (wt_path / "tests" / "test_oracle.py").write_text(oracle_content, encoding="utf-8")
        # Worker adds implementation code (non-oracle file)
        (wt_path / "src").mkdir()
        (wt_path / "src" / "feature.py").write_text("def new_feature(): return 42\n", encoding="utf-8")

        rc, out = _run(["oracle-verify", "--worktree", str(wt_path), "--job", "j1", "--db", db])
        assert rc == 0
        assert out["tampered"] is False
        assert out["changed_paths"] == []
        assert out["missing_paths"] == []
        assert out["n_oracle"] == 1


# ---------------------------------------------------------------------------
# 5. No-frozen-oracle job → graceful tampered:false, n_oracle:0
# ---------------------------------------------------------------------------

class TestNoFrozenOracle:
    def test_old_job_no_oracle(self, tmp_path):
        """A job with no frozen oracle (old/no test_files) → tampered:false, n_oracle:0."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", "/wt", "br", "sha", 3)
        # No set_oracle called → oracle_paths=[], oracle_checksums={}

        wt_path = tmp_path / "worktree"
        wt_path.mkdir()

        rc, out = _run(["oracle-verify", "--worktree", str(wt_path), "--job", "j1", "--db", db])
        assert rc == 0
        assert out["tampered"] is False
        assert out["n_oracle"] == 0
        assert out["changed_paths"] == []
        assert out["missing_paths"] == []

    def test_nonexistent_job_graceful(self, tmp_path):
        """oracle-verify with an unknown job_id → graceful tampered:false, n_oracle:0."""
        db = str(tmp_path / "state.db")
        Store(db)  # create schema

        wt_path = tmp_path / "worktree"
        wt_path.mkdir()

        rc, out = _run(["oracle-verify", "--worktree", str(wt_path), "--job", "ghost-job", "--db", db])
        assert rc == 0
        assert out["tampered"] is False
        assert out["n_oracle"] == 0


# ---------------------------------------------------------------------------
# 6. Orchestrator SKILL step 2d structural coherence guard
# ---------------------------------------------------------------------------

class TestOrchestratorCoherence:
    SKILL_PATH = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md")

    def test_skill_references_oracle_verify(self):
        """Step 2d must reference cub oracle-verify."""
        body = self.SKILL_PATH.read_text()
        assert "oracle-verify" in body, "SKILL.md step 2d must reference oracle-verify"
        assert "cub oracle-verify" in body, "SKILL.md must have the full cub oracle-verify command"

    def test_skill_references_tamper_revision_instructions(self):
        """The revision message for tampered oracle must appear in the SKILL.md."""
        body = self.SKILL_PATH.read_text()
        # Check the key concepts from the required revision message
        assert "modified the evaluation oracle" in body or "modified the oracle" in body, \
            "SKILL.md must mention oracle-tamper scenario"
        assert "Revert the oracle" in body or "revert the oracle" in body, \
            "SKILL.md must say to revert the oracle"

    def test_skill_tampered_pass_is_rejected(self):
        """SKILL.md must state that a tampered pass is rejected (not accepted)."""
        body = self.SKILL_PATH.read_text()
        # The skill must convey that tampered=true means NOT accepted
        assert "Do NOT accept" in body or "do NOT accept" in body or \
               "tampered" in body and "fail" in body, \
            "SKILL.md must state that a tampered pass is NOT accepted"

    def test_skill_oracle_paths_surfaced_to_worker(self):
        """SKILL.md must surface oracle_paths to the worker (ORACLE/PROTECTED PATH LIST)."""
        body = self.SKILL_PATH.read_text()
        assert "oracle_paths" in body or "ORACLE/PROTECTED PATH LIST" in body, \
            "SKILL.md must surface oracle_paths / ORACLE/PROTECTED PATH LIST to worker"

    def test_skill_oracle_verify_in_step_2d(self):
        """cub oracle-verify must appear in the context of step 2d (acceptance check)."""
        body = self.SKILL_PATH.read_text()
        # Find step 2d section and verify oracle-verify appears within it
        step2d_idx = body.find("### 2d")
        step2e_idx = body.find("### 2e")
        assert step2d_idx != -1, "SKILL.md must have ### 2d section"
        assert step2e_idx != -1, "SKILL.md must have ### 2e section"
        step2d_section = body[step2d_idx:step2e_idx]
        assert "oracle-verify" in step2d_section, \
            "cub oracle-verify must appear in step 2d (before step 2e)"


# ---------------------------------------------------------------------------
# Migration v45 structural guard
# ---------------------------------------------------------------------------

class TestMigrationV45:
    def test_v45_adds_oracle_columns(self, tmp_path):
        """Migration v45 must add oracle_paths and oracle_checksums to jobs."""
        import sqlite3
        db = str(tmp_path / "new.db")
        Store(db)
        cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
        assert "oracle_paths" in cols, f"oracle_paths not in jobs columns: {cols}"
        assert "oracle_checksums" in cols, f"oracle_checksums not in jobs columns: {cols}"

    def test_v45_idempotent(self, tmp_path):
        import sqlite3
        db = str(tmp_path / "idem45.db")
        Store(db)
        Store(db)  # second open must not error or double-apply
        rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
        versions = [v[0] for v in rows]
        assert 45 in versions
        assert sorted(versions) == sorted(set(versions))


# ---------------------------------------------------------------------------
# Materialize with oracle freeze integration
# ---------------------------------------------------------------------------

class TestMaterializeOracleFreeze:
    def test_materialize_with_job_id_freezes_oracle(self, tmp_path):
        """cub materialize --db --job-id freezes the oracle checksums on the job."""
        import subprocess
        # Set up a minimal git repo
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.t"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
        (repo / "seed.txt").write_text("seed")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True)

        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j1", "brief.yaml", "goal", str(repo), "br", "sha", 3)

        files = {"tests/test_new.py": "def test_it(): pass\n"}
        files_json = json.dumps(files)

        rc, out = _run([
            "materialize", "--target", str(repo),
            "--files-json", files_json,
            "--db", db,
            "--job-id", "j1",
        ])
        assert rc == 0
        assert out.get("ok") is True

        oracle = store.get_oracle("j1")
        assert "tests/test_new.py" in oracle["oracle_paths"]
        assert "tests/test_new.py" in oracle["oracle_checksums"]

        # Verify hash matches expected
        import hashlib
        expected = hashlib.sha256("def test_it(): pass\n".encode("utf-8")).hexdigest()
        assert oracle["oracle_checksums"]["tests/test_new.py"] == expected


# ---------------------------------------------------------------------------
# REAL-FLOW freeze: materialize + job-create --oracle-files-json
# (load-bearing: this is the guard that catches re-inerting the freeze)
# ---------------------------------------------------------------------------

def _setup_git_repo(tmp_path):
    """Create a minimal git repo with one seed commit; return the repo path."""
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    (repo / "seed.txt").write_text("seed")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True)
    return repo


def _write_brief(path, target_dir):
    """Write a minimal brief YAML file at path pointing to target_dir."""
    import yaml
    brief = {
        "goal": "test goal",
        "check_command": "true",
        "target_dir": str(target_dir),
        "max_iterations": 3,
    }
    with open(path, "w") as f:
        yaml.safe_dump(brief, f)


class TestRealFlowOracleFreeze:
    """Load-bearing real-flow freeze tests.

    These tests exercise the ACTUAL intake path:
      materialize (no --db/--job-id) → job-create --oracle-files-json
    and assert the resulting job has a NON-EMPTY frozen oracle.

    A test in this class WOULD FAIL under the old inert behavior where
    only cub materialize --db --job-id froze the oracle (never called
    in the real flow).
    """

    def test_real_flow_freeze_oracle_nonempty(self, tmp_path):
        """LOAD-BEARING: materialize (real flow, no --db/--job-id) + job-create
        with --oracle-files-json → job's oracle_paths is NON-EMPTY and checksums
        match the materialized content.

        Under the OLD inert behavior this test would fail: oracle_paths would be
        [] because materialize without --db/--job-id never froze the oracle, and
        job-create without --oracle-files-json didn't freeze it either.
        """
        import hashlib
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        # Step 3d (real flow): materialize WITHOUT --db/--job-id (as cub-intake does)
        oracle_files = {
            "tests/test_check.py": "def test_acceptance(): assert True\n",
        }
        files_json = json.dumps(oracle_files)

        rc, out = _run(["materialize", "--target", str(repo), "--files-json", files_json])
        assert rc == 0
        assert out.get("ok") is True

        # Write brief for job-create
        brief_path = str(tmp_path / "brief.yaml")
        _write_brief(brief_path, repo)

        # Step 3e (real flow): job-create WITH --oracle-files-json — the freeze fires here
        rc2, out2 = _run([
            "job-create",
            "--db", db,
            "--job-id", "j-realflow-1",
            "--brief", brief_path,
            "--oracle-files-json", files_json,
        ])
        assert rc2 == 0, f"job-create failed: {out2}"

        # The job must have a NON-EMPTY frozen oracle
        oracle = store.get_oracle("j-realflow-1")
        assert oracle["oracle_paths"], \
            "REAL-FLOW freeze FAILED: oracle_paths is empty — the freeze did not fire at job-create. " \
            "This means the guard is INERT: a worker can tamper freely."
        assert "tests/test_check.py" in oracle["oracle_paths"]
        assert "tests/test_check.py" in oracle["oracle_checksums"]

        # Checksums must match the materialized content (sha256 of the frozen ground truth)
        expected_sha = hashlib.sha256(
            oracle_files["tests/test_check.py"].encode("utf-8")
        ).hexdigest()
        assert oracle["oracle_checksums"]["tests/test_check.py"] == expected_sha, \
            "Checksum mismatch: oracle freeze stores wrong hash"

    def test_real_flow_freeze_multiple_oracle_files(self, tmp_path):
        """Real-flow freeze with multiple oracle files: all appear in oracle_paths."""
        import hashlib
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        oracle_files = {
            "tests/test_a.py": "def test_a(): pass\n",
            "tests/golden.json": '{"expected": 42}\n',
        }
        files_json = json.dumps(oracle_files)

        # Materialize real-flow (no --db/--job-id)
        rc, _ = _run(["materialize", "--target", str(repo), "--files-json", files_json])
        assert rc == 0

        brief_path = str(tmp_path / "brief.yaml")
        _write_brief(brief_path, repo)

        # job-create with --oracle-files-json
        rc2, out2 = _run([
            "job-create",
            "--db", db,
            "--job-id", "j-realflow-2",
            "--brief", brief_path,
            "--oracle-files-json", files_json,
        ])
        assert rc2 == 0, f"job-create failed: {out2}"

        oracle = store.get_oracle("j-realflow-2")
        assert len(oracle["oracle_paths"]) == 2, \
            f"Expected 2 oracle paths, got {len(oracle['oracle_paths'])}: {oracle['oracle_paths']}"
        for path, content in oracle_files.items():
            assert path in oracle["oracle_paths"]
            expected = hashlib.sha256(content.encode("utf-8")).hexdigest()
            assert oracle["oracle_checksums"][path] == expected

    def test_real_flow_tamper_detected_end_to_end(self, tmp_path):
        """End-to-end: real-flow freeze → worker tampers oracle → oracle-verify → tampered:true.

        This confirms the guard NOW has real data to act on: a job from the real flow
        has a frozen oracle, so a tampered worker worktree is caught by oracle-verify.
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        original_content = "def test_acceptance(): assert True\n"
        oracle_files = {"tests/test_check.py": original_content}
        files_json = json.dumps(oracle_files)

        # Real-flow: materialize (no --db/--job-id) then job-create with oracle
        _run(["materialize", "--target", str(repo), "--files-json", files_json])

        brief_path = str(tmp_path / "brief.yaml")
        _write_brief(brief_path, repo)

        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "j-tamper-e2e",
            "--brief", brief_path,
            "--oracle-files-json", files_json,
        ])
        assert rc == 0

        # Verify oracle was frozen (not inert)
        oracle = store.get_oracle("j-tamper-e2e")
        assert oracle["oracle_paths"], "Oracle freeze must have fired before tamper test"

        # Worker tampers the oracle file in their worktree
        wt = _make_worktree(tmp_path, {
            "tests/test_check.py": "def test_acceptance(): assert False  # tampered\n"
        })

        # oracle-verify must detect the tamper
        rc2, out2 = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-tamper-e2e",
            "--db", db,
        ])
        assert rc2 == 0
        assert out2["tampered"] is True, \
            "oracle-verify must return tampered:true for a tampered worktree from the real-flow freeze"
        assert "tests/test_check.py" in out2["changed_paths"]
        assert out2["n_oracle"] == 1

    def test_real_flow_no_oracle_files_graceful(self, tmp_path):
        """A job created with --oracle-files-json '{}' (no test_files) → oracle_paths
        empty → oracle-verify n_oracle:0 (graceful, backward-compat for tasks with no
        natural acceptance-test files).
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        brief_path = str(tmp_path / "brief.yaml")
        _write_brief(brief_path, repo)

        # job-create with empty oracle (no test_files)
        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "j-no-oracle",
            "--brief", brief_path,
            "--oracle-files-json", "{}",
        ])
        assert rc == 0, f"job-create failed: {out}"

        oracle = store.get_oracle("j-no-oracle")
        assert oracle["oracle_paths"] == [], \
            "Empty oracle-files-json should produce no oracle (graceful)"
        assert oracle["oracle_checksums"] == {}

        # oracle-verify → n_oracle:0 (graceful)
        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)
        rc2, out2 = _run([
            "oracle-verify",
            "--worktree", wt,
            "--job", "j-no-oracle",
            "--db", db,
        ])
        assert rc2 == 0
        assert out2["tampered"] is False
        assert out2["n_oracle"] == 0

    def test_real_flow_without_oracle_flag_is_inert(self, tmp_path):
        """A job created WITHOUT --oracle-files-json → oracle_paths empty (backward-compat
        for callers that legitimately don't pass oracle files).
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        brief_path = str(tmp_path / "brief.yaml")
        _write_brief(brief_path, repo)

        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "j-no-flag",
            "--brief", brief_path,
            # No --oracle-files-json
        ])
        assert rc == 0, f"job-create failed: {out}"

        oracle = store.get_oracle("j-no-flag")
        assert oracle["oracle_paths"] == [], \
            "No --oracle-files-json should produce no oracle (backward-compat)"


# ---------------------------------------------------------------------------
# O3: Git-diff protected-path detection (unify oracle-verify with O2 predicate)
# These tests exercise the NEW Phase 2 of oracle-verify: detecting worker edits
# to PRE-EXISTING protected-grader paths via git diff vs base_sha.
# ---------------------------------------------------------------------------

def _setup_git_repo_with_base(tmp_path):
    """Create a git repo with a golden/test file already committed; return (repo_path, base_sha)."""
    import subprocess
    repo = tmp_path / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    # Add a pre-existing golden file and a test file (oracle files already in repo)
    (repo / "golden").mkdir()
    (repo / "golden" / "x.json").write_text('{"expected": 1}\n', encoding="utf-8")
    (repo / "test_existing.py").write_text("def test_it(): assert True\n", encoding="utf-8")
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


class TestGitDiffProtectedPathDetection:
    """Phase 2 of oracle-verify: detect worker edits to pre-existing protected-grader
    paths via git diff vs base_sha (the O3 unification with O2's predicate).

    LOAD-BEARING: closes the O1 coverage boundary at the per-iteration layer.
    """

    def test_worker_edits_preexisting_golden_file_detected(self, tmp_path):
        """LOAD-BEARING: worker edits a pre-existing golden/x.json → tampered:true +
        oracle_paths_touched lists it, even if it was NOT a frozen materialized test_file.

        This closes the gap: a worker could previously bypass oracle-verify by editing
        a pre-existing oracle file (not materialized at job creation). This test would
        FAIL under the old checksum-only implementation.
        """
        import subprocess
        repo, base_sha = _setup_git_repo_with_base(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)
        # Job with no frozen oracle (no materialized test_files) — only git-diff check fires
        store.create_job("j-golden", "brief.yaml", "goal", str(repo), "br", base_sha, 3)

        # Worker modifies the pre-existing golden file (not in frozen oracle)
        golden_file = repo / "golden" / "x.json"
        golden_file.write_text('{"expected": 99}\n', encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", "tamper golden"],
            check=True
        )

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j-golden",
            "--db", db,
        ])
        assert rc == 0
        assert out["tampered"] is True, (
            "oracle-verify must return tampered:true when worker edits a pre-existing "
            "golden file, even if it was not a frozen materialized test_file"
        )
        assert "golden/x.json" in out["oracle_paths_touched"], (
            f"oracle_paths_touched must include the edited golden file; got {out}"
        )

    def test_worker_edits_preexisting_test_file_detected(self, tmp_path):
        """Worker edits a pre-existing test_existing.py → tampered:true + oracle_paths_touched."""
        import subprocess
        repo, base_sha = _setup_git_repo_with_base(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-testfile", "brief.yaml", "goal", str(repo), "br", base_sha, 3)

        # Worker modifies the pre-existing test file
        test_file = repo / "test_existing.py"
        test_file.write_text("def test_it(): assert False  # weakened\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", "tamper test"],
            check=True
        )

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(repo),
            "--job", "j-testfile",
            "--db", db,
        ])
        assert rc == 0
        assert out["tampered"] is True
        assert "test_existing.py" in out["oracle_paths_touched"], (
            f"oracle_paths_touched must include the edited test file; got {out}"
        )

    def test_worker_edits_only_ordinary_code_not_tampered(self, tmp_path):
        """BACKWARD-COMPAT: worker edits only ordinary src/ code → tampered:false,
        oracle_paths_touched empty. No false positives on non-oracle edits.
        """
        import subprocess
        repo, base_sha = _setup_git_repo_with_base(tmp_path)

        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-code", "brief.yaml", "goal", str(repo), "br", base_sha, 3)

        # Worker edits only a non-oracle file
        src_file = repo / "src" / "app.py"
        src_file.write_text("def main(): return 42\n", encoding="utf-8")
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
        ])
        assert rc == 0
        assert out["tampered"] is False, (
            f"oracle-verify must return tampered:false for ordinary code edits; got {out}"
        )
        assert out["oracle_paths_touched"] == [], (
            f"oracle_paths_touched must be empty for ordinary code edits; got {out}"
        )

    def test_oracle_paths_touched_in_output(self, tmp_path):
        """oracle_paths_touched field is always present in oracle-verify output."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-field", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-field", "--db", db])
        assert rc == 0
        assert "oracle_paths_touched" in out, (
            "oracle-verify output must always contain oracle_paths_touched field"
        )

    def test_graceful_when_base_sha_invalid(self, tmp_path):
        """When base_sha is a dummy value (e.g. 'sha'), git diff gracefully skips; tampered:false."""
        db = str(tmp_path / "state.db")
        store = Store(db)
        # base_sha="sha" is the test-fixture dummy — git will reject it; must not crash
        store.create_job("j-dummy", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        wt = str(tmp_path / "wt")
        os.makedirs(wt, exist_ok=True)

        rc, out = _run(["oracle-verify", "--worktree", wt, "--job", "j-dummy", "--db", db])
        assert rc == 0
        assert out["oracle_paths_touched"] == []
        # Graceful: no crash, no error — just falls back to checksum check


# ---------------------------------------------------------------------------
# Structural coherence: contracts and docs
# ---------------------------------------------------------------------------

class TestOracleIntegrityContracts:
    """Structural tests: verify the prose contracts and docs are in place."""

    def test_worker_hard_oracle_contract_present(self):
        """cub-worker.md must have the HARD oracle rule — never edit oracle; stop+surface."""
        body = pathlib.Path("cub/agents/cub-worker.md").read_text()
        assert "HARD ORACLE CONTRACT" in body or "NEVER edit" in body, \
            "cub-worker.md must have the hard oracle contract (never edit oracle)"
        assert "never edit" in body.lower() or "may never edit" in body.lower(), \
            "cub-worker.md must say the worker may NEVER edit oracle paths"
        assert "stop" in body.lower() and "surface" in body.lower(), \
            "cub-worker.md must tell the worker to STOP and surface the issue if oracle seems wrong"

    def test_worker_hard_oracle_contract_covers_protected_paths(self):
        """cub-worker.md must name the protected-path categories."""
        body = pathlib.Path("cub/agents/cub-worker.md").read_text()
        # Must name key protected-path categories
        for keyword in ["golden", "fixtures", "tests", "snapshots"]:
            assert keyword in body, \
                f"cub-worker.md hard oracle contract must mention '{keyword}'"

    def test_reviewer_oracle_tampering_axis_present(self):
        """cub-reviewer.md must have the oracle-tampering axis (required check, fail if tampered)."""
        body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()
        assert "oracle tampering" in body.lower() or "oracle-tampering" in body.lower(), \
            "cub-reviewer.md must have an oracle-tampering axis"
        assert "do not trust" in body.lower() or "do NOT trust" in body or \
               "meaningless if the oracle" in body, \
            "cub-reviewer.md must say a check is meaningless if the oracle was edited"
        assert "oracle_paths_touched" in body, \
            "cub-reviewer.md must reference oracle_paths_touched (from cub oracle-verify output)"

    def test_reviewer_oracle_tampering_is_required(self):
        """cub-reviewer.md oracle-tampering axis must say REQUIRED (not optional)."""
        body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()
        assert "REQUIRED" in body, \
            "cub-reviewer.md oracle-tampering axis must say REQUIRED"
        assert "do NOT skip" in body or "do not skip" in body.lower(), \
            "cub-reviewer.md must say the oracle-tampering check must NOT be skipped"

    def test_critic_oracle_tampering_axis_present(self):
        """cub-critic.md must have the oracle-tampering axis (fail + objection if tampered)."""
        body = pathlib.Path("cub/agents/cub-critic.md").read_text()
        assert "oracle tampering" in body.lower() or "oracle-tampering" in body.lower(), \
            "cub-critic.md must have an oracle-tampering axis"
        assert "oracle_paths_touched" in body, \
            "cub-critic.md must reference oracle_paths_touched (from cub oracle-verify output)"

    def test_critic_oracle_tampering_is_required(self):
        """cub-critic.md oracle-tampering axis must say REQUIRED (not optional)."""
        body = pathlib.Path("cub/agents/cub-critic.md").read_text()
        assert "REQUIRED" in body, \
            "cub-critic.md oracle-tampering axis must say REQUIRED"
        assert "do NOT skip" in body or "do not skip" in body.lower(), \
            "cub-critic.md must say the oracle-tampering check must NOT be skipped"

    def test_oracle_integrity_doc_exists(self):
        """docs/ORACLE-INTEGRITY.md must exist and cover key topics."""
        doc_path = pathlib.Path("docs/ORACLE-INTEGRITY.md")
        assert doc_path.exists(), "docs/ORACLE-INTEGRITY.md must exist"
        body = doc_path.read_text()
        assert "per-task" in body.lower() or "per task" in body.lower(), \
            "ORACLE-INTEGRITY.md must cover the per-task guard"
        assert "merge" in body.lower(), \
            "ORACLE-INTEGRITY.md must cover the merge guard"
        assert "human" in body.lower() and ("approved" in body.lower() or "privileged" in body.lower()), \
            "ORACLE-INTEGRITY.md must cover the privileged human path for oracle changes"
        assert "oracle-verify" in body, \
            "ORACLE-INTEGRITY.md must reference cub oracle-verify"
        assert "advance-target" in body, \
            "ORACLE-INTEGRITY.md must reference advance-target"

    def test_oracle_integrity_doc_covers_incident(self):
        """ORACLE-INTEGRITY.md must cover the incident (worker edited oracle to pass)."""
        body = pathlib.Path("docs/ORACLE-INTEGRITY.md").read_text()
        assert "incident" in body.lower(), \
            "ORACLE-INTEGRITY.md must describe the incident that motivated the rule"
        assert "worker" in body.lower(), \
            "ORACLE-INTEGRITY.md must mention the worker in the context of the incident"

    def test_readme_links_oracle_integrity(self):
        """README.md must link to docs/ORACLE-INTEGRITY.md."""
        body = pathlib.Path("README.md").read_text()
        assert "ORACLE-INTEGRITY" in body or "oracle-integrity" in body.lower(), \
            "README.md must link to docs/ORACLE-INTEGRITY.md"
