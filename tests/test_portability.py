# tests/test_portability.py
"""Tests for the three portability fixes: entry-point independence, per-project DB
isolation, and doctor health check."""
import json
import os
import pathlib
import stat
import subprocess
import sys

from tests.test_cli_core import _run


# -- PA1a: entry-point independence ----------------------------------------

def test_python_m_overseer_help_exits_0():
    """python -m overseer --help must exit 0 (portability: no shebang needed)."""
    result = subprocess.run(
        [sys.executable, "-m", "overseer", "--help"],
        capture_output=True
    )
    assert result.returncode == 0, (
        "python -m overseer --help returned " + str(result.returncode) + "\n"
        "stderr: " + result.stderr.decode()
    )


def test_main_module_exists():
    """overseer/__main__.py must exist and import from overseer.cli."""
    p = pathlib.Path("overseer/__main__.py")
    assert p.exists(), "overseer/__main__.py does not exist"
    body = p.read_text()
    assert "overseer.cli" in body or "from .cli" in body, (
        "__main__.py must import from overseer.cli"
    )


# -- PA2: per-project DB isolation / precedence ----------------------------

def test_db_default_resolves_to_cwd_cub_state_db(tmp_path, monkeypatch):
    """No --db, no env var -> resolves to <cwd>/.cub/state.db."""
    from overseer.cli import _resolve_db_path
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CUB_STATE_DB", raising=False)

    resolved = _resolve_db_path(None)
    expected = os.path.join(str(tmp_path), ".cub", "state.db")
    assert resolved == expected, "Expected " + repr(expected) + ", got " + repr(resolved)
    # The .cub dir must have been created
    assert os.path.isdir(os.path.join(str(tmp_path), ".cub"))


def test_db_env_var_overrides_cwd(tmp_path, monkeypatch):
    """$CUB_STATE_DB overrides the cwd-based default."""
    from overseer.cli import _resolve_db_path
    env_db = str(tmp_path / "env_override.db")
    monkeypatch.setenv("CUB_STATE_DB", env_db)
    monkeypatch.chdir(tmp_path)

    resolved = _resolve_db_path(None)
    assert resolved == env_db, "Expected env var value " + repr(env_db) + ", got " + repr(resolved)


def test_db_explicit_overrides_env_and_cwd(tmp_path, monkeypatch):
    """--db explicit path overrides both $CUB_STATE_DB and cwd default."""
    from overseer.cli import _resolve_db_path
    explicit_db = str(tmp_path / "explicit.db")
    env_db = str(tmp_path / "env.db")
    monkeypatch.setenv("CUB_STATE_DB", env_db)
    monkeypatch.chdir(tmp_path)

    resolved = _resolve_db_path(explicit_db)
    assert resolved == explicit_db, "Expected explicit " + repr(explicit_db) + ", got " + repr(resolved)


def test_db_fallback_to_home_when_cwd_not_writable(tmp_path, monkeypatch):
    """When cwd is not writable, fall back to ~/.cub/state.db."""
    from overseer.cli import _resolve_db_path
    monkeypatch.delenv("CUB_STATE_DB", raising=False)

    # Make a read-only directory to use as cwd
    ro_dir = tmp_path / "ro"
    ro_dir.mkdir()
    monkeypatch.chdir(ro_dir)
    ro_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)  # read + execute only (no write)

    try:
        resolved = _resolve_db_path(None)
        expected = os.path.expanduser("~/.cub/state.db")
        assert resolved == expected, "Expected fallback " + repr(expected) + ", got " + repr(resolved)
    finally:
        # Restore permissions so tmp_path cleanup can succeed
        ro_dir.chmod(stat.S_IRWXU)


# -- PA3: cub doctor --json health check -----------------------------------

def test_doctor_json_reports_required_keys(tmp_path):
    """cub doctor --json must report python_version, cub_on_path, git_available,
    db_path, db_writable, ok, and issues."""
    rc, out = _run(["doctor", "--json", "--db", str(tmp_path / "d.db")])
    assert rc == 0, "doctor --json returned " + str(rc) + "\nOutput: " + out
    report = json.loads(out)
    for key in ("python_version", "cub_on_path", "git_available", "db_path", "db_writable", "ok", "issues"):
        assert key in report, "doctor --json missing key: " + key


