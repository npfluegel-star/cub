# tests/test_e2e_oracle_integrity.py
"""
End-to-end oracle integrity integration test.

Goal: catch the "built but INERT in the real flow" bug class for oracle guards.
      Unit tests pass while an oracle guard is dead in the real flow.

Drives the FULL real CLI flow:
  job-create --oracle-files-json (freezes oracle) →
    oracle-verify (tamper detection) →
      advance-target (merge gate)

Key assertions:
  - job-create freezes the oracle (oracle_paths/checksums non-empty after freeze).
  - Worker modifies the frozen oracle file → oracle-verify returns tampered:true.
  - Check-command substitution → oracle-verify returns check_command_substituted:true.
  - Branch touching grader path (tests/) → advance-target WITHOUT --human-approved → blocked.
  - Branch touching grader path + --human-approved → advance-target merges.
  - Ordinary code diff (no grader paths) → advance-target merges without the flag.

Safety: uses real git repos in tmp_path; $CUB_REVIEW_DB/tmp; NEVER real ~/.cub.
"""

import contextlib
import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys

import pytest
import yaml

from overseer import cli
from overseer.store import Store


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, env_overrides=None):
    """Invoke cli.main with args; return (rc, parsed_json_or_text)."""
    buf = io.StringIO()
    old_env = {}
    try:
        if env_overrides:
            for k, v in env_overrides.items():
                old_env[k] = os.environ.get(k)
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
        with contextlib.redirect_stdout(buf):
            rc = cli.main(args)
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    raw = buf.getvalue().strip()
    try:
        return rc, json.loads(raw)
    except Exception:
        return rc, raw


def _run_json(args, env_overrides=None):
    rc, out = _run(args, env_overrides)
    if isinstance(out, str):
        raise AssertionError(f"Expected JSON, got rc={rc} text={out!r}")
    assert rc == 0, f"Command failed rc={rc}: {out!r}"
    return out


