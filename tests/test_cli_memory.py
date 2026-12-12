"""Tests for the memory_notes store (migration v13 + Store memory methods)."""
import json
import sqlite3
import time

import pytest

from overseer.store import Store
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_store(tmp_path) -> Store:
    return Store(str(tmp_path / "o.db"))


# ---------------------------------------------------------------------------
# Migration v13: table + columns
# ---------------------------------------------------------------------------

def test_v13_table_and_columns(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(memory_notes)")}
    conn.close()
    expected = {"id", "project", "kind", "title", "content", "source", "status", "used_count", "created_at"}
    assert expected <= cols


# ---------------------------------------------------------------------------
# add_memory / list_memory round-trip
# ---------------------------------------------------------------------------

def test_add_and_list_roundtrip(tmp_path):
    s = make_store(tmp_path)
    row, created = s.add_memory("/proj/a", "insight", "My Title", "Some content", source="test")
    assert created is True
    assert row["id"] is not None
    assert row["project"] == "/proj/a"
    assert row["kind"] == "insight"
    assert row["title"] == "My Title"
    assert row["content"] == "Some content"
    assert row["source"] == "test"
    assert row["status"] == "active"
    assert row["used_count"] == 0
    assert row["created_at"] > 0

    notes = s.list_memory("/proj/a")
    assert len(notes) == 1
    assert notes[0]["id"] == row["id"]


# ---------------------------------------------------------------------------
# Dedup: same (project, kind, title) → single row; second call returns existing
# ---------------------------------------------------------------------------

def test_dedup_same_project_kind_title(tmp_path):
    s = make_store(tmp_path)
    row1, created1 = s.add_memory("/proj/a", "insight", "Shared Title", "Content A")
    row2, created2 = s.add_memory("/proj/a", "insight", "Shared Title", "Content B")

    assert created1 is True
    assert created2 is False
    assert row1["id"] == row2["id"]  # same row returned
    assert row2["content"] == "Content A"  # original content unchanged

    notes = s.list_memory("/proj/a")
    assert len(notes) == 1


def test_dedup_different_kind_allowed(tmp_path):
    s = make_store(tmp_path)
    _, c1 = s.add_memory("/proj/a", "insight", "T", "C1")
    _, c2 = s.add_memory("/proj/a", "decision", "T", "C2")
    assert c1 is True
    assert c2 is True
    assert len(s.list_memory("/proj/a")) == 2


def test_dedup_different_title_allowed(tmp_path):
    s = make_store(tmp_path)
    _, c1 = s.add_memory("/proj/a", "insight", "Title A", "C")
    _, c2 = s.add_memory("/proj/a", "insight", "Title B", "C")
    assert c1 is True and c2 is True
    assert len(s.list_memory("/proj/a")) == 2


# ---------------------------------------------------------------------------
# Kind filter
# ---------------------------------------------------------------------------

def test_kind_filter(tmp_path):
    s = make_store(tmp_path)
    s.add_memory("/proj/a", "insight", "I1", "c")
    s.add_memory("/proj/a", "decision", "D1", "c")
    s.add_memory("/proj/a", "insight", "I2", "c")

    insights = s.list_memory("/proj/a", kind="insight")
    assert len(insights) == 2
    assert all(n["kind"] == "insight" for n in insights)

    decisions = s.list_memory("/proj/a", kind="decision")
    assert len(decisions) == 1
    assert decisions[0]["kind"] == "decision"


# ---------------------------------------------------------------------------
# Query ranking: matching note ranks above newer non-matching note
# ---------------------------------------------------------------------------

def test_query_ranking(tmp_path):
    s = make_store(tmp_path)
    # Insert older note that matches the query
    row_old, _ = s.add_memory("/proj/a", "insight", "Python tips", "python list comprehension is fast")
    time.sleep(0.02)
    # Insert newer note that does NOT match
    row_new, _ = s.add_memory("/proj/a", "insight", "Database notes", "sqlite is embedded")

    # Without query: newer first
    notes_no_q = s.list_memory("/proj/a")
    assert notes_no_q[0]["id"] == row_new["id"]

    # With query matching the older note: older (matching) should rank first
    notes_q = s.list_memory("/proj/a", query="python comprehension")
    assert notes_q[0]["id"] == row_old["id"]


# ---------------------------------------------------------------------------
# Limit cap
# ---------------------------------------------------------------------------

def test_limit_cap(tmp_path):
    s = make_store(tmp_path)
    for i in range(5):
        s.add_memory("/proj/a", "insight", f"Note {i}", f"content {i}")
    assert len(s.list_memory("/proj/a")) == 5
    assert len(s.list_memory("/proj/a", limit=3)) == 3
    assert len(s.list_memory("/proj/a", limit=1)) == 1


# ---------------------------------------------------------------------------
# retire_memory: excludes from list; include_retired shows it
# ---------------------------------------------------------------------------

def test_retire_excludes_from_list(tmp_path):
    s = make_store(tmp_path)
    row, _ = s.add_memory("/proj/a", "insight", "To retire", "content")
    note_id = row["id"]

    found = s.retire_memory(note_id)
    assert found is True

    active = s.list_memory("/proj/a")
    assert all(n["id"] != note_id for n in active)

    all_notes = s.list_memory("/proj/a", include_retired=True)
    retired = [n for n in all_notes if n["id"] == note_id]
    assert len(retired) == 1
    assert retired[0]["status"] == "retired"


def test_retire_missing_returns_false(tmp_path):
    s = make_store(tmp_path)
    assert s.retire_memory("nonexistent-id") is False


# ---------------------------------------------------------------------------
# bump_memory_used
# ---------------------------------------------------------------------------

def test_bump_memory_used(tmp_path):
    s = make_store(tmp_path)
    row, _ = s.add_memory("/proj/a", "insight", "T", "C")
    note_id = row["id"]

    s.bump_memory_used(note_id)
    s.bump_memory_used(note_id)

    notes = s.list_memory("/proj/a")
    assert notes[0]["used_count"] == 2


# ---------------------------------------------------------------------------
# Project scoping: A's notes NEVER returned for project B
# ---------------------------------------------------------------------------

def test_project_scoping(tmp_path):
    s = make_store(tmp_path)
    s.add_memory("/proj/A", "insight", "Note for A", "content a")
    s.add_memory("/proj/A", "decision", "Decision for A", "content a2")

    b_notes = s.list_memory("/proj/B")
    assert b_notes == []

    a_notes = s.list_memory("/proj/A")
    assert len(a_notes) == 2
    assert all(n["project"] == "/proj/A" for n in a_notes)


def test_project_scoping_with_kind_filter(tmp_path):
    s = make_store(tmp_path)
    s.add_memory("/proj/A", "insight", "A insight", "ca")
    s.add_memory("/proj/B", "insight", "B insight", "cb")

    a_insights = s.list_memory("/proj/A", kind="insight")
    assert len(a_insights) == 1
    assert a_insights[0]["project"] == "/proj/A"

    b_insights = s.list_memory("/proj/B", kind="insight")
    assert len(b_insights) == 1
    assert b_insights[0]["project"] == "/proj/B"


# ---------------------------------------------------------------------------
# Null-safety: empty query → recency order; no notes → []
# ---------------------------------------------------------------------------

def test_empty_query_falls_back_to_recency(tmp_path):
    s = make_store(tmp_path)
    s.add_memory("/proj/a", "insight", "First", "older")
    time.sleep(0.02)
    row2, _ = s.add_memory("/proj/a", "insight", "Second", "newer")

    notes = s.list_memory("/proj/a", query="")
    # empty string query → recency (newest first)
    # empty query_tokens → score=0 for all → falls back to created_at DESC
    assert notes[0]["id"] == row2["id"]


def test_no_notes_returns_empty(tmp_path):
    s = make_store(tmp_path)
    assert s.list_memory("/proj/empty") == []


# ---------------------------------------------------------------------------
# CLI-level tests (invoke CLI, not the store directly)
# ---------------------------------------------------------------------------

def test_cli_memory_add_valid_kind(tmp_path):
    """memory-add with a valid kind → rc=0; output contains stored row."""
    db = str(tmp_path / "o.db")
    rc, out = _run([
        "memory-add",
        "--db", db,
        "--project", "/proj/x",
        "--kind", "decision",
        "--title", "Use SQLite",
        "--content", "We chose SQLite for simplicity",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["created"] is True
    row = data["row"]
    assert row["kind"] == "decision"
    assert row["title"] == "Use SQLite"
    assert row["project"] == "/proj/x"
    assert row["status"] == "active"


def test_cli_memory_add_invalid_kind_rc1(tmp_path):
    """memory-add with an invalid kind → rc=1 (CLI rejects it)."""
    db = str(tmp_path / "o.db")
    rc, out = _run([
        "memory-add",
        "--db", db,
        "--project", "/proj/x",
        "--kind", "badkind",
        "--title", "Irrelevant",
        "--content", "Should not be stored",
    ])
    assert rc == 1


def test_cli_memory_list_returns_ranked_results(tmp_path):
    """memory-list with a query returns matching notes ranked first; limit caps count."""
    db = str(tmp_path / "o.db")

    # Add an older note that matches the query
    _run([
        "memory-add", "--db", db,
        "--project", "/proj/x",
        "--kind", "solution",
        "--title", "Python trick",
        "--content", "python list comprehension is fast",
    ])
    time.sleep(0.02)

    # Add a newer note that does NOT match the query
    _run([
        "memory-add", "--db", db,
        "--project", "/proj/x",
        "--kind", "convention",
        "--title", "Database notes",
        "--content", "sqlite is embedded",
    ])

    # Without query: newer first (recency order), both returned
    rc, out = _run(["memory-list", "--db", db, "--project", "/proj/x"])
    assert rc == 0
    notes = json.loads(out)
    assert len(notes) == 2
    assert notes[0]["title"] == "Database notes"  # newer first

    # With query: matching older note should rank first
    rc, out = _run(["memory-list", "--db", db, "--project", "/proj/x", "--query", "python comprehension"])
    assert rc == 0
    notes_q = json.loads(out)
    assert notes_q[0]["title"] == "Python trick"

    # Limit caps results
    rc, out = _run(["memory-list", "--db", db, "--project", "/proj/x", "--limit", "1"])
    assert rc == 0
    assert len(json.loads(out)) == 1


def test_cli_memory_retire_nonexistent_rc1(tmp_path):
    """memory-retire with a nonexistent id → rc=1."""
    db = str(tmp_path / "o.db")
    # Ensure DB is initialized by running a harmless list
    _run(["memory-list", "--db", db, "--project", "/proj/x"])

    rc, out = _run(["memory-retire", "--db", db, "--id", "nonexistent-id-xyz"])
    assert rc == 1


def test_cli_memory_retire_real_id_rc0_and_excluded_from_list(tmp_path):
    """memory-retire with a real id → rc=0; subsequent memory-list excludes it."""
    db = str(tmp_path / "o.db")

    # Insert a memory via the CLI
    rc_add, out_add = _run([
        "memory-add", "--db", db,
        "--project", "/proj/y",
        "--kind", "risk",
        "--title", "Known risk",
        "--content", "Risk content",
    ])
    assert rc_add == 0
    note_id = json.loads(out_add)["row"]["id"]

    # Retire it
    rc, out = _run(["memory-retire", "--db", db, "--id", note_id])
    assert rc == 0
    data = json.loads(out)
    assert data["retired"] is True
    assert data["id"] == note_id

    # Verify it no longer appears in the list
    rc_list, out_list = _run(["memory-list", "--db", db, "--project", "/proj/y"])
    assert rc_list == 0
    notes = json.loads(out_list)
    assert all(n["id"] != note_id for n in notes)
