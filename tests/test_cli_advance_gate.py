# tests/test_cli_advance_gate.py
"""
Tests for the advance-target hard integrity gate (O2).

advance-target blocks merges when review_required is true (infra/integrity
paths touched) unless --human-approved is passed. Pure-feature diffs merge
without --human-approved (backward-compat). The autonomous loop MUST NEVER
pass --human-approved itself.
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(cmd, cwd=None):
    """Run a command and return (returncode, stdout, stderr)."""
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def _git(repo: pathlib.Path, *args):
    """Run a git command in *repo* and return CompletedProcess."""
    return subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True, text=True,
    )


def _make_git_repo() -> pathlib.Path:
    """Create a temporary git repo with an initial commit and return its path."""
    tmp = tempfile.mkdtemp()
    repo = pathlib.Path(tmp)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    # Seed with a dummy file so HEAD exists
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


def _make_branch_with_files(repo: pathlib.Path, branch: str, files: dict) -> None:
    """Create *branch* in *repo* with *files* (path → content) committed."""
    _git(repo, "checkout", "-b", branch)
    for rel_path, content in files.items():
        abs_path = repo / rel_path
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_text(content)
        _git(repo, "add", rel_path)
    _git(repo, "commit", "-m", f"changes on {branch}")
    _git(repo, "checkout", "main")


def _advance(repo: pathlib.Path, branch: str, extra_args=None):
    """
    Call `cub advance-target --target <repo> --branch <branch> [extra_args]`
    and return (returncode, parsed_stdout_json).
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


def _classify(files_list):
    """Call `cub classify-changes --files '<json>'` and return parsed JSON."""
    cmd = [
        sys.executable, "-m", "overseer.cli",
        "classify-changes",
        "--files", json.dumps(files_list),
    ]
    result = subprocess.run(
        cmd, capture_output=True, text=True,
        cwd=str(pathlib.Path(__file__).parent.parent),
    )
    assert result.returncode == 0, f"classify-changes failed:\n{result.stderr}"
    return json.loads(result.stdout.strip())


# ---------------------------------------------------------------------------
# Gate tests — infra diff → blocked without --human-approved
# ---------------------------------------------------------------------------

def test_infra_diff_blocked_without_approval():
    """advance-target on an infra-touching branch without --human-approved is blocked."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/infra", {
        "overseer/cli.py": "# modified overseer\n",
    })
    rc, out = _advance(repo, "feat/infra")
    assert rc != 0, "exit code must be nonzero when blocked"
    assert out.get("merged") is False, f"merged must be False; got {out}"
    assert out.get("blocked") is True, f"blocked must be True; got {out}"
    assert "reason" in out, "reason field must be present"
    assert len(out.get("review_required_paths", [])) > 0, \
        "review_required_paths must be non-empty"


def test_tests_diff_blocked_without_approval():
    """advance-target on a branch touching tests/ without --human-approved is blocked."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/tests", {
        "tests/test_something.py": "# a new test\n",
    })
    rc, out = _advance(repo, "feat/tests")
    assert rc != 0
    assert out.get("blocked") is True
    assert any("tests/" in p for p in out.get("review_required_paths", [])), \
        "review_required_paths must contain the tests/ path"


def test_infra_diff_passes_with_human_approved():
    """advance-target on an infra branch WITH --human-approved proceeds (merged=True)."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/infra-approved", {
        "overseer/cli.py": "# human-reviewed change\n",
    })
    rc, out = _advance(repo, "feat/infra-approved", extra_args=["--human-approved"])
    assert rc == 0, f"exit code must be 0 with --human-approved; rc={rc}, out={out}"
    assert out.get("merged") is True, f"merged must be True; got {out}"


# ---------------------------------------------------------------------------
# Gate tests — pure-feature diff → merges without --human-approved
# ---------------------------------------------------------------------------

def test_feature_only_diff_merges_without_approval():
    """advance-target on a pure-feature diff merges without --human-approved (backward-compat)."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/new-command", {
        "cub/commands/cub-new.md": "# new command\n",
    })
    rc, out = _advance(repo, "feat/new-command")
    assert rc == 0, f"pure-feature merge must succeed (exit 0); rc={rc}, out={out}"
    assert out.get("merged") is True, f"merged must be True; got {out}"