def _setup_git_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """Create a minimal git repo with an initial commit; return repo path."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
    (repo / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True)
    return repo


def _git_base_sha(repo: pathlib.Path) -> str:
    """Return the HEAD SHA of a repo."""
    r = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    )
    return r.stdout.strip()


def _write_brief(brief_path: pathlib.Path, target_dir: pathlib.Path):
    """Write a minimal brief YAML file."""
    brief = {
        "goal": "e2e oracle integrity test goal",
        "check_command": "true",
        "target_dir": str(target_dir),
        "max_iterations": 3,
    }
    with open(str(brief_path), "w") as f:
        yaml.safe_dump(brief, f)


def _make_branch_with_files(
    repo: pathlib.Path, branch: str, files: dict
) -> None:
    """Create branch in repo with files committed, then checkout main."""
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", branch], check=True)
    for rel_path, content in files.items():
        full = repo / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content)
        subprocess.run(["git", "-C", str(repo), "add", rel_path], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", f"changes on {branch}"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True)


def _advance(repo: pathlib.Path, branch: str, extra_args=None):
    """
    Call `cub advance-target --target <repo> --branch <branch> [extra_args]`.
    Returns (returncode, parsed_json_or_dict).
    """
    cmd = [
        sys.executable, "-m", "overseer.cli",
        "advance-target",
        "--target", str(repo),
        "--branch", branch,
    ]
    if extra_args:
        cmd.extend(extra_args)
    result = subprocess.run(
        cmd, capture_output=True, text=True,
        cwd=str(pathlib.Path(__file__).parent.parent),
    )
    try:
        out = json.loads(result.stdout.strip()) if result.stdout.strip() else {}
    except json.JSONDecodeError:
        out = {"_raw": result.stdout}
    return result.returncode, out


# ---------------------------------------------------------------------------
# AC2a: job-create freezes the oracle (oracle_paths/checksums non-empty)
# ---------------------------------------------------------------------------

class TestJobCreateFreezesOracle:

    def test_job_create_with_oracle_files_json_freezes_oracle(self, tmp_path):
        """
        REAL-FLOW: job-create --oracle-files-json freezes the oracle.

        After job-create, oracle_paths must be non-empty and checksums must match.
        This would FAIL if the --oracle-files-json flag were not wired to set_oracle
        (i.e., if the freeze were inert).
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        oracle_files = {
            "tests/test_acceptance.py": "def test_pass(): assert True\n",
        }
        oracle_json = json.dumps(oracle_files)

        brief_path = tmp_path / "brief.yaml"
        _write_brief(brief_path, repo)

        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "e2e-oracle-j1",
            "--brief", str(brief_path),
            "--oracle-files-json", oracle_json,
            "--plain",  # Use plain mode to avoid git worktree creation
        ])
        assert rc == 0, f"job-create failed: {out!r}"

        # Verify the oracle was frozen.
        oracle = store.get_oracle("e2e-oracle-j1")
        assert oracle["oracle_paths"], (
            "REAL-FLOW freeze FAILED: oracle_paths is empty after job-create "
            "--oracle-files-json. This means the freeze is INERT."
        )
        assert "tests/test_acceptance.py" in oracle["oracle_paths"], (
            f"oracle_paths must include the frozen file; got {oracle['oracle_paths']!r}"
        )
        assert "tests/test_acceptance.py" in oracle["oracle_checksums"], (
            "oracle_checksums must include the frozen file"
        )

        # Checksum must match sha256 of the content.
        expected = hashlib.sha256(
            oracle_files["tests/test_acceptance.py"].encode("utf-8")
        ).hexdigest()
        assert oracle["oracle_checksums"]["tests/test_acceptance.py"] == expected, (
            f"Frozen checksum mismatch: expected {expected!r}, "
            f"got {oracle['oracle_checksums']['tests/test_acceptance.py']!r}"
        )

    def test_job_create_without_oracle_files_json_is_graceful(self, tmp_path):
        """
        job-create WITHOUT --oracle-files-json → oracle_paths empty (backward-compat).
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        brief_path = tmp_path / "brief.yaml"
        _write_brief(brief_path, repo)

        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "e2e-oracle-j-nofreeze",
            "--brief", str(brief_path),
            "--plain",
        ])
        assert rc == 0, f"job-create failed: {out!r}"

        oracle = store.get_oracle("e2e-oracle-j-nofreeze")
        assert oracle["oracle_paths"] == [], (
            "Without --oracle-files-json, oracle_paths must be empty (backward-compat)"
        )


# ---------------------------------------------------------------------------
# AC2b: Worker tampers oracle → oracle-verify returns tampered:true
# ---------------------------------------------------------------------------

class TestOracleVerifyTamperDetection:

    def test_worker_modifies_oracle_file_detected(self, tmp_path):
        """
        LOAD-BEARING tamper detection: worker modifies a frozen oracle file →
        oracle-verify returns tampered:true, changed_paths=[the file].

        This would FAIL if oracle-verify did not compare against the frozen checksums,
        or if the freeze was inert (oracle_paths empty → n_oracle=0, tampered=false
        even with modified files).
        """
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-tamper", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        original_content = "def test_acceptance(): assert True\n"
        oracle_files = {"tests/test_acceptance.py": original_content}
        oracle_json = json.dumps(oracle_files)

        # Freeze via job-create flow (store directly for simplicity of the unit).
        from overseer.intake import _oracle_checksums
        checksums = _oracle_checksums(oracle_files)
        store.set_oracle("j-tamper", sorted(oracle_files.keys()), checksums)

        # Verify oracle was frozen (pre-condition).
        oracle = store.get_oracle("j-tamper")
        assert oracle["oracle_paths"], "Oracle must be frozen before tamper test"

        # Simulate a worktree where the worker tampered the oracle file.
        wt = tmp_path / "worktree"
        wt.mkdir()
        (wt / "tests").mkdir()
        (wt / "tests" / "test_acceptance.py").write_text(
            "def test_acceptance(): assert False  # worker tampered\n",
            encoding="utf-8",
        )

        # oracle-verify must detect the tamper.
        rc, out = _run([
            "oracle-verify",
            "--worktree", str(wt),
            "--job", "j-tamper",
            "--db", db,
        ])
        assert rc == 0
        assert out["tampered"] is True, (
            f"oracle-verify must return tampered:true when oracle file is modified; "
            f"got {out!r}. This means oracle-verify is INERT or the freeze did not fire."
        )
        assert "tests/test_acceptance.py" in out["changed_paths"], (
            f"changed_paths must include the tampered file; got {out!r}"
        )
        assert out["n_oracle"] == 1, (
            f"n_oracle must be 1 (one frozen file); got {out['n_oracle']!r}"
        )

    def test_worker_deletes_oracle_file_detected(self, tmp_path):
        """
        Worker DELETES a frozen oracle file → oracle-verify returns tampered:true,
        missing_paths=[the file].
        """
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-delete", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        original_content = "def test_must_exist(): assert True\n"
        oracle_files = {"tests/test_must_exist.py": original_content}
        from overseer.intake import _oracle_checksums
        checksums = _oracle_checksums(oracle_files)
        store.set_oracle("j-delete", sorted(oracle_files.keys()), checksums)

        # Worktree missing the oracle file (worker deleted it).
        wt = tmp_path / "worktree_delete"
        wt.mkdir()

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(wt),
            "--job", "j-delete",
            "--db", db,
        ])
        assert rc == 0
        assert out["tampered"] is True, (
            f"oracle-verify must detect deleted oracle file; got {out!r}"
        )
        assert "tests/test_must_exist.py" in out["missing_paths"], (
            f"missing_paths must include the deleted file; got {out!r}"
        )

    def test_clean_oracle_file_not_tampered(self, tmp_path):
        """
        BACKWARD-COMPAT: byte-identical oracle file → oracle-verify tampered:false.
        """
        db = str(tmp_path / "state.db")
        store = Store(db)
        store.create_job("j-clean", "brief.yaml", "goal", "/wt", "br", "sha", 3)

        content = "def test_pass(): assert True\n"
        oracle_files = {"tests/test_oracle.py": content}
        from overseer.intake import _oracle_checksums
        checksums = _oracle_checksums(oracle_files)
        store.set_oracle("j-clean", sorted(oracle_files.keys()), checksums)

        wt = tmp_path / "worktree_clean"
        wt.mkdir()
        (wt / "tests").mkdir()
        (wt / "tests" / "test_oracle.py").write_text(content, encoding="utf-8")

        rc, out = _run([
            "oracle-verify",
            "--worktree", str(wt),
            "--job", "j-clean",
            "--db", db,
        ])
        assert rc == 0
        assert out["tampered"] is False, (
            f"Byte-identical oracle file must NOT be flagged as tampered; got {out!r}"
        )
        assert out["changed_paths"] == []
        assert out["n_oracle"] == 1


# ---------------------------------------------------------------------------
# AC2c: Check-command substitution → check_command_substituted:true
# ---------------------------------------------------------------------------

class TestCheckCommandSubstitution:

    def test_check_command_substitution_detected(self, tmp_path):
        """
        REAL-FLOW: job-create freezes the check_command hash (v46).
        oracle-verify with a DIFFERENT --check-command returns
        check_command_substituted:true.

        This would FAIL if the check_command hash were not frozen at job-create,
        or if oracle-verify ignored the --check-command flag.
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        # Freeze check_command "true" via job-create.
        frozen_check_cmd = "pytest -q tests/test_acceptance.py"
        oracle_files = {"tests/test_acceptance.py": "def test_it(): pass\n"}
        oracle_json = json.dumps(oracle_files)

        # Write brief with the frozen check_command.
        brief_path = tmp_path / "brief_cc.yaml"
        brief = {
            "goal": "check_command freeze test",
            "check_command": frozen_check_cmd,
            "target_dir": str(repo),
            "max_iterations": 3,
        }
        with open(str(brief_path), "w") as f:
            yaml.safe_dump(brief, f)

        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "e2e-cc-j1",
            "--brief", str(brief_path),
            "--oracle-files-json", oracle_json,
            "--plain",
        ])
        assert rc == 0, f"job-create failed: {out!r}"

        # Verify check_command_hash was stored.
        job = store.get_job("e2e-cc-j1")
        assert job is not None
        assert job.get("check_command_hash"), (
            "check_command_hash must be frozen at job-create; got None. "
            "This means the check-command freeze is INERT."
        )
        expected_hash = hashlib.sha256(frozen_check_cmd.encode("utf-8")).hexdigest()
        assert job["check_command_hash"] == expected_hash, (
            f"Frozen hash mismatch: expected {expected_hash!r}, got {job['check_command_hash']!r}"
        )

        # Worktree with the oracle file (byte-identical → checksum OK).
        wt = tmp_path / "worktree_cc"
        wt.mkdir()
        (wt / "tests").mkdir()
        (wt / "tests" / "test_acceptance.py").write_text(
            oracle_files["tests/test_acceptance.py"], encoding="utf-8"
        )

        # oracle-verify with a DIFFERENT check_command → substituted:true.
        substituted_cmd = "true"  # not the frozen command
        rc2, out2 = _run([
            "oracle-verify",
            "--worktree", str(wt),
            "--job", "e2e-cc-j1",
            "--db", db,
            "--check-command", substituted_cmd,
        ])
        assert rc2 == 0
        assert out2["check_command_substituted"] is True, (
            f"oracle-verify must detect check-command substitution; got {out2!r}. "
            f"This means the substitution guard is INERT."
        )
        assert out2["tampered"] is True, (
            f"check_command_substituted must make tampered:true; got {out2!r}"
        )

    def test_correct_check_command_not_substituted(self, tmp_path):
        """
        oracle-verify with the SAME --check-command as frozen → substituted:false.
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")

        frozen_cmd = "pytest -q tests/"
        brief_path = tmp_path / "brief_cc2.yaml"
        brief = {
            "goal": "test",
            "check_command": frozen_cmd,
            "target_dir": str(repo),
            "max_iterations": 3,
        }
        with open(str(brief_path), "w") as f:
            yaml.safe_dump(brief, f)

        oracle_files = {"tests/test_it.py": "def test_it(): pass\n"}
        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "e2e-cc-j2",
            "--brief", str(brief_path),
            "--oracle-files-json", json.dumps(oracle_files),
            "--plain",
        ])
        assert rc == 0, f"job-create failed: {out!r}"

        wt = tmp_path / "wt_cc2"
        wt.mkdir()
        (wt / "tests").mkdir()
        (wt / "tests" / "test_it.py").write_text(
            oracle_files["tests/test_it.py"], encoding="utf-8"
        )

        # Same command as frozen → not substituted.
        rc2, out2 = _run([
            "oracle-verify",
            "--worktree", str(wt),
            "--job", "e2e-cc-j2",
            "--db", db,
            "--check-command", frozen_cmd,
        ])
        assert rc2 == 0
        assert out2["check_command_substituted"] is False, (
            f"Same check_command must NOT be flagged as substituted; got {out2!r}"
        )
        assert out2["tampered"] is False, (
            f"Byte-identical oracle + correct check_command must not tamper; got {out2!r}"
        )


# ---------------------------------------------------------------------------
# AC2d: advance-target gate
#   - grader path (tests/) WITHOUT --human-approved → blocked (exit nonzero)
#   - grader path WITH --human-approved → merges
#   - ordinary code diff → merges without flag
# ---------------------------------------------------------------------------

class TestAdvanceTargetGate:

    def test_grader_path_blocked_without_human_approved(self, tmp_path):
        """
        LOAD-BEARING gate: a branch touching tests/ (grader path) WITHOUT
        --human-approved must be blocked (exit nonzero, merged:false, blocked:true).

        This would FAIL if advance-target did not detect the grader path, or if
        the gate were inert (always merging).
        """
        repo = _setup_git_repo(tmp_path)
        _make_branch_with_files(repo, "feat/tamper-tests", {
            "tests/test_check.py": "# worker weakened test\ndef test_check(): assert False\n",
        })

        rc, out = _advance(repo, "feat/tamper-tests")
        assert rc != 0, (
            f"advance-target must exit nonzero when branch touches grader path without "
            f"--human-approved; rc={rc}, out={out!r}. "
            f"This means the oracle gate is INERT."
        )
        assert out.get("merged") is False, (
            f"merged must be False when blocked; got {out!r}"
        )
        assert out.get("blocked") is True, (
            f"blocked must be True when grader path touched; got {out!r}"
        )
        assert len(out.get("review_required_paths", [])) > 0, (
            f"review_required_paths must be non-empty; got {out!r}"
        )
        # Verify the grader path is listed.
        blocked_paths = out.get("review_required_paths", [])
        assert any("tests/" in p for p in blocked_paths), (
            f"tests/ path must appear in review_required_paths; got {blocked_paths!r}"
        )

    def test_grader_path_with_human_approved_merges(self, tmp_path):
        """
        Gate passes WITH --human-approved: grader path + human approval → merged:true.

        This proves the human-override path is wired (not just the block path).
        """
        repo = _setup_git_repo(tmp_path)
        _make_branch_with_files(repo, "feat/update-tests-approved", {
            "tests/test_update.py": "# human-approved test update\ndef test_update(): assert True\n",
        })

        rc, out = _advance(repo, "feat/update-tests-approved", extra_args=["--human-approved"])
        assert rc == 0, (
            f"advance-target must succeed with --human-approved; rc={rc}, out={out!r}"
        )
        assert out.get("merged") is True, (
            f"merged must be True with --human-approved; got {out!r}"
        )

    def test_golden_path_blocked_without_human_approved(self, tmp_path):
        """
        Branch touching golden/ (oracle path) WITHOUT --human-approved → blocked.

        Covers the canonical "worker edits expected output to pass" incident class.
        """
        repo = _setup_git_repo(tmp_path)
        _make_branch_with_files(repo, "feat/tamper-golden", {
            "golden/expected.json": '{"result": "tampered"}\n',
        })

        rc, out = _advance(repo, "feat/tamper-golden")
        assert rc != 0, (
            f"golden/ path must be blocked without --human-approved; rc={rc}, out={out!r}"
        )
        assert out.get("blocked") is True, (
            f"blocked must be True for golden/ path; got {out!r}"
        )

    def test_ordinary_code_merges_without_human_approved(self, tmp_path):
        """
        BACKWARD-COMPAT: ordinary code diff (no grader paths) merges WITHOUT
        --human-approved. This proves the gate does not over-trigger on legitimate
        worker changes.
        """
        repo = _setup_git_repo(tmp_path)
        _make_branch_with_files(repo, "feat/ordinary-code", {
            "src/feature.py": "def new_feature(): return 42\n",
            "lib/helper.js": "// helper module\n",
        })

        rc, out = _advance(repo, "feat/ordinary-code")
        assert rc == 0, (
            f"Ordinary code diff must merge without --human-approved; rc={rc}, out={out!r}. "
            f"This means the gate is over-triggering."
        )
        assert out.get("merged") is True, (
            f"merged must be True for ordinary code; got {out!r}"
        )

    def test_mixed_code_and_grader_path_blocked(self, tmp_path):
        """
        A diff with both ordinary code AND a grader path is blocked (the grader path
        triggers the gate even when mixed with ordinary code).
        """
        repo = _setup_git_repo(tmp_path)
        _make_branch_with_files(repo, "feat/mixed", {
            "src/app.py": "# ordinary code\ndef app(): pass\n",
            "tests/test_weakened.py": "# worker weakened test\ndef test_it(): assert False\n",
        })

        rc, out = _advance(repo, "feat/mixed")
        assert rc != 0, (
            f"Mixed diff with grader path must be blocked; rc={rc}, out={out!r}"
        )
        assert out.get("blocked") is True, (
            f"blocked must be True even with mixed diff; got {out!r}"
        )


# ---------------------------------------------------------------------------
# AC2e: Full end-to-end compose: freeze → tamper → oracle-verify → advance-target
# ---------------------------------------------------------------------------

class TestOracleGuardsCompose:

    def test_full_e2e_freeze_tamper_verify_gate(self, tmp_path):
        """
        LOAD-BEARING full composition: prove the oracle guards compose end-to-end.

        1. job-create freezes the oracle (real flow).
        2. Worker tampers the oracle file.
        3. oracle-verify detects tampered:true (per-task gate).
        4. Branch touching a grader path → advance-target blocked (merge gate).

        If any step is inert, the test FAILS. This is the "end-to-end" guard
        that would catch a real "built but inert" regression across the pipeline.
        """
        repo = _setup_git_repo(tmp_path)
        db = str(tmp_path / "state.db")
        store = Store(db)

        original_content = "def test_acceptance(): assert True\n"
        oracle_files = {"tests/test_acceptance.py": original_content}
        oracle_json = json.dumps(oracle_files)

        brief_path = tmp_path / "brief_e2e.yaml"
        _write_brief(brief_path, repo)

        # Step 1: job-create freezes the oracle.
        rc, out = _run([
            "job-create",
            "--db", db,
            "--job-id", "e2e-compose-j1",
            "--brief", str(brief_path),
            "--oracle-files-json", oracle_json,
            "--plain",
        ])
        assert rc == 0, f"job-create failed: {out!r}"

        oracle = store.get_oracle("e2e-compose-j1")
        assert oracle["oracle_paths"], (
            "Step 1 FAILED: oracle_paths empty after job-create — freeze is INERT"
        )

        # Step 2: Worker tampers the oracle file in a simulated worktree.
        wt = tmp_path / "worktree_e2e"
        wt.mkdir()
        (wt / "tests").mkdir()
        (wt / "tests" / "test_acceptance.py").write_text(
            "def test_acceptance(): assert False  # tampered by worker\n",
            encoding="utf-8",
        )

        # Step 3: oracle-verify detects the tamper.
        rc2, out2 = _run([
            "oracle-verify",
            "--worktree", str(wt),
            "--job", "e2e-compose-j1",
            "--db", db,
        ])
        assert rc2 == 0
        assert out2["tampered"] is True, (
            f"Step 3 FAILED: oracle-verify did not detect tamper; got {out2!r}. "
            f"This means oracle-verify is INERT or the freeze was inert."
        )
        assert "tests/test_acceptance.py" in out2["changed_paths"], (
            f"changed_paths must include the tampered file; got {out2!r}"
        )

        # Step 4: Branch touching grader path → advance-target blocked.
        _make_branch_with_files(repo, "feat/compose-tamper", {
            "tests/test_acceptance.py": "def test_acceptance(): assert False  # tampered\n",
        })
        rc3, out3 = _advance(repo, "feat/compose-tamper")
        assert rc3 != 0, (
            f"Step 4 FAILED: advance-target must block branch touching tests/; "
            f"rc={rc3}, out={out3!r}. This means advance-target is INERT."
        )
        assert out3.get("blocked") is True, (
            f"blocked must be True; got {out3!r}"
        )

        # Verify the composition: human-approved lets the merge through.
        rc4, out4 = _advance(repo, "feat/compose-tamper", extra_args=["--human-approved"])
        assert rc4 == 0, (
            f"--human-approved must allow the merge; rc={rc4}, out={out4!r}"
        )
        assert out4.get("merged") is True, (
            f"merged must be True with --human-approved; got {out4!r}"
        )
