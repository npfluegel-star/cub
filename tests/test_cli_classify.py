# tests/test_cli_classify.py
"""
Tests for `cub classify-changes` — deterministic path classifier for self-build mode.
"""
import json
import pathlib
import re
import subprocess
import sys


def _classify(files_list):
    """Call `cub classify-changes --files '<json>'` and return parsed JSON output."""
    cmd = [
        sys.executable, "-m", "overseer.cli",
        "classify-changes",
        "--files", json.dumps(files_list),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True,
                            cwd=str(pathlib.Path(__file__).parent.parent))
    assert result.returncode == 0, f"classify-changes failed:\n{result.stderr}"
    return json.loads(result.stdout.strip())


# ── Infra path tests ──────────────────────────────────────────────────────────

def test_infra_overseer_module():
    """Files under overseer/ are classified as infra."""
    out = _classify(["overseer/cli.py"])
    assert "overseer/cli.py" in out["infra"]
    assert out["feature"] == []
    assert out["review_required"] is True


def test_infra_store_py():
    """Files matching */store.py are classified as infra."""
    out = _classify(["overseer/store.py"])
    assert "overseer/store.py" in out["infra"]
    assert out["review_required"] is True


def test_infra_tests_dir():
    """Files under tests/ are classified as infra."""
    out = _classify(["tests/test_cli_core.py"])
    assert "tests/test_cli_core.py" in out["infra"]
    assert out["review_required"] is True


def test_infra_pyproject_toml():
    """pyproject.toml is classified as infra."""
    out = _classify(["pyproject.toml"])
    assert "pyproject.toml" in out["infra"]
    assert out["review_required"] is True


def test_infra_setup_py():
    """setup.py is classified as infra."""
    out = _classify(["setup.py"])
    assert "setup.py" in out["infra"]
    assert out["review_required"] is True


def test_infra_cfg_file():
    """*.cfg files are classified as infra."""
    out = _classify(["setup.cfg"])
    assert "setup.cfg" in out["infra"]
    assert out["review_required"] is True


def test_infra_nested_store_py():
    """A nested store.py (any path ending in /store.py) is infra."""
    out = _classify(["cub/store.py"])
    assert "cub/store.py" in out["infra"]
    assert out["review_required"] is True


def test_infra_multiple_infra_paths():
    """Multiple infra paths are all classified as infra."""
    paths = ["overseer/cli.py", "overseer/store.py", "tests/x.py", "pyproject.toml"]
    out = _classify(paths)
    for p in paths:
        assert p in out["infra"], f"{p!r} should be in infra"
    assert out["feature"] == []
    assert out["review_required"] is True


# ── Feature path tests ────────────────────────────────────────────────────────

def test_feature_skills():
    """Files under cub/skills/ are classified as feature."""
    out = _classify(["cub/skills/cub-orchestrator/SKILL.md"])
    assert "cub/skills/cub-orchestrator/SKILL.md" in out["feature"]
    assert out["infra"] == []
    assert out["review_required"] is False


def test_feature_agents():
    """Files under cub/agents/ (non-integrity-contract) are classified as feature."""
    # Note: cub/agents/cub-worker.md, cub-reviewer.md, cub-critic.md are
    # integrity-contract files → classified as infra (see test_integrity_contract_*
    # in test_cli_advance_gate.py).  Use a different agent file here.
    out = _classify(["cub/agents/cub-iteration-agent.md"])
    assert "cub/agents/cub-iteration-agent.md" in out["feature"]
    assert out["infra"] == []
    assert out["review_required"] is False


def test_feature_commands():
    """Files under cub/commands/ are classified as feature."""
    out = _classify(["cub/commands/cub-run.md"])
    assert "cub/commands/cub-run.md" in out["feature"]
    assert out["infra"] == []
    assert out["review_required"] is False


def test_feature_claude_plugin():
    """Files under cub/.claude-plugin/ are classified as feature."""
    out = _classify(["cub/.claude-plugin/plugin.json"])
    assert "cub/.claude-plugin/plugin.json" in out["feature"]
    assert out["infra"] == []
    assert out["review_required"] is False


def test_feature_docs():
    """Files under docs/ are classified as feature."""
    out = _classify(["docs/README.md"])
    assert "docs/README.md" in out["feature"]
    assert out["infra"] == []
    assert out["review_required"] is False