def test_skill_diff_merges_without_approval():
    """A cub/skills/ change merges autonomously without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/new-skill", {
        "cub/skills/cub-new-skill/SKILL.md": "# new skill\n",
    })
    rc, out = _advance(repo, "feat/new-skill")
    assert rc == 0
    assert out.get("merged") is True


def test_docs_diff_merges_without_approval():
    """A docs/ change merges autonomously without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/docs", {
        "docs/guide.md": "# guide\n",
    })
    rc, out = _advance(repo, "feat/docs")
    assert rc == 0
    assert out.get("merged") is True


# ---------------------------------------------------------------------------
# Gate tests — integrity-contract files (cub/agents/cub-{reviewer,critic,worker}.md)
# ---------------------------------------------------------------------------

def test_integrity_contract_reviewer_blocked():
    """Editing cub/agents/cub-reviewer.md requires human review → blocked without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/reviewer-edit", {
        "cub/agents/cub-reviewer.md": "# tampered reviewer\n",
    })
    rc, out = _advance(repo, "feat/reviewer-edit")
    assert rc != 0, "must be blocked (exit nonzero)"
    assert out.get("blocked") is True
    paths = out.get("review_required_paths", [])
    assert any("cub-reviewer.md" in p for p in paths), \
        f"cub-reviewer.md must appear in review_required_paths; got {paths}"


def test_integrity_contract_critic_blocked():
    """Editing cub/agents/cub-critic.md requires human review → blocked without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/critic-edit", {
        "cub/agents/cub-critic.md": "# tampered critic\n",
    })
    rc, out = _advance(repo, "feat/critic-edit")
    assert rc != 0
    assert out.get("blocked") is True


def test_integrity_contract_worker_blocked():
    """Editing cub/agents/cub-worker.md requires human review → blocked without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/worker-edit", {
        "cub/agents/cub-worker.md": "# tampered worker\n",
    })
    rc, out = _advance(repo, "feat/worker-edit")
    assert rc != 0
    assert out.get("blocked") is True


def test_integrity_contract_reviewer_approved():
    """cub-reviewer.md edit WITH --human-approved proceeds (human signed off)."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/reviewer-human-ok", {
        "cub/agents/cub-reviewer.md": "# human-reviewed edit\n",
    })
    rc, out = _advance(repo, "feat/reviewer-human-ok", extra_args=["--human-approved"])
    assert rc == 0
    assert out.get("merged") is True


# ---------------------------------------------------------------------------
# Classify-changes extended set
# ---------------------------------------------------------------------------

def test_classify_integrity_contract_reviewer():
    """classify-changes classifies cub/agents/cub-reviewer.md as infra."""
    out = _classify(["cub/agents/cub-reviewer.md"])
    assert "cub/agents/cub-reviewer.md" in out["infra"], \
        f"cub-reviewer.md must be in infra; got {out}"
    assert out["feature"] == []
    assert out["review_required"] is True


def test_classify_integrity_contract_critic():
    """classify-changes classifies cub/agents/cub-critic.md as infra."""
    out = _classify(["cub/agents/cub-critic.md"])
    assert "cub/agents/cub-critic.md" in out["infra"]
    assert out["review_required"] is True


def test_classify_integrity_contract_worker():
    """classify-changes classifies cub/agents/cub-worker.md as infra."""
    out = _classify(["cub/agents/cub-worker.md"])
    assert "cub/agents/cub-worker.md" in out["infra"]
    assert out["review_required"] is True


def test_classify_non_contract_agent_is_feature():
    """Other cub/agents/ files (not integrity-contract) remain feature."""
    out = _classify(["cub/agents/cub-iteration-agent.md"])
    assert "cub/agents/cub-iteration-agent.md" in out["feature"]
    assert out["infra"] == []
    assert out["review_required"] is False


def test_classify_mixed_contract_and_feature():
    """A changeset with an integrity-contract file + feature file → review_required True."""
    paths = ["cub/agents/cub-reviewer.md", "cub/commands/cub-run.md"]
    out = _classify(paths)
    assert "cub/agents/cub-reviewer.md" in out["infra"]
    assert "cub/commands/cub-run.md" in out["feature"]
    assert out["review_required"] is True


# ---------------------------------------------------------------------------
# Orchestrator SKILL.md coherence guards
# ---------------------------------------------------------------------------

def _skill_md() -> str:
    return pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()


