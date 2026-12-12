"""Tests for the WATCHER activity-event foundation.

Covers:
- Migration v40: activity_events + activity_config tables
- Store methods: add_activity_event, list_activity_events, get/set_capture_level
- _redact: secret patterns + no over-redaction of normal prose
- _resolve_activity_db: $CUB_ACTIVITY_DB override; default is ~/.cub/activity.db
- CLI: activity-add (capture-level gating), activity-list (filters), activity-config
"""
import json
import os
import sqlite3
import time
import uuid

import pytest

from overseer.store import Store
from overseer.cli import _redact, _resolve_activity_db
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _act_store(tmp_path) -> Store:
    return Store(str(tmp_path / "activity.db"))


def _activity_run(args, env_db=None, tmp_path=None):
    """Run a CLI command with an optional CUB_ACTIVITY_DB env override."""
    old = os.environ.get("CUB_ACTIVITY_DB")
    try:
        if env_db is not None:
            os.environ["CUB_ACTIVITY_DB"] = env_db
        elif "CUB_ACTIVITY_DB" in os.environ:
            del os.environ["CUB_ACTIVITY_DB"]
        return _run(args)
    finally:
        if old is not None:
            os.environ["CUB_ACTIVITY_DB"] = old
        elif "CUB_ACTIVITY_DB" in os.environ:
            del os.environ["CUB_ACTIVITY_DB"]


# ---------------------------------------------------------------------------
# Migration v40: table presence + columns
# ---------------------------------------------------------------------------

