# tests/test_cli_doctor.py
import importlib
import json
import sys
import types
from tests.test_cli_core import _run
from overseer import cli


def test_doctor_ok():
    rc, out = _run(["doctor"])
    assert rc == 0 and "ok" in out.lower()


def test_retired_modules_absent():
    for m in ("overseer.claude_backend","overseer.worker","overseer.learning"):
        assert importlib.util.find_spec(m) is None


def test_dashboard_cli_launches(tmp_path, monkeypatch):
    fake = types.ModuleType("uvicorn"); calls = {}
    fake.run = lambda app, host=None, port=None: calls.update(port=port)
    monkeypatch.setitem(sys.modules, "uvicorn", fake)
    rc, _ = _run(["dashboard","--db",str(tmp_path/"o.db"),"--port","9100"])
    assert rc == 0 and calls["port"] == 9100


# ── H2a: Python < 3.11 enforcement ───────────────────────────────────────────

def test_doctor_report_old_python_sets_ok_false(monkeypatch):
    """_doctor_report with Python < 3.11 must set ok=False and include an issue."""
    monkeypatch.setattr(sys, "version_info", (3, 10, 0))
    import overseer.cli as _cli
    monkeypatch.setattr(_cli.sys, "version_info", (3, 10, 0))
    report = _cli._doctor_report("/tmp/test.db")
    assert report["ok"] is False, "ok must be False for Python < 3.11"
    assert report["python_ok"] is False, "python_ok must be False for Python < 3.11"
    assert any("3.11" in issue or "upgrade" in issue.lower() for issue in report["issues"]), (
        "issues must mention 3.11 upgrade requirement; got: " + str(report["issues"])
    )


def test_doctor_report_current_python_passes(tmp_path):
    """_doctor_report with current Python (>=3.11) must have python_ok=True."""
    assert sys.version_info >= (3, 11), "test environment must be Python 3.11+"
    report = cli._doctor_report(str(tmp_path / "state.db"))
    assert report["python_ok"] is True, "python_ok should be True on Python 3.11+"


def test_doctor_json_old_python_ok_false(monkeypatch, tmp_path):
    """cub doctor --json with simulated Python < 3.11 must return ok=False."""
    import overseer.cli as _cli
    monkeypatch.setattr(_cli.sys, "version_info", (3, 10, 5))
    rc, out = _run(["doctor", "--json", "--db", str(tmp_path / "d.db")])
    report = json.loads(out)
    assert report["ok"] is False, "ok must be False when Python < 3.11"
    assert "python_ok" in report
    assert report["python_ok"] is False


# ── H2b: Readiness verdict one-liner ─────────────────────────────────────────

def test_doctor_text_ends_with_ready(tmp_path):
    """cub doctor (text mode) must end with 'READY' or 'NOT READY'."""
    rc, out = _run(["doctor", "--db", str(tmp_path / "d.db")])
    last_line = out.strip().splitlines()[-1]
    assert last_line.startswith("READY") or last_line.startswith("NOT READY"), (
        "Last line must be 'READY ...' or 'NOT READY: ...', got: " + repr(last_line)
    )


def test_doctor_text_ready_when_ok(tmp_path):
    """When all checks pass, last line must be 'READY ✓'."""
    rc, out = _run(["doctor", "--db", str(tmp_path / "d.db")])
    if rc == 0:
        last_line = out.strip().splitlines()[-1]
        assert "READY" in last_line and "NOT READY" not in last_line, (
            "Expected READY (not NOT READY) when rc=0, got: " + repr(last_line)
        )


def test_doctor_text_not_ready_when_issue(monkeypatch, tmp_path):
    """When Python < 3.11, last line must start with 'NOT READY:'."""
    import overseer.cli as _cli
    monkeypatch.setattr(_cli.sys, "version_info", (3, 9, 0))
    rc, out = _run(["doctor", "--db", str(tmp_path / "d.db")])
    assert rc != 0, "exit code should be non-zero when not ready"
    last_line = out.strip().splitlines()[-1]
    assert last_line.startswith("NOT READY:"), (
        "Expected 'NOT READY: ...' when Python < 3.11, got: " + repr(last_line)
    )


# ── H2c: _doctor_report shared helper ────────────────────────────────────────

def test_doctor_report_is_callable():
    """_doctor_report must be importable from overseer.cli."""
    assert callable(cli._doctor_report), "_doctor_report must be a callable in overseer.cli"


def test_doctor_report_keys(tmp_path):
    """_doctor_report must return all expected keys."""
    report = cli._doctor_report(str(tmp_path / "state.db"))
    for key in ("python_version", "python_ok", "cub_on_path", "git_available",
                "db_path", "db_writable", "db_is_shared_fallback", "ok", "issues",
                "retired_modules"):
        assert key in report, f"_doctor_report missing key: {key}"


def test_build_briefing_health_has_system_block(tmp_path):
    """build_briefing health dict must include a 'system' sub-block from _doctor_report."""
    from overseer.store import Store
    store = Store(str(tmp_path / "b.db"))
    result = cli.build_briefing(store)
    assert "health" in result
    health = result["health"]
    assert "system" in health, "health must include 'system' sub-block"
    system = health["system"]
    for key in ("python_ok", "cub_on_path", "git_available", "db_writable", "ok"):
        assert key in system, f"health['system'] missing key: {key}"


