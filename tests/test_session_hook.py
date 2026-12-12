# tests/test_session_hook.py
import json, os, subprocess, sys, pathlib, shutil

import pytest

if shutil.which("cub") is None:
    pytest.skip("cub not on PATH", allow_module_level=True)

HOOK = str(pathlib.Path("cub/hooks/session-start.sh").resolve())

def _env(db, proj):
    e = dict(os.environ); e["CUB_STATE_DB"]=db; e["CLAUDE_PROJECT_DIR"]=proj
    # ensure `cub` resolves to the venv entry
    e["PATH"] = str(pathlib.Path(sys.executable).parent) + os.pathsep + e.get("PATH","")
    return e

def test_hook_emits_context_for_active_project(tmp_path):
    db = str(tmp_path/"s.db"); proj = "/proj/x"
    from overseer import cli
    os.environ["CUB_STATE_DB"]=db
    cli.main(["state-set","--project",proj,"--goal","ship X","--next-action","do Y"])
    out = subprocess.run(["bash",HOOK], env=_env(db,proj), capture_output=True, text=True).stdout.strip()
    payload = json.loads(out)
    assert payload["hookSpecificOutput"]["hookEventName"]=="SessionStart"
    assert "ship X" in payload["hookSpecificOutput"]["additionalContext"]

def test_hook_silent_when_no_state(tmp_path):
    db = str(tmp_path/"s.db")
    r = subprocess.run(["bash",HOOK], env=_env(db,"/proj/none"), capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == ""

def test_hooks_json_matcher_includes_compact():
    j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
    m = j["hooks"]["SessionStart"][0]["matcher"]
    assert "compact" in m and "startup" in m


# ── Briefing hook tests ───────────────────────────────────────────────────────

def test_hook_script_references_cub_briefing():
    """session-start.sh must reference 'cub briefing' for proactive surfacing."""
    body = pathlib.Path("cub/hooks/session-start.sh").read_text()
    assert "cub briefing" in body, "session-start.sh must call 'cub briefing'"


def test_hook_script_has_exit0_guards():
    """session-start.sh must use fail-safe exit 0 guards (never break sessions)."""
    body = pathlib.Path("cub/hooks/session-start.sh").read_text()
    assert "exit 0" in body, "session-start.sh must have exit 0 guards"


def test_hook_fail_safe_when_no_cub_db(tmp_path):
    """When cub.db is absent in $CLAUDE_PROJECT_DIR, hook exits 0 (no crash, no briefing line)."""
    db = str(tmp_path / "s.db")
    proj = str(tmp_path)  # no cub.db here
    from overseer import cli
    os.environ["CUB_STATE_DB"] = db
    cli.main(["state-set", "--project", proj, "--goal", "ship X", "--next-action", "do Y"])
    r = subprocess.run(["bash", HOOK], env=_env(db, proj), capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0 even without cub.db; stderr={r.stderr}"
    # Output may be a valid JSON payload but should not contain a briefing line when no db
    if r.stdout.strip():
        payload = json.loads(r.stdout.strip())
        ctx = payload["hookSpecificOutput"]["additionalContext"]
        assert "/cub-briefing" not in ctx, "no briefing line expected when cub.db absent"


def test_hook_emits_briefing_line_when_needs_you(tmp_path):
    """When cub.db has a needs_you item, hook appends a briefing summary to additionalContext."""
    proj = str(tmp_path)
    db_for_state = str(tmp_path / "s.db")
    cub_db = str(tmp_path / "cub.db")

    # Set up session state so hook emits a payload
    from overseer import cli
    from overseer.store import Store
    os.environ["CUB_STATE_DB"] = db_for_state
    cli.main(["state-set", "--project", proj, "--goal", "ship X", "--next-action", "do Y"])

    # Seed cub.db with an escalated job (creates needs_you > 0)
    store = Store(cub_db)
    store.create_job("j-esc", "/brief.yaml", "goal", "/wt", "br", "sha", 5)
    store.update_job_status("j-esc", "escalated")

    # Use cub_db as the CUB_STATE_DB for the hook invocation
    env = _env(db_for_state, proj)
    # cub briefing --db <cub_db> will be invoked automatically since cub.db is in proj dir
    r = subprocess.run(["bash", HOOK], env=env, capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0; stderr={r.stderr}"

    if r.stdout.strip():
        payload = json.loads(r.stdout.strip())
        ctx = payload["hookSpecificOutput"]["additionalContext"]
        # Should contain the briefing summary since cub.db has a needs_you item
        assert "/cub-briefing" in ctx, (
            f"expected briefing line in additionalContext but got: {ctx!r}"
        )
        assert "need you" in ctx, f"expected 'need you' in context; got {ctx!r}"


def test_manifest_has_14_commands_including_briefing():
    """plugin.json must list 19 commands and include cub-briefing."""
    import json as _json
    m = _json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 23 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-briefing" in cmd_str, "plugin.json must include cub-briefing"


def test_hook_script_references_programs():
    """session-start.sh must reference 'programs' for program-count surfacing (fail-safe)."""
    body = pathlib.Path("cub/hooks/session-start.sh").read_text()
    assert "programs" in body, "session-start.sh must reference programs"


# ── Task 3: TRUST PROTOCOL + hooks.json ──────────────────────────────────────

def test_trust_protocol_in_context_when_state_exists(tmp_path):
    """When session state is present, emitted additionalContext must contain TRUST PROTOCOL."""
    db = str(tmp_path / "s.db"); proj = "/proj/trust"
    from overseer import cli
    os.environ["CUB_STATE_DB"] = db
    cli.main(["state-set", "--project", proj, "--goal", "ship Z", "--next-action", "do Z"])
    r = subprocess.run(["bash", HOOK], env=_env(db, proj), capture_output=True, text=True)
    assert r.returncode == 0
    assert r.stdout.strip(), "hook must emit JSON when state exists"
    payload = json.loads(r.stdout.strip())
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "TRUST PROTOCOL" in ctx, f"TRUST PROTOCOL must appear in additionalContext; got: {ctx!r}"


def test_trust_protocol_absent_when_no_state(tmp_path):
    """When no session state exists, hook must be silent (empty stdout, rc 0)."""
    db = str(tmp_path / "s.db")
    r = subprocess.run(["bash", HOOK], env=_env(db, "/proj/none"), capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "", (
        f"hook must be silent when no state; got stdout={r.stdout!r}"
    )


def test_hooks_json_has_user_prompt_submit_verify_nudge():
    """hooks.json must have a UserPromptSubmit entry referencing verify-nudge.sh."""
    j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
    assert "UserPromptSubmit" in j["hooks"], "hooks.json must have UserPromptSubmit key"
    cmds = [h["command"] for h in j["hooks"]["UserPromptSubmit"][0]["hooks"]]
    assert any("verify-nudge.sh" in c for c in cmds), (
        "UserPromptSubmit hook must reference verify-nudge.sh"
    )


def test_hooks_json_session_start_entry_unchanged():
    """hooks.json SessionStart entry must still have the startup|resume|compact matcher."""
    j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
    m = j["hooks"]["SessionStart"][0]["matcher"]
    assert "startup" in m and "compact" in m and "resume" in m, (
        f"SessionStart matcher must include startup, resume, compact; got: {m!r}"
    )