def test_doctor_json_python_version_plausible(tmp_path):
    """python_version must look like a version string (e.g. 3.11.x)."""
    rc, out = _run(["doctor", "--json", "--db", str(tmp_path / "d.db")])
    report = json.loads(out)
    ver = report["python_version"]
    parts = ver.split(".")
    assert len(parts) >= 2, "python_version looks wrong: " + repr(ver)
    assert parts[0].isdigit() and parts[1].isdigit(), "python_version not numeric: " + repr(ver)


def test_doctor_json_ok_flag(tmp_path):
    """ok flag must be True when there are no issues (db path is explicitly given)."""
    rc, out = _run(["doctor", "--json", "--db", str(tmp_path / "d.db")])
    report = json.loads(out)
    assert report["ok"] is True, "Expected ok=True, got: " + str(report)
    assert report["issues"] == [], "Expected no issues, got: " + str(report["issues"])


def test_doctor_json_git_available_is_bool(tmp_path):
    """git_available must be a bool (not failure if git is absent -- it is optional)."""
    rc, out = _run(["doctor", "--json", "--db", str(tmp_path / "d.db")])
    report = json.loads(out)
    assert isinstance(report["git_available"], bool), (
        "git_available must be bool, got " + str(type(report["git_available"]))
    )


# -- PA1b: cub-setup command + skill --------------------------------------

def test_cub_setup_command_exists():
    """cub-setup command file must exist with a description."""
    p = pathlib.Path("cub/commands/cub-setup.md")
    assert p.exists(), "cub/commands/cub-setup.md does not exist"
    body = p.read_text()
    assert "description" in body, "cub-setup.md must have a description"


def test_cub_setup_skill_exists():
    """cub-setup skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-setup/SKILL.md")
    assert p.exists(), "cub/skills/cub-setup/SKILL.md does not exist"
    body = p.read_text()
    assert "name: cub-setup" in body, "cub-setup SKILL.md must declare name: cub-setup"


def test_cub_setup_skill_uses_real_install_commands():
    """Skill must reference pipx and pip with the real git+ URL."""
    body = pathlib.Path("cub/skills/cub-setup/SKILL.md").read_text()
    assert "pipx install git+" in body, "skill must use pipx install git+..."
    assert "pip install --user git+" in body, "skill must use pip install --user git+..."
    assert "npfluegel-star/cub" in body, "skill must reference the real repo URL"


def test_cub_setup_skill_is_fail_safe():
    """Skill must describe graceful failure handling (not crash)."""
    body = pathlib.Path("cub/skills/cub-setup/SKILL.md").read_text().lower()
    assert "fail" in body, "skill must mention failure handling"
    assert (
        "graceful" in body or "do not crash" in body
        or "do not raise" in body or "actionable" in body
    ), "skill must describe graceful/actionable failure reporting"


def test_cub_setup_skill_checks_path_first():
    """Skill must check if cub is already on PATH before installing."""
    body = pathlib.Path("cub/skills/cub-setup/SKILL.md").read_text()
    assert "command -v cub" in body or "PATH" in body, (
        "skill must check if cub is already on PATH"
    )


def test_cub_setup_python_m_overseer_fallback():
    """Skill must mention python -m overseer as a fallback verification."""
    body = pathlib.Path("cub/skills/cub-setup/SKILL.md").read_text()
    assert "python -m overseer" in body, (
        "skill must document python -m overseer as fallback when shebang fails"
    )


def test_plugin_json_lists_18_commands_including_setup():
    """plugin.json must list 19 commands including cub-setup."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, "expected 23 commands, got " + str(len(m["commands"]))
    cmd_str = " ".join(m["commands"])
    assert "cub-setup" in cmd_str, "plugin.json must list cub-setup"