def test_v40_activity_events_table(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(activity_events)")}
    conn.close()
    expected = {
        "id", "ts", "project", "session_id", "event_type",
        "task_type", "content", "summary", "outcome", "duration_s", "meta",
    }
    assert expected <= cols, f"missing columns: {expected - cols}"


def test_v40_activity_config_table(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(activity_config)")}
    conn.close()
    expected = {"id", "capture_level", "updated_at"}
    assert expected <= cols, f"missing columns: {expected - cols}"


def test_v40_in_schema_migrations(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    conn.close()
    assert 40 in versions


# ---------------------------------------------------------------------------
# Store: add_activity_event / list_activity_events round-trip
# ---------------------------------------------------------------------------

def test_add_and_list_roundtrip(tmp_path):
    s = _act_store(tmp_path)
    eid = str(uuid.uuid4())
    now = time.time()
    s.add_activity_event(
        id=eid, ts=now, project="/proj/x", session_id="sess-1",
        event_type="task_complete", task_type="coding",
        content="wrote a function", summary="function written",
        outcome="pass", duration_s=30.5, meta={"tokens": 100},
    )
    rows = s.list_activity_events()
    assert len(rows) == 1
    r = rows[0]
    assert r["id"] == eid
    assert r["project"] == "/proj/x"
    assert r["session_id"] == "sess-1"
    assert r["event_type"] == "task_complete"
    assert r["task_type"] == "coding"
    assert r["content"] == "wrote a function"
    assert r["summary"] == "function written"
    assert r["outcome"] == "pass"
    assert abs(r["duration_s"] - 30.5) < 0.001
    # meta deserialized to dict
    assert r["meta"] == {"tokens": 100}


def test_list_ordered_by_ts(tmp_path):
    s = _act_store(tmp_path)
    base_ts = time.time()
    for i in range(3):
        s.add_activity_event(
            id=str(i), ts=base_ts + i, project="/proj/x", session_id="s",
            event_type="t",
        )
    rows = s.list_activity_events()
    assert [r["id"] for r in rows] == ["0", "1", "2"]


def test_list_filter_event_type(tmp_path):
    s = _act_store(tmp_path)
    s.add_activity_event(id="a", ts=1.0, project="/p", session_id="s", event_type="start")
    s.add_activity_event(id="b", ts=2.0, project="/p", session_id="s", event_type="stop")
    rows = s.list_activity_events(event_type="start")
    assert len(rows) == 1
    assert rows[0]["id"] == "a"


def test_list_filter_project(tmp_path):
    s = _act_store(tmp_path)
    s.add_activity_event(id="a", ts=1.0, project="/proj/A", session_id="s", event_type="t")
    s.add_activity_event(id="b", ts=2.0, project="/proj/B", session_id="s", event_type="t")
    rows = s.list_activity_events(project="/proj/A")
    assert len(rows) == 1
    assert rows[0]["id"] == "a"


def test_list_filter_since(tmp_path):
    s = _act_store(tmp_path)
    s.add_activity_event(id="old", ts=100.0, project="/p", session_id="s", event_type="t")
    s.add_activity_event(id="new", ts=200.0, project="/p", session_id="s", event_type="t")
    rows = s.list_activity_events(since=150.0)
    assert len(rows) == 1
    assert rows[0]["id"] == "new"


def test_list_limit(tmp_path):
    s = _act_store(tmp_path)
    for i in range(5):
        s.add_activity_event(id=str(i), ts=float(i), project="/p", session_id="s", event_type="t")
    rows = s.list_activity_events(limit=3)
    assert len(rows) == 3


# ---------------------------------------------------------------------------
# Store: get/set capture_level
# ---------------------------------------------------------------------------

def test_get_capture_level_defaults_to_metadata_not_rich(tmp_path):
    """An UNSET capture level means nobody chose, and it must not resolve to the maximum tier.

    Changed from 'rich' on 2026-07-30, before this plugin went to colleagues. The Stop hook writes on
    every turn end from the moment of install, opt-out only, and nothing tells the user — so defaulting
    an unchosen value to full content capture is capture without consent. 'metadata' keeps what makes
    the tool useful (project, session, timestamp) and drops the content.

    This assertion is the guard. If it fails, someone has restored a default that silently records the
    content of a colleague's work.
    """
    s = _act_store(tmp_path)
    assert s.get_capture_level() == "metadata"


def test_set_and_get_capture_level(tmp_path):
    s = _act_store(tmp_path)
    s.set_capture_level("off")
    assert s.get_capture_level() == "off"
    s.set_capture_level("metadata")
    assert s.get_capture_level() == "metadata"
    s.set_capture_level("rich")
    assert s.get_capture_level() == "rich"


def test_set_capture_level_invalid_raises(tmp_path):
    s = _act_store(tmp_path)
    with pytest.raises(ValueError):
        s.set_capture_level("verbose")


def test_set_capture_level_idempotent(tmp_path):
    s = _act_store(tmp_path)
    s.set_capture_level("off")
    s.set_capture_level("off")  # should not error
    assert s.get_capture_level() == "off"


# ---------------------------------------------------------------------------
# _redact: secret patterns
# ---------------------------------------------------------------------------

def test_redact_sk_api_key():
    text = "Use this key: sk-abc123XYZ789ABCDEF1234567890ABCD"
    result = _redact(text)
    assert "[REDACTED]" in result
    assert "sk-abc123XYZ789ABCDEF1234567890ABCD" not in result


def test_redact_openai_style_key():
    text = "key=sk-proj-aBcDeFgHiJkLmNoPqRsTuVwXyZ123456789012345678"
    result = _redact(text)
    assert "[REDACTED]" in result


def test_redact_github_pat():
    text = "token: ghp_aBcDeFgHiJkLmNoPqRsTuVwXyZ1234567890abcdef"
    result = _redact(text)
    assert "[REDACTED]" in result
    assert "ghp_" not in result


def test_redact_aws_key():
    text = "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE"
    result = _redact(text)
    assert "[REDACTED]" in result


def test_redact_bearer_token():
    text = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload"
    result = _redact(text)
    assert "[REDACTED]" in result


def test_redact_email():
    text = "Contact me at user@example.com for details"
    result = _redact(text)
    assert "[REDACTED]" in result
    assert "user@example.com" not in result


def test_redact_long_opaque_token():
    # 40+ char base64-like token
    long_token = "A" * 42
    text = f"token={long_token}"
    result = _redact(text)
    assert "[REDACTED]" in result


def test_redact_normal_prose_unchanged():
    prose = "The quick brown fox jumps over the lazy dog."
    result = _redact(prose)
    assert result == prose


def test_redact_short_words_unchanged():
    text = "Use sqlite for storage, not redis or postgres"
    result = _redact(text)
    assert result == text


def test_redact_code_snippets_not_over_redacted():
    code = "def hello(name): return f'Hello, {name}!'"
    result = _redact(code)
    # No secrets; should not be redacted
    assert "[REDACTED]" not in result


def test_redact_empty_string():
    assert _redact("") == ""


def test_redact_none_passthrough():
    # _redact is only called on non-None strings in the CLI handler
    # but let's ensure it handles falsy gracefully
    assert _redact("") == ""


def test_redact_multiple_secrets():
    text = "key=sk-abc123XYZabcdefghijklmnopqrstuvwxyz123456 user=foo@bar.com"
    result = _redact(text)
    assert result.count("[REDACTED]") >= 2
    assert "sk-" not in result
    assert "foo@bar.com" not in result


# ---------------------------------------------------------------------------
# _resolve_activity_db: env override + default
# ---------------------------------------------------------------------------

def test_resolve_activity_db_env_override(tmp_path):
    custom = str(tmp_path / "custom_activity.db")
    old = os.environ.get("CUB_ACTIVITY_DB")
    try:
        os.environ["CUB_ACTIVITY_DB"] = custom
        result = _resolve_activity_db()
        assert result == custom
    finally:
        if old is not None:
            os.environ["CUB_ACTIVITY_DB"] = old
        elif "CUB_ACTIVITY_DB" in os.environ:
            del os.environ["CUB_ACTIVITY_DB"]


def test_resolve_activity_db_explicit_override(tmp_path):
    explicit = str(tmp_path / "explicit_activity.db")
    old = os.environ.get("CUB_ACTIVITY_DB")
    try:
        # Even if env is set, explicit wins
        os.environ["CUB_ACTIVITY_DB"] = str(tmp_path / "env_activity.db")
        result = _resolve_activity_db(explicit_db=explicit)
        assert result == explicit
    finally:
        if old is not None:
            os.environ["CUB_ACTIVITY_DB"] = old
        elif "CUB_ACTIVITY_DB" in os.environ:
            del os.environ["CUB_ACTIVITY_DB"]


def test_resolve_activity_db_default_contains_cub_activity(tmp_path, monkeypatch):
    """Default (no env, no explicit) resolves to <tmp_home>/.cub/activity.db.

    HOME is redirected to tmp_path so the real ~/.cub is NEVER created or
    touched by this test.
    """
    fake_home = str(tmp_path / "fake_home")
    monkeypatch.setenv("HOME", fake_home)
    monkeypatch.setenv("USERPROFILE", fake_home)  # Windows compat; harmless on macOS/Linux
    monkeypatch.delenv("CUB_ACTIVITY_DB", raising=False)
    result = _resolve_activity_db()
    # Must end with activity.db and contain .cub
    assert result.endswith("activity.db")
    assert ".cub" in result
    # Critically: the resolved path must be under our fake home, not the real one
    assert result.startswith(fake_home), (
        f"_resolve_activity_db() returned {result!r} which is NOT under fake_home "
        f"{fake_home!r} — the real ~/.cub may have been touched"
    )


def test_resolve_activity_db_does_not_equal_state_db(tmp_path, monkeypatch):
    """Activity DB path is distinct from the state DB path.

    HOME is redirected to tmp_path so the real ~/.cub is NEVER created or
    touched by this test.
    """
    from overseer.cli import _resolve_db_path
    fake_home = str(tmp_path / "fake_home")
    monkeypatch.setenv("HOME", fake_home)
    monkeypatch.setenv("USERPROFILE", fake_home)  # Windows compat; harmless on macOS/Linux
    monkeypatch.delenv("CUB_ACTIVITY_DB", raising=False)
    monkeypatch.delenv("CUB_STATE_DB", raising=False)
    activity = _resolve_activity_db()
    # Activity DB must not be named state.db
    assert not activity.endswith("state.db")
    assert "activity" in activity
    # Must be under the fake home, not the real one
    assert activity.startswith(fake_home), (
        f"_resolve_activity_db() returned {activity!r} which is NOT under fake_home "
        f"{fake_home!r} — the real ~/.cub may have been touched"
    )


# ---------------------------------------------------------------------------
# CLI: activity-config get/set
# ---------------------------------------------------------------------------

def test_cli_activity_config_get_default(tmp_path):
    db = str(tmp_path / "act.db")
    rc, out = _activity_run(["activity-config", "--db", db], env_db=db)
    assert rc == 0
    data = json.loads(out)
    # See test_get_capture_level_defaults_to_metadata_not_rich — unset must not mean maximum capture.
    assert data["capture_level"] == "metadata"


def test_cli_activity_config_set_valid(tmp_path):
    db = str(tmp_path / "act.db")
    rc, out = _activity_run(["activity-config", "--db", db, "--set", "off"], env_db=db)
    assert rc == 0
    data = json.loads(out)
    assert data["capture_level"] == "off"

    rc2, out2 = _activity_run(["activity-config", "--db", db], env_db=db)
    assert rc2 == 0
    assert json.loads(out2)["capture_level"] == "off"


def test_cli_activity_config_set_invalid_rc1(tmp_path):
    db = str(tmp_path / "act.db")
    rc, out = _activity_run(["activity-config", "--db", db, "--set", "verbose"], env_db=db)
    assert rc == 1


def test_cli_activity_config_set_all_levels(tmp_path):
    db = str(tmp_path / "act.db")
    for level in ("off", "metadata", "rich"):
        rc, out = _activity_run(["activity-config", "--db", db, "--set", level], env_db=db)
        assert rc == 0
        assert json.loads(out)["capture_level"] == level


# ---------------------------------------------------------------------------
# CLI: activity-add — capture level off
# ---------------------------------------------------------------------------

def test_cli_activity_add_level_off_stores_nothing(tmp_path):
    db = str(tmp_path / "act.db")
    # Set level to off
    _activity_run(["activity-config", "--db", db, "--set", "off"], env_db=db)

    rc, out = _activity_run([
        "activity-add", "--db", db,
        "--event-type", "task_done",
        "--content", "secret stuff sk-abc123XYZabcdefghijklmnopqrstuvwxyz",
        "--summary", "some summary",
    ], env_db=db)
    assert rc == 0
    data = json.loads(out)
    assert data["captured"] is False
    assert data["reason"] == "capture off"

    # DB should have no events
    s = Store(db)
    rows = s.list_activity_events()
    assert rows == []


# ---------------------------------------------------------------------------
# CLI: activity-add — capture level metadata
# ---------------------------------------------------------------------------

def test_cli_activity_add_level_metadata_strips_content(tmp_path):
    db = str(tmp_path / "act.db")
    _activity_run(["activity-config", "--db", db, "--set", "metadata"], env_db=db)

    rc, out = _activity_run([
        "activity-add", "--db", db,
        "--event-type", "task_done",
        "--project", "/proj/x",
        "--content", "sensitive content here",
        "--summary", "sensitive summary",
        "--outcome", "pass",
    ], env_db=db)
    assert rc == 0
    data = json.loads(out)
    assert data["captured"] is True
    assert data["level"] == "metadata"

    s = Store(db)
    rows = s.list_activity_events()
    assert len(rows) == 1
    assert rows[0]["content"] is None
    assert rows[0]["summary"] is None
    assert rows[0]["outcome"] == "pass"   # non-content fields stored


# ---------------------------------------------------------------------------
# CLI: activity-add — capture level rich (default)
# ---------------------------------------------------------------------------

def test_cli_activity_add_level_rich_stores_and_redacts(tmp_path):
    db = str(tmp_path / "act.db")
    # Rich is no longer the default, so ask for it explicitly. This test is about what the RICH tier
    # does (store content, redact secrets), not about which tier you get when you choose nothing.
    _activity_run(["activity-config", "--db", db, "--set", "rich"], env_db=db)

    secret = "sk-abc123XYZabcdefghijklmnopqrstuvwxyz1234"
    rc, out = _activity_run([
        "activity-add", "--db", db,
        "--event-type", "task_done",
        "--project", "/proj/x",
        "--content", f"used API key {secret} to call the API",
        "--summary", f"called API with {secret}",
    ], env_db=db)
    assert rc == 0
    data = json.loads(out)
    assert data["captured"] is True
    assert data["level"] == "rich"

    s = Store(db)
    rows = s.list_activity_events()
    assert len(rows) == 1
    r = rows[0]
    # Secret must be redacted in both fields
    assert secret not in (r["content"] or "")
    assert "[REDACTED]" in (r["content"] or "")
    assert secret not in (r["summary"] or "")
    assert "[REDACTED]" in (r["summary"] or "")


def test_cli_activity_add_rich_normal_prose_not_redacted(tmp_path):
    db = str(tmp_path / "act.db")
    # Explicit: this asserts that the RICH tier does not over-redact ordinary prose.
    _activity_run(["activity-config", "--db", db, "--set", "rich"], env_db=db)
    prose = "The quick brown fox jumps over the lazy dog"

    rc, out = _activity_run([
        "activity-add", "--db", db,
        "--event-type", "note",
        "--content", prose,
        "--summary", "fox story",
    ], env_db=db)
    assert rc == 0
    s = Store(db)
    rows = s.list_activity_events()
    assert rows[0]["content"] == prose


# ---------------------------------------------------------------------------
# CLI: activity-add — env var DB override (do not write to real ~/.cub)
# ---------------------------------------------------------------------------

def test_cli_activity_add_uses_env_db(tmp_path, monkeypatch):
    """When CUB_ACTIVITY_DB is set, activity commands go there, not ~/.cub.

    HOME is also redirected to tmp_path so that even the directory-creation
    path in _resolve_activity_db() cannot touch the real ~/.cub.
    The real ~/.cub/activity.db must not exist or be modified by this test.
    """
    # Snapshot real ~/.cub/activity.db state BEFORE changing HOME.
    # os.path.expanduser("~") reads the CURRENT HOME env var, so we must
    # capture the real home first, before monkeypatching.
    real_home = os.environ.get("HOME", os.path.expanduser("~"))
    real_activity_db = os.path.join(real_home, ".cub", "activity.db")
    real_existed_before = os.path.exists(real_activity_db)
    real_mtime_before = os.path.getmtime(real_activity_db) if real_existed_before else None

    fake_home = str(tmp_path / "fake_home")
    monkeypatch.setenv("HOME", fake_home)
    monkeypatch.setenv("USERPROFILE", fake_home)  # Windows compat; harmless on macOS/Linux

    db = str(tmp_path / "env_act.db")

    rc, out = _activity_run([
        "activity-add",
        "--event-type", "test_event",
        "--project", "/proj/env",
    ], env_db=db)
    assert rc == 0
    data = json.loads(out)
    assert data["captured"] is True

    # DB should exist at the tmp path and contain the row
    assert os.path.exists(db)
    s = Store(db)
    rows = s.list_activity_events(project="/proj/env")
    assert len(rows) == 1

    # Real ~/.cub/activity.db must not have been created or modified.
    real_existed_after = os.path.exists(real_activity_db)
    if real_existed_before:
        # It existed before — mtime must be unchanged
        real_mtime_after = os.path.getmtime(real_activity_db)
        assert real_mtime_after == real_mtime_before, (
            f"Real ~/.cub/activity.db was modified during the test "
            f"(mtime {real_mtime_before} → {real_mtime_after})"
        )
    else:
        # It did not exist before — it must still not exist
        assert not real_existed_after, (
            "Real ~/.cub/activity.db was CREATED by the test — "
            "privacy isolation is broken"
        )


# ---------------------------------------------------------------------------
# CLI: activity-list filters
# ---------------------------------------------------------------------------

def test_cli_activity_list_basic(tmp_path):
    db = str(tmp_path / "act.db")
    for i in range(3):
        _activity_run([
            "activity-add", "--db", db,
            "--event-type", "task",
            "--project", "/proj/x",
            "--id", f"evt-{i}",
        ], env_db=db)

    rc, out = _activity_run(["activity-list", "--db", db], env_db=db)
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 3


def test_cli_activity_list_event_type_filter(tmp_path):
    db = str(tmp_path / "act.db")
    _activity_run(["activity-add", "--db", db, "--event-type", "start"], env_db=db)
    _activity_run(["activity-add", "--db", db, "--event-type", "stop"], env_db=db)

    rc, out = _activity_run(["activity-list", "--db", db, "--event-type", "start"], env_db=db)
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1
    assert rows[0]["event_type"] == "start"


def test_cli_activity_list_project_filter(tmp_path):
    db = str(tmp_path / "act.db")
    _activity_run(["activity-add", "--db", db, "--event-type", "t", "--project", "/proj/A"], env_db=db)
    _activity_run(["activity-add", "--db", db, "--event-type", "t", "--project", "/proj/B"], env_db=db)

    rc, out = _activity_run(["activity-list", "--db", db, "--project", "/proj/A"], env_db=db)
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1
    assert rows[0]["project"] == "/proj/A"


def test_cli_activity_list_limit(tmp_path):
    db = str(tmp_path / "act.db")
    for i in range(5):
        _activity_run(["activity-add", "--db", db, "--event-type", "t"], env_db=db)

    rc, out = _activity_run(["activity-list", "--db", db, "--limit", "2"], env_db=db)
    assert rc == 0
    assert len(json.loads(out)) == 2


# ---------------------------------------------------------------------------
# Capture-level interaction: switching levels mid-stream
# ---------------------------------------------------------------------------

def test_capture_level_switching(tmp_path):
    """Changing capture level only affects future events, not past ones."""
    db = str(tmp_path / "act.db")
    # Rich must be requested now that it is not the default; the point of this test is that a LATER
    # switch does not rewrite EARLIER events.
    _activity_run(["activity-config", "--db", db, "--set", "rich"], env_db=db)
    _activity_run([
        "activity-add", "--db", db,
        "--event-type", "t", "--id", "rich-evt",
        "--content", "hello world",
    ], env_db=db)

    # Switch to off
    _activity_run(["activity-config", "--db", db, "--set", "off"], env_db=db)
    rc, out = _activity_run([
        "activity-add", "--db", db,
        "--event-type", "t", "--id", "off-evt",
        "--content", "this should not be stored",
    ], env_db=db)
    data = json.loads(out)
    assert data["captured"] is False

    s = Store(db)
    rows = s.list_activity_events()
    assert len(rows) == 1  # only the rich event
    assert rows[0]["id"] == "rich-evt"
    assert rows[0]["content"] == "hello world"