def test_skill_hard_gate_referenced():
    """SKILL.md must reference the hard gate or --human-approved flag."""
    body = _skill_md()
    assert re.search(
        r"human.approved|hard.gate|hard gate|HARD.BLOCK|hard block",
        body, re.IGNORECASE,
    ), "SKILL.md must reference the --human-approved hard gate mechanism"


def test_skill_loop_never_self_approves():
    """SKILL.md must state the autonomous loop must NEVER set --human-approved itself."""
    body = _skill_md()
    assert re.search(
        r"NEVER.*human.approved|loop.*never.*human.approved|autonomous.*never.*human.approved"
        r"|must NOT.*human.approved|never.*self.approv",
        body, re.IGNORECASE,
    ), (
        "SKILL.md must state the autonomous loop must NEVER pass --human-approved "
        "itself (it is a human-only action)"
    )


def test_skill_review_required_paths_surface():
    """SKILL.md must say review_required_paths are surfaced to the human."""
    body = _skill_md()
    assert re.search(
        r"review_required_paths|review.required.paths|surface.*review|infra.*surface|"
        r"present.*review|surface.*human.*review",
        body, re.IGNORECASE,
    ), "SKILL.md must say review_required_paths are surfaced to the human touchpoint"


# ---------------------------------------------------------------------------
# Gate tests — FOREIGN-REPO ordinary code merges WITHOUT --human-approved
# (fix for the over-trigger: unknown paths must NOT block)
# ---------------------------------------------------------------------------

def test_foreign_ordinary_code_merges_without_approval():
    """advance-target on a foreign-repo ordinary code diff (src/foo.js) merges without --human-approved.

    This is the load-bearing over-trigger fix: a worker editing non-oracle/non-infra
    code on a non-cub repo must NOT be blocked at every merge.
    """
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/code", {
        "src/foo.js": "// new feature\n",
        "lib/bar.py": "# helper\n",
    })
    rc, out = _advance(repo, "feat/code")
    assert rc == 0, (
        f"ordinary code on a foreign repo must merge without --human-approved; rc={rc}, out={out}"
    )
    assert out.get("merged") is True, f"merged must be True for ordinary code; got {out}"


def test_foreign_oracle_golden_blocked_without_approval():
    """advance-target on a branch touching golden/ (foreign oracle) is blocked without --human-approved.

    This is the load-bearing incident-class fix: a worker must not edit golden/expected
    to make tests pass artificially. The gate must fire on foreign repos too.
    """
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/golden", {
        "golden/expected.json": '{"result": "tampered"}\n',
    })
    rc, out = _advance(repo, "feat/golden")
    assert rc != 0, "golden/ oracle path must be blocked without --human-approved"
    assert out.get("blocked") is True
    assert len(out.get("review_required_paths", [])) > 0, \
        "review_required_paths must be non-empty for golden/ path"


def test_foreign_jest_tests_blocked_without_approval():
    """advance-target on a branch touching src/__tests__/ (foreign test oracle) is blocked.

    Foreign test directories (Jest-style __tests__) are oracle paths — must require
    human approval to prevent a worker from weakening tests to pass.
    """
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/jest-tests", {
        "src/__tests__/foo.test.js": "// weakened test\n",
    })
    rc, out = _advance(repo, "feat/jest-tests")
    assert rc != 0, "src/__tests__/foo.test.js must be blocked without --human-approved"
    assert out.get("blocked") is True


def test_foreign_snapshot_blocked_without_approval():
    """advance-target on a branch touching __snapshots__/*.snap is blocked."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/snap", {
        "src/__snapshots__/App.test.js.snap": "// tampered snapshot\n",
    })
    rc, out = _advance(repo, "feat/snap")
    assert rc != 0, "__snapshots__/*.snap must be blocked without --human-approved"
    assert out.get("blocked") is True


def test_foreign_oracle_approved_merges():
    """A foreign oracle path (golden/) + --human-approved proceeds (human signed off)."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/golden-approved", {
        "golden/expected.json": '{"result": "intentional-update"}\n',
    })
    rc, out = _advance(repo, "feat/golden-approved", extra_args=["--human-approved"])
    assert rc == 0, f"golden/ path with --human-approved must merge; rc={rc}, out={out}"
    assert out.get("merged") is True