def test_feature_multiple():
    """Multiple feature paths, no infra → review_required false."""
    paths = ["cub/skills/x", "cub/agents/y", "cub/commands/z", "docs/d.md"]
    out = _classify(paths)
    for p in paths:
        assert p in out["feature"], f"{p!r} should be in feature"
    assert out["infra"] == []
    assert out["review_required"] is False


# ── Mixed tests ───────────────────────────────────────────────────────────────

def test_mixed_infra_and_feature():
    """When both infra and feature paths are present, review_required is true."""
    paths = ["overseer/cli.py", "cub/skills/new-skill/SKILL.md"]
    out = _classify(paths)
    assert "overseer/cli.py" in out["infra"]
    assert "cub/skills/new-skill/SKILL.md" in out["feature"]
    assert out["review_required"] is True


def test_mixed_all_categories():
    """Full mix: infra paths go to infra, feature paths go to feature, review_required true."""
    infra_paths = ["overseer/cli.py", "tests/test_something.py", "pyproject.toml"]
    feature_paths = ["cub/skills/foo/SKILL.md", "cub/agents/bar.md", "docs/guide.md"]
    out = _classify(infra_paths + feature_paths)
    for p in infra_paths:
        assert p in out["infra"]
    for p in feature_paths:
        assert p in out["feature"]
    assert out["review_required"] is True


# ── Empty list test ───────────────────────────────────────────────────────────

def test_empty_files_list():
    """Empty input → both lists empty, review_required false."""
    out = _classify([])
    assert out["infra"] == []
    assert out["feature"] == []
    assert out["review_required"] is False


# ── Determinism test ─────────────────────────────────────────────────────────

def test_deterministic():
    """Same input produces same output on two calls."""
    paths = ["overseer/cli.py", "cub/skills/foo/SKILL.md", "tests/x.py"]
    out1 = _classify(paths)
    out2 = _classify(paths)
    assert out1 == out2


# ── Self-build section in SKILL.md ───────────────────────────────────────────

def test_orchestrator_has_self_build_section():
    """cub-program-orchestrator SKILL.md must have a self-build section."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"Self-build mode|self-build mode|self.build mode",
        body, re.IGNORECASE
    ), "SKILL.md must have a 'Self-build mode' subsection"


def test_orchestrator_self_build_detects_cub_repo():
    """self-build section must explain how to detect the C-U-B repo as the target."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"DETECT|detect.*self.build|target.*cub.*repo|cub.*repo.*target",
        body, re.IGNORECASE
    ), "self-build section must explain how to DETECT self-build (target == cub repo)"


def test_orchestrator_self_build_serialize_max_concurrency_1():
    """self-build section must state max_concurrency=1 (serialize)."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"max_concurrency.*1|max.concurrency.*1|serialize|force.*concurrency.*1|concurrency.*1.*self.build",
        body, re.IGNORECASE
    ), "self-build section must force max_concurrency=1 (serialize sub-tasks)"


def test_orchestrator_self_build_classify_changes_gating():
    """self-build section must reference cub classify-changes."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert "cub classify-changes" in body or "classify-changes" in body, \
        "self-build section must reference cub classify-changes for path classification"


def test_orchestrator_self_build_infra_requires_human_review():
    """self-build section must state infra paths require human review (no auto-merge)."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"infra.*human.*review|human.*review.*infra|infra.*NOT.*auto.merge|infra.*do NOT.*auto.merge",
        body, re.IGNORECASE
    ), "self-build section must state infra-touching changes require human review"


def test_orchestrator_self_build_feature_merges_autonomously():
    """self-build section must state feature-only changes merge autonomously to program branch."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"feature.only.*merge.*autonomously|feature.only.*autonomous|autonomous.*merge.*feature.only",
        body, re.IGNORECASE
    ), "self-build section must state feature-only changes merge autonomously to program branch"


def test_orchestrator_self_build_never_auto_push():
    """self-build section must state NEVER auto-push."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    # This is covered by the KA5 invariant + self-build reinforcement
    assert re.search(
        r"NEVER.*auto.push|never.*auto.push|NEVER.*push|never.*push",
        body, re.IGNORECASE
    ), "self-build section (or invariants) must state NEVER auto-push"


def test_orchestrator_self_build_never_hot_reload():
    """self-build section must state NEVER hot-reload its own running code."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"never.*hot.reload|hot.reload.*never|NEVER.*hot.reload|hot-reload.*NEVER",
        body, re.IGNORECASE
    ), "self-build section must state NEVER hot-reload own running code"