def test_build_briefing_system_uses_doctor_report(tmp_path, monkeypatch):
    """health['system']['ok'] must reflect _doctor_report (no drift)."""
    import overseer.cli as _cli
    from overseer.store import Store
    store = Store(str(tmp_path / "b.db"))

    # Make _doctor_report always return ok=False to verify build_briefing uses it
    monkeypatch.setattr(_cli, "_doctor_report", lambda db_path: {
        "python_ok": False,
        "cub_on_path": True,
        "git_available": True,
        "db_writable": True,
        "db_is_shared_fallback": False,
        "ok": False,
        "issues": ["simulated issue"],
    })

    result = _cli.build_briefing(store)
    assert result["health"]["system"]["ok"] is False, (
        "build_briefing must propagate _doctor_report ok=False into health['system']"
    )


# ── H3: multi-user collision guard ───────────────────────────────────────────

def test_is_shared_db_fallback_detects_home_cub(tmp_path):
    """_is_shared_db_fallback must return True for ~/.cub/state.db."""
    import os
    shared = os.path.expanduser("~/.cub/state.db")
    assert cli._is_shared_db_fallback(shared) is True


def test_is_shared_db_fallback_false_for_other_paths(tmp_path):
    """_is_shared_db_fallback must return False for explicit/env paths."""
    assert cli._is_shared_db_fallback(str(tmp_path / "state.db")) is False


def test_doctor_report_flags_shared_fallback():
    """_doctor_report flags db_is_shared_fallback=True for ~/.cub/state.db."""
    import os
    shared = os.path.expanduser("~/.cub/state.db")
    report = cli._doctor_report(shared)
    assert report["db_is_shared_fallback"] is True


def test_doctor_report_no_shared_flag_for_explicit_path(tmp_path):
    """_doctor_report sets db_is_shared_fallback=False for an explicit path."""
    report = cli._doctor_report(str(tmp_path / "state.db"))
    assert report["db_is_shared_fallback"] is False


def test_resolve_db_explicit_no_warning(tmp_path, monkeypatch, capsys):
    """--db explicit path: no shared-fallback warning on stderr."""
    import overseer.cli as _cli
    monkeypatch.delenv("CUB_STATE_DB", raising=False)
    explicit = str(tmp_path / "explicit.db")
    _cli._resolve_db_path(explicit)
    captured = capsys.readouterr()
    assert "shared fallback" not in captured.err.lower(), (
        "Should not warn when an explicit db path is given"
    )


def test_resolve_db_env_no_warning(tmp_path, monkeypatch, capsys):
    """$CUB_STATE_DB set: no shared-fallback warning on stderr."""
    import overseer.cli as _cli
    env_path = str(tmp_path / "env.db")
    monkeypatch.setenv("CUB_STATE_DB", env_path)
    _cli._resolve_db_path(None)
    captured = capsys.readouterr()
    assert "shared fallback" not in captured.err.lower(), (
        "Should not warn when CUB_STATE_DB env var is set"
    )


def test_resolve_db_cwd_no_warning(tmp_path, monkeypatch, capsys):
    """Writable cwd resolves to .cub/state.db: no shared-fallback warning."""
    import overseer.cli as _cli
    monkeypatch.delenv("CUB_STATE_DB", raising=False)
    monkeypatch.chdir(tmp_path)
    _cli._resolve_db_path(None)
    captured = capsys.readouterr()
    assert "shared fallback" not in captured.err.lower(), (
        "Should not warn when cwd is writable"
    )


def test_doctor_json_has_shared_fallback_key(tmp_path):
    """cub doctor --json must include db_is_shared_fallback key."""
    rc, out = _run(["doctor", "--json", "--db", str(tmp_path / "d.db")])
    report = json.loads(out)
    assert "db_is_shared_fallback" in report, (
        "doctor --json must include db_is_shared_fallback"
    )
    assert report["db_is_shared_fallback"] is False, (
        "db_is_shared_fallback must be False when --db is given explicitly"
    )


# ── INSTALL.md has CUB_STATE_DB multi-user note ───────────────────────────────

def test_install_md_has_multiuser_note():
    """INSTALL.md must document CUB_STATE_DB for shared/multi-user infrastructure."""
    import pathlib
    body = pathlib.Path("INSTALL.md").read_text()
    assert "CUB_STATE_DB" in body, "INSTALL.md must mention CUB_STATE_DB"
    assert "shared" in body.lower() or "multi-user" in body.lower(), (
        "INSTALL.md must mention shared/multi-user usage"
    )


# ── cub-setup SKILL.md has readiness verdict step ────────────────────────────

def test_cub_setup_skill_has_doctor_readiness_step():
    """cub-setup SKILL.md must document auto-running cub doctor after install."""
    import pathlib
    body = pathlib.Path("cub/skills/cub-setup/SKILL.md").read_text()
    assert "cub doctor" in body, "SKILL.md must reference 'cub doctor'"
    assert "READY" in body, "SKILL.md must mention the READY verdict"