def test_foreign_mixed_code_and_oracle_blocked():
    """A diff with both ordinary code AND an oracle path is blocked (oracle path triggers gate)."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/mixed", {
        "src/app.py": "# app code\n",
        "tests/test_app.py": "# weakened test\n",
    })
    rc, out = _advance(repo, "feat/mixed")
    assert rc != 0, "diff with oracle path must be blocked even with ordinary code present"
    assert out.get("blocked") is True
    blocked_paths = out.get("review_required_paths", [])
    assert any("tests/" in p for p in blocked_paths), \
        "tests/ oracle path must appear in review_required_paths"


def test_skill_gate_protects_grader_not_gradee():
    """SKILL.md must state the gate protects the grader/oracle, not all unknown code."""
    body = _skill_md()
    assert re.search(
        r"grader|oracle|GRADER|ORACLE|foreign.*repo.*code.*merge|ordinary.*code.*merge|"
        r"non-cub.*merge.*autonomously|foreign.*code.*autonomously",
        body, re.IGNORECASE,
    ), (
        "SKILL.md must describe the gate as protecting grader/oracle paths, "
        "not blocking all unknown code on foreign repos"
    )


# ---------------------------------------------------------------------------
# Predicate unit-tests — _is_protected_oracle_path (direct import)
# These cover the CRITIC-0.97 gap: pytest-prefix test_*.py + conftest.py
# were not matched. Now they must be, at any depth, without false-positives.
# ---------------------------------------------------------------------------

def _pred(path: str) -> bool:
    """Thin shim: import the predicate and call it."""
    import importlib
    mod = importlib.import_module("overseer.cli")
    return mod._is_protected_oracle_path(path)


# ── BLOCK cases (must return True) ──────────────────────────────────────────

def test_predicate_blocks_test_prefix_py():
    """test_foo.py (pytest prefix, top-level) must be protected."""
    assert _pred("test_foo.py"), "test_foo.py must be blocked (pytest prefix convention)"


def test_predicate_blocks_test_auth_py():
    """test_auth.py (load-bearing prefix case from the bug report) must be protected."""
    assert _pred("test_auth.py"), "test_auth.py must be blocked"


def test_predicate_blocks_test_models_nested():
    """src/test_models.py (pytest prefix, nested) must be protected at any depth."""
    assert _pred("src/test_models.py"), "src/test_models.py must be blocked (nested prefix)"


def test_predicate_blocks_conftest_toplevel():
    """conftest.py (pytest conftest, top-level) must be protected."""
    assert _pred("conftest.py"), "conftest.py must be blocked"


def test_predicate_blocks_conftest_nested():
    """pkg/conftest.py (conftest nested) must be protected at any depth."""
    assert _pred("pkg/conftest.py"), "pkg/conftest.py must be blocked (nested conftest)"


def test_predicate_blocks_go_suffix():
    """foo_test.go (Go suffix convention) must be protected."""
    assert _pred("foo_test.go"), "foo_test.go must be blocked (Go suffix)"


def test_predicate_blocks_js_dot_test():
    """foo.test.js (JS .test. convention) must be protected."""
    assert _pred("foo.test.js"), "foo.test.js must be blocked (JS dot-test)"


def test_predicate_blocks_ts_spec():
    """foo.spec.ts (TypeScript .spec. convention) must be protected."""
    assert _pred("foo.spec.ts"), "foo.spec.ts must be blocked (TS spec)"


def test_predicate_blocks_golden_nested():
    """golden/x.json (golden oracle, top-level dir) must be protected."""
    assert _pred("golden/x.json"), "golden/x.json must be blocked"


def test_predicate_blocks_snapshots_deep():
    """a/b/__snapshots__/x.snap (deeply nested snapshot) must be protected."""
    assert _pred("a/b/__snapshots__/x.snap"), "a/b/__snapshots__/x.snap must be blocked"


def test_predicate_blocks_overseer():
    """overseer/cli.py (CUB infra) must be protected."""
    assert _pred("overseer/cli.py"), "overseer/cli.py must be blocked"


def test_predicate_blocks_cub_reviewer():
    """cub/agents/cub-reviewer.md (integrity-contract) must be protected."""
    assert _pred("cub/agents/cub-reviewer.md"), "cub/agents/cub-reviewer.md must be blocked"


# ── FLOW cases (must return False — ordinary code, no block) ─────────────────

def test_predicate_allows_src_foo_js():
    """src/foo.js (ordinary foreign-repo code) must NOT be blocked."""
    assert not _pred("src/foo.js"), "src/foo.js must NOT be blocked (ordinary code)"


def test_predicate_allows_lib_bar_py():
    """lib/bar.py (ordinary library code) must NOT be blocked."""
    assert not _pred("lib/bar.py"), "lib/bar.py must NOT be blocked"


def test_predicate_allows_readme():
    """README.md (documentation) must NOT be blocked."""
    assert not _pred("README.md"), "README.md must NOT be blocked"


def test_predicate_allows_app_main_ts():
    """app/main.ts (ordinary application code) must NOT be blocked."""
    assert not _pred("app/main.ts"), "app/main.ts must NOT be blocked"


# ── False-positive guards — substring names must NOT match ───────────────────
# fnmatch anchors to the full basename, so "test_*" requires a literal "test_"
# prefix — NOT a substring. attest.py / latest.py / contest.py must NEVER block.

def test_predicate_no_false_positive_latest_py():
    """latest.py must NOT be blocked (contains 'test' as substring, not prefix)."""
    assert not _pred("latest.py"), (
        "latest.py must NOT be blocked — 'test' is a substring, not a test_ prefix"
    )


def test_predicate_no_false_positive_attest_py():
    """attest.py must NOT be blocked (contains 'test' as substring, not prefix)."""
    assert not _pred("attest.py"), (
        "attest.py must NOT be blocked — 'test' is a substring, not a test_ prefix"
    )


def test_predicate_no_false_positive_contest_py():
    """contest.py must NOT be blocked (contains 'test' as substring, not prefix)."""
    assert not _pred("contest.py"), (
        "contest.py must NOT be blocked — 'test' is a substring, not a test_ prefix"
    )


# ---------------------------------------------------------------------------
# End-to-end advance-target gate — pytest-prefix test files
# (load-bearing: these are the gap the critic identified)
# ---------------------------------------------------------------------------

def test_advance_target_blocks_pytest_prefix_test_file():
    """advance-target blocks a branch editing test_foo.py without --human-approved.

    This is the LOAD-BEARING test for the critic-0.97 gap: test_foo.py was not
    matched by the old predicate (*_test.* suffix), so a worker could silently
    edit pytest-prefix test files without triggering the integrity gate.
    """
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/tamper-tests", {
        "test_foo.py": "# weakened test\n",
    })
    rc, out = _advance(repo, "feat/tamper-tests")
    assert rc != 0, (
        "test_foo.py must be blocked without --human-approved (pytest-prefix oracle)"
    )
    assert out.get("blocked") is True, f"blocked must be True; got {out}"
    assert len(out.get("review_required_paths", [])) > 0


def test_advance_target_allows_ordinary_src_code():
    """advance-target allows src/foo.js without --human-approved (backward-compat).

    Ordinary code on a foreign repo must continue to merge autonomously — the
    predicate must not over-trigger on non-oracle paths.
    """
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/ordinary-code", {
        "src/foo.js": "// new feature\n",
    })
    rc, out = _advance(repo, "feat/ordinary-code")
    assert rc == 0, (
        f"src/foo.js must merge without --human-approved (ordinary code); rc={rc}, out={out}"
    )
    assert out.get("merged") is True, f"merged must be True; got {out}"


# ---------------------------------------------------------------------------
# New tests: fail-closed, Go testdata, JUnit/Kotlin, and extra conventions
# ---------------------------------------------------------------------------

# ── Fail-closed (LOAD-BEARING) ───────────────────────────────────────────────

def test_fail_closed_bad_branch_blocks_without_approval():
    """advance-target BLOCKS (not merges) when git diff cannot classify the diff.

    Inducing the failure: pass a branch name that does not exist in the repo so
    both the three-dot and two-dot git diff commands return nonzero.  Without
    --human-approved the gate must fail closed (blocked=True, exit nonzero).
    """
    repo = _make_git_repo()
    # "nonexistent-branch-xyz" is guaranteed not to exist — git diff will fail.
    rc, out = _advance(repo, "nonexistent-branch-xyz")
    assert rc != 0, (
        "gate must exit nonzero when it cannot classify changes (fail-closed)"
    )
    assert out.get("merged") is False, f"merged must be False (fail-closed); got {out}"
    assert out.get("blocked") is True, f"blocked must be True (fail-closed); got {out}"
    assert "reason" in out, "reason field must be present in fail-closed response"
    reason = out["reason"]
    assert "classify" in reason or "closed" in reason, (
        f"reason must mention classification failure or fail-closed; got {reason!r}"
    )


def test_fail_closed_with_human_approved_proceeds():
    """With --human-approved, even a git-diff-failing branch is allowed to proceed.

    The human has explicitly signed off on the branch, so we trust them even
    when we cannot classify — the gate should NOT block in this case.
    """
    repo = _make_git_repo()
    # "nonexistent-branch-xyz" — git diff fails, but --human-approved is set.
    rc, out = _advance(repo, "nonexistent-branch-xyz", extra_args=["--human-approved"])
    # The merge itself may fail (branch doesn't exist), but the gate must NOT
    # block it with blocked=True.  We just assert it did not emit blocked=True.
    assert out.get("blocked") is not True, (
        f"gate must not block when --human-approved is set, even on diff failure; got {out}"
    )


# ── Go testdata ──────────────────────────────────────────────────────────────

def test_predicate_blocks_go_testdata_toplevel():
    """testdata/fixture.json (Go oracle dir, top-level) must be protected."""
    assert _pred("testdata/fixture.json"), (
        "testdata/fixture.json must be blocked (Go oracle/fixtures directory)"
    )


def test_predicate_blocks_go_testdata_nested():
    """pkg/testdata/x.golden (Go testdata, nested) must be protected at any depth."""
    assert _pred("pkg/testdata/x.golden"), (
        "pkg/testdata/x.golden must be blocked (nested Go testdata directory)"
    )


def test_advance_target_blocks_go_testdata():
    """advance-target blocks a branch editing testdata/fixture.json without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/go-testdata", {
        "testdata/fixture.json": '{"tampered": true}\n',
    })
    rc, out = _advance(repo, "feat/go-testdata")
    assert rc != 0, "testdata/fixture.json must be blocked without --human-approved"
    assert out.get("blocked") is True, f"blocked must be True; got {out}"