def test_orchestrator_self_build_subprocess_cli():
    """self-build section must state sub-tasks run via subprocess cub CLI."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"subprocess|sub.task.*via.*cub.*CLI|cub.*CLI.*subprocess",
        body, re.IGNORECASE
    ), "self-build section must state sub-tasks run via subprocess cub CLI"


def test_orchestrator_self_build_human_restarts():
    """self-build section must state human reviews + merges + restarts cub."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert re.search(
        r"human.*reviews?.*merge.*restart|human.*merge.*main.*restart|restart.*cub|"
        r"human.*restart|after.*program.*human.*merges|merges.*main.*restart",
        body, re.IGNORECASE
    ), "self-build section must state human reviews, merges to main, and restarts cub"


def test_classify_changes_is_real_cli_flag():
    """classify-changes must be a real registered CLI subcommand (coherence guard)."""
    # Run `cub classify-changes --help` and ensure it doesn't fail with 'unrecognized'
    cmd = [sys.executable, "-m", "overseer.cli", "classify-changes", "--files", "[]"]
    result = subprocess.run(cmd, capture_output=True, text=True,
                            cwd=str(pathlib.Path(__file__).parent.parent))
    assert result.returncode == 0, (
        f"classify-changes is not a real registered CLI subcommand.\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )
    out = json.loads(result.stdout.strip())
    assert "infra" in out and "feature" in out and "review_required" in out


# ── Fail-safe: unknown paths force review ────────────────────────────────────

def test_unknown_makefile():
    """Makefile matches neither infra nor feature → unknown list + review_required True."""
    out = _classify(["Makefile"])
    assert "Makefile" in out["unknown"], "Makefile must be in unknown"
    assert out["infra"] == []
    assert out["feature"] == []
    assert out["review_required"] is True


def test_unknown_github_workflow():
    """.github/workflows/ci.yml is unrecognized → unknown list + review_required True."""
    out = _classify([".github/workflows/ci.yml"])
    assert ".github/workflows/ci.yml" in out["unknown"]
    assert out["infra"] == []
    assert out["feature"] == []
    assert out["review_required"] is True


def test_unknown_cub_hooks_loader():
    """cub/hooks/loader.py is unrecognized → unknown list + review_required True."""
    out = _classify(["cub/hooks/loader.py"])
    assert "cub/hooks/loader.py" in out["unknown"]
    assert out["infra"] == []
    assert out["feature"] == []
    assert out["review_required"] is True


def test_unknown_conftest():
    """conftest.py is unrecognized → unknown list + review_required True."""
    out = _classify(["conftest.py"])
    assert "conftest.py" in out["unknown"]
    assert out["infra"] == []
    assert out["feature"] == []
    assert out["review_required"] is True


def test_unknown_cub_init():
    """cub/__init__.py is unrecognized → unknown list + review_required True."""
    out = _classify(["cub/__init__.py"])
    assert "cub/__init__.py" in out["unknown"]
    assert out["infra"] == []
    assert out["feature"] == []
    assert out["review_required"] is True


def test_mixed_feature_and_unknown_requires_review():
    """A changeset with feature + unknown paths requires human review (unknown is not safe)."""
    paths = ["cub/skills/foo/SKILL.md", "Makefile"]
    out = _classify(paths)
    assert "cub/skills/foo/SKILL.md" in out["feature"]
    assert "Makefile" in out["unknown"]
    assert out["infra"] == []
    assert out["review_required"] is True


def test_all_feature_no_review():
    """All-feature changeset with no infra or unknown → review_required False (auto-mergeable)."""
    paths = ["cub/skills/foo/SKILL.md", "cub/agents/bar.md", "docs/guide.md"]
    out = _classify(paths)
    for p in paths:
        assert p in out["feature"], f"{p!r} should be in feature"
    assert out["infra"] == []
    assert out["unknown"] == []
    assert out["review_required"] is False


def test_empty_changeset_no_review():
    """Empty changeset → all lists empty, review_required False (nothing to merge)."""
    out = _classify([])
    assert out["infra"] == []
    assert out["feature"] == []
    assert out["unknown"] == []
    assert out["review_required"] is False