# ── JUnit / Kotlin test class naming ────────────────────────────────────────

def test_predicate_blocks_junit_suffix():
    """FooTest.java (JUnit suffix) must be protected."""
    assert _pred("FooTest.java"), "FooTest.java must be blocked (JUnit suffix convention)"


def test_predicate_blocks_junit_prefix():
    """TestFoo.java (JUnit prefix) must be protected."""
    assert _pred("TestFoo.java"), "TestFoo.java must be blocked (JUnit prefix convention)"


def test_predicate_blocks_junit_tests_suffix():
    """BarTests.java (JUnit plural suffix) must be protected."""
    assert _pred("BarTests.java"), "BarTests.java must be blocked (JUnit plural suffix)"


def test_predicate_blocks_kotlin_suffix():
    """FooTest.kt (Kotlin suffix) must be protected."""
    assert _pred("FooTest.kt"), "FooTest.kt must be blocked (Kotlin JUnit suffix)"


def test_predicate_blocks_kotlin_prefix():
    """TestFoo.kt (Kotlin prefix) must be protected."""
    assert _pred("TestFoo.kt"), "TestFoo.kt must be blocked (Kotlin JUnit prefix)"


def test_predicate_blocks_kotlin_tests_suffix():
    """BarTests.kt (Kotlin plural suffix) must be protected."""
    assert _pred("BarTests.kt"), "BarTests.kt must be blocked (Kotlin plural suffix)"


def test_predicate_allows_ordinary_java():
    """Foo.java (ordinary Java class, not a test) must NOT be blocked."""
    assert not _pred("Foo.java"), "Foo.java must NOT be blocked (ordinary Java class)"


def test_predicate_allows_ordinary_kotlin():
    """Bar.kt (ordinary Kotlin class, not a test) must NOT be blocked."""
    assert not _pred("Bar.kt"), "Bar.kt must NOT be blocked (ordinary Kotlin class)"


def test_advance_target_blocks_junit_test_class():
    """advance-target blocks a branch editing FooTest.java without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/junit-tamper", {
        "src/test/FooTest.java": "// weakened test\n",
    })
    rc, out = _advance(repo, "feat/junit-tamper")
    assert rc != 0, "FooTest.java must be blocked without --human-approved"
    assert out.get("blocked") is True, f"blocked must be True; got {out}"


def test_advance_target_allows_ordinary_java_class():
    """advance-target allows an ordinary Java class without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/ordinary-java", {
        "src/main/Foo.java": "// ordinary class\n",
    })
    rc, out = _advance(repo, "feat/ordinary-java")
    assert rc == 0, (
        f"Foo.java must merge without --human-approved (ordinary Java class); rc={rc}, out={out}"
    )
    assert out.get("merged") is True


# ── Extra well-known oracle conventions ─────────────────────────────────────

def test_predicate_blocks_expected_file():
    """x.expected (expected-output oracle file) must be protected."""
    assert _pred("x.expected"), "x.expected must be blocked (expected-output convention)"


def test_predicate_blocks_expected_file_nested():
    """a/b/result.expected (nested expected file) must be protected at any depth."""
    assert _pred("a/b/result.expected"), (
        "a/b/result.expected must be blocked (nested expected-output file)"
    )


def test_predicate_blocks_approved_txt():
    """x.approved.txt (ApprovalTests convention) must be protected."""
    assert _pred("x.approved.txt"), (
        "x.approved.txt must be blocked (ApprovalTests *.approved.* convention)"
    )


def test_predicate_blocks_baseline_dir():
    """baseline/y.json (baseline oracle dir) must be protected."""
    assert _pred("baseline/y.json"), (
        "baseline/y.json must be blocked (baseline oracle directory)"
    )


def test_predicate_blocks_baseline_nested():
    """a/b/baseline/y.json (nested baseline) must be protected at any depth."""
    assert _pred("a/b/baseline/y.json"), (
        "a/b/baseline/y.json must be blocked (nested baseline directory)"
    )


def test_predicate_blocks_cassettes_dir():
    """cassettes/z.yaml (VCR cassette oracle) must be protected."""
    assert _pred("cassettes/z.yaml"), (
        "cassettes/z.yaml must be blocked (VCR cassettes directory)"
    )


def test_predicate_blocks_cassettes_nested():
    """test/cassettes/api_call.yaml (nested VCR cassettes) must be protected."""
    assert _pred("test/cassettes/api_call.yaml"), (
        "test/cassettes/api_call.yaml must be blocked (nested VCR cassettes)"
    )


def test_advance_target_blocks_expected_file():
    """advance-target blocks a branch editing x.expected without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/expected", {
        "output/result.expected": "tampered expected output\n",
    })
    rc, out = _advance(repo, "feat/expected")
    assert rc != 0, "result.expected must be blocked without --human-approved"
    assert out.get("blocked") is True, f"blocked must be True; got {out}"


def test_advance_target_blocks_vcr_cassette():
    """advance-target blocks a branch editing cassettes/z.yaml without --human-approved."""
    repo = _make_git_repo()
    _make_branch_with_files(repo, "feat/cassette", {
        "cassettes/api_response.yaml": "tampered: true\n",
    })
    rc, out = _advance(repo, "feat/cassette")
    assert rc != 0, "cassettes/api_response.yaml must be blocked without --human-approved"
    assert out.get("blocked") is True, f"blocked must be True; got {out}"


# ── Regression guard — existing cases still correct ──────────────────────────

def test_regression_test_foo_py_blocked():
    """Regression: test_foo.py (pytest prefix) still blocked (existing coverage)."""
    assert _pred("test_foo.py"), "regression: test_foo.py must still be blocked"


def test_regression_conftest_blocked():
    """Regression: conftest.py still blocked."""
    assert _pred("conftest.py"), "regression: conftest.py must still be blocked"


def test_regression_golden_file_blocked():
    """Regression: golden/x.json still blocked."""
    assert _pred("golden/x.json"), "regression: golden/x.json must still be blocked"


def test_regression_src_foo_js_flows():
    """Regression: src/foo.js still NOT blocked (ordinary code flows)."""
    assert not _pred("src/foo.js"), "regression: src/foo.js must still flow"


def test_regression_readme_flows():
    """Regression: README.md still NOT blocked."""
    assert not _pred("README.md"), "regression: README.md must still flow"


def test_regression_attest_py_flows():
    """Regression: attest.py still NOT blocked (false-positive guard)."""
    assert not _pred("attest.py"), "regression: attest.py must still flow (not test_)"
