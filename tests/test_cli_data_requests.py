"""Tests for data_requests store (migration v16), portfolio paused_awaiting_data,
briefing surface for open data requests, and CLI round-trip.

Key property tested: a paused_awaiting_data job has its OWN state, is NOT ready
(never dispatched), is NOT terminal, and — crucially — does NOT cascade its
dependents to 'blocked'; dependents stay 'waiting', and independent siblings
are still 'ready'.
"""
import io
import json
import contextlib
import sqlite3
import uuid

import pytest
from overseer.store import Store
from overseer import cli


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _store(tmp_path):
    return Store(str(tmp_path / "o.db"))


def _make_job(store, job_id, batch_id=None, deps=None, status="pending"):
    store.create_job(
        job_id, "b.yaml", f"goal-{job_id}", "/wt", "br", "sha", 5,
        batch_id=batch_id, deps=deps, status="running",
    )
    if status != "running":
        store.update_job_status(job_id, status)


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


# ---------------------------------------------------------------------------
# AC1a: migration v16 creates data_requests table with correct columns
# ---------------------------------------------------------------------------

def test_v16_data_requests_table_present(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(data_requests)")}
    conn.close()
    expected = {"id", "job_id", "program_id", "source", "query", "reason", "status", "created_at"}
    assert expected <= cols, f"Missing columns: {expected - cols}"


def test_v16_schema_migration_recorded(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    conn.close()
    assert 16 in versions, "Migration v16 not recorded in schema_migrations"


# ---------------------------------------------------------------------------
# AC1b: store data_request round-trip
# ---------------------------------------------------------------------------

def test_add_and_list_data_request(tmp_path):
    s = _store(tmp_path)
    req_id = str(uuid.uuid4())
    s.add_data_request(req_id, "job-1", None, "Crunchbase", "startup funding rounds", "need funding data")
    rows = s.list_data_requests()
    assert len(rows) == 1
    r = rows[0]
    assert r["id"] == req_id
    assert r["job_id"] == "job-1"
    assert r["source"] == "Crunchbase"
    assert r["query"] == "startup funding rounds"
    assert r["reason"] == "need funding data"
    assert r["status"] == "open"
    assert r["program_id"] is None


def test_add_data_request_with_program_id(tmp_path):
    s = _store(tmp_path)
    req_id = str(uuid.uuid4())
    s.add_data_request(req_id, "job-2", "prog-A", "Bloomberg", "market data", "pricing required")
    rows = s.list_data_requests()
    assert len(rows) == 1
    assert rows[0]["program_id"] == "prog-A"


def test_list_data_requests_filter_by_status(tmp_path):
    s = _store(tmp_path)
    id_open = str(uuid.uuid4())
    id_resolved = str(uuid.uuid4())
    s.add_data_request(id_open, "job-1", None, "A", "q1", "r1")
    s.add_data_request(id_resolved, "job-2", None, "B", "q2", "r2")
    s.resolve_data_request(id_resolved)

    open_rows = s.list_data_requests(status="open")
    assert len(open_rows) == 1
    assert open_rows[0]["id"] == id_open

    resolved_rows = s.list_data_requests(status="resolved")
    assert len(resolved_rows) == 1
    assert resolved_rows[0]["id"] == id_resolved

    all_rows = s.list_data_requests()
    assert len(all_rows) == 2


def test_list_data_requests_filter_by_program_id(tmp_path):
    s = _store(tmp_path)
    s.add_data_request(str(uuid.uuid4()), "j1", "prog-A", "X", "q", "r")
    s.add_data_request(str(uuid.uuid4()), "j2", "prog-B", "Y", "q", "r")
    s.add_data_request(str(uuid.uuid4()), "j3", None, "Z", "q", "r")

    rows_a = s.list_data_requests(program_id="prog-A")
    assert len(rows_a) == 1
    assert rows_a[0]["job_id"] == "j1"


def test_resolve_data_request(tmp_path):
    s = _store(tmp_path)
    req_id = str(uuid.uuid4())
    s.add_data_request(req_id, "job-X", None, "S3", "file", "need logs")
    assert s.resolve_data_request(req_id) is True
    rows = s.list_data_requests(status="resolved")
    assert len(rows) == 1
    assert rows[0]["id"] == req_id

    # open list is now empty
    assert s.list_data_requests(status="open") == []


def test_resolve_nonexistent_returns_false(tmp_path):
    s = _store(tmp_path)
    assert s.resolve_data_request("no-such-id") is False


# ---------------------------------------------------------------------------
# AC2: portfolio — paused_awaiting_data state and branch-scoped isolation
# ---------------------------------------------------------------------------

def test_paused_job_state_is_paused_awaiting_data(tmp_path):
    """A job with status paused_awaiting_data → state paused_awaiting_data."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="paused_awaiting_data")
    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["A"] == "paused_awaiting_data"


def test_paused_job_not_in_ready_jobs(tmp_path):
    """A paused_awaiting_data job must never appear in ready_jobs."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="paused_awaiting_data")
    ready = s.ready_jobs("b")
    assert "A" not in ready


def test_paused_job_not_terminal(tmp_path):
    """paused_awaiting_data is not a terminal state (like passed/escalated)."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="paused_awaiting_data")
    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    # Terminal states are "passed" and "escalated"
    assert by_id["A"] not in ("passed", "escalated")
    assert by_id["A"] == "paused_awaiting_data"


def test_paused_dep_dependents_stay_waiting_not_blocked(tmp_path):
    """BRANCH-SCOPED KEY TEST: a paused_awaiting_data dep does NOT cascade
    its dependents to 'blocked'. Dependents stay 'waiting'."""
    s = _store(tmp_path)
    # A is paused_awaiting_data
    _make_job(s, "A", batch_id="b", deps=[], status="paused_awaiting_data")
    # B depends on A — should stay waiting, NOT blocked
    _make_job(s, "B", batch_id="b", deps=["A"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["A"] == "paused_awaiting_data"
    assert by_id["B"] == "waiting", (
        f"B should be 'waiting' (not 'blocked') when its dep is paused; got {by_id['B']!r}"
    )


def test_independent_sibling_still_ready_when_branch_paused(tmp_path):
    """BRANCH-SCOPED KEY TEST: DAG with A (no deps), B (dep A), C (no deps).
    A is paused_awaiting_data. B stays waiting. C (independent sibling) is ready."""
    s = _store(tmp_path)
    # A is the paused branch
    _make_job(s, "A", batch_id="b", deps=[], status="paused_awaiting_data")
    # B depends on A — stays waiting
    _make_job(s, "B", batch_id="b", deps=["A"], status="pending")
    # C is an independent sibling — should be ready
    _make_job(s, "C", batch_id="b", deps=[], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}

    assert by_id["A"] == "paused_awaiting_data"
    assert by_id["B"] == "waiting", (
        f"B should be 'waiting'; got {by_id['B']!r}"
    )
    assert by_id["C"] == "ready", (
        f"C (independent sibling) should be 'ready'; got {by_id['C']!r}"
    )
    # C must be in ready_jobs
    ready = s.ready_jobs("b")
    assert "C" in ready
    assert "A" not in ready
    assert "B" not in ready


def test_paused_vs_escalated_cascade_contrast(tmp_path):
    """Contrast test: escalated dep → B 'blocked'; paused dep → B 'waiting'.
    This is the critical behavioral difference."""
    s = _store(tmp_path)

    # Escalated dep: B should be blocked
    _make_job(s, "A_esc", batch_id="b", deps=[], status="escalated")
    _make_job(s, "B_esc", batch_id="b", deps=["A_esc"], status="pending")

    # Paused dep: D should be waiting (not blocked)
    _make_job(s, "C_paused", batch_id="b", deps=[], status="paused_awaiting_data")
    _make_job(s, "D_dep", batch_id="b", deps=["C_paused"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}

    assert by_id["A_esc"] == "escalated"
    assert by_id["B_esc"] == "blocked"        # escalated dep → blocked (expected)
    assert by_id["C_paused"] == "paused_awaiting_data"
    assert by_id["D_dep"] == "waiting"         # paused dep → waiting (NOT blocked)


def test_paused_job_resuming_to_pending_becomes_ready(tmp_path):
    """After a job is set back to pending (resume path), it becomes ready
    if its deps are all passed."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="paused_awaiting_data")

    # Initially paused
    p = s.portfolio("b")
    assert {j["id"]: j["state"] for j in p["jobs"]}["A"] == "paused_awaiting_data"
    assert "A" not in s.ready_jobs("b")

    # Resume: set to pending
    s.update_job_status("A", "pending")
    p2 = s.portfolio("b")
    assert {j["id"]: j["state"] for j in p2["jobs"]}["A"] == "ready"
    assert "A" in s.ready_jobs("b")


# ---------------------------------------------------------------------------
# AC3: CLI subcommands
# ---------------------------------------------------------------------------

def test_cli_data_request_add(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)  # init schema
    req_id = str(uuid.uuid4())
    rc, out = _run([
        "data-request-add", "--db", db,
        "--id", req_id,
        "--job-id", "job-cli-1",
        "--source", "GitHub API",
        "--query", "repo commits",
        "--reason", "need commit history",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["id"] == req_id
    assert data["ok"] is True

    # Verify in store
    rows = Store(db).list_data_requests()
    assert len(rows) == 1
    assert rows[0]["source"] == "GitHub API"


def test_cli_data_request_add_with_program_id(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    req_id = str(uuid.uuid4())
    rc, out = _run([
        "data-request-add", "--db", db,
        "--id", req_id,
        "--job-id", "job-cli-2",
        "--program-id", "prog-x",
        "--source", "S3",
        "--query", "logs/*.gz",
        "--reason", "raw logs needed",
    ])
    assert rc == 0
    rows = Store(db).list_data_requests(program_id="prog-x")
    assert len(rows) == 1
    assert rows[0]["program_id"] == "prog-x"


def test_cli_data_request_list_all(tmp_path):
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_data_request("r1", "j1", None, "SrcA", "q1", "reason1")
    s.add_data_request("r2", "j2", None, "SrcB", "q2", "reason2")

    rc, out = _run(["data-request-list", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert isinstance(data, list)
    assert len(data) == 2
    ids = {d["id"] for d in data}
    assert ids == {"r1", "r2"}


def test_cli_data_request_list_filter_status(tmp_path):
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_data_request("r1", "j1", None, "A", "q", "r")
    s.add_data_request("r2", "j2", None, "B", "q", "r")
    s.resolve_data_request("r2")

    rc, out = _run(["data-request-list", "--db", db, "--status", "open"])
    assert rc == 0
    data = json.loads(out)
    assert len(data) == 1
    assert data[0]["id"] == "r1"


def test_cli_data_request_list_filter_program_id(tmp_path):
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_data_request("r1", "j1", "prog-A", "A", "q", "r")
    s.add_data_request("r2", "j2", "prog-B", "B", "q", "r")

    rc, out = _run(["data-request-list", "--db", db, "--program-id", "prog-A"])
    assert rc == 0
    data = json.loads(out)
    assert len(data) == 1
    assert data[0]["id"] == "r1"


def test_cli_data_request_resolve(tmp_path):
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_data_request("r1", "j1", None, "X", "q", "r")

    rc, out = _run(["data-request-resolve", "--db", db, "--id", "r1"])
    assert rc == 0
    data = json.loads(out)
    assert data["id"] == "r1"
    assert data["resolved"] is True

    rows = Store(db).list_data_requests(status="resolved")
    assert len(rows) == 1


def test_cli_data_request_resolve_not_found(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)

    buf_err = io.StringIO()
    with contextlib.redirect_stderr(buf_err):
        rc, out = _run(["data-request-resolve", "--db", db, "--id", "no-such-id"])
    assert rc == 1


# ---------------------------------------------------------------------------
# AC4: briefing surface — open data_requests appear in needs_you
# ---------------------------------------------------------------------------

def test_briefing_open_data_requests_surface(tmp_path):
    """Open data requests → needs_you includes kind='data_request'."""
    db = str(tmp_path / "b.db")
    s = Store(db)
    s.add_data_request("r1", "job-1", None, "Crunchbase", "funding rounds", "need it")
    s.add_data_request("r2", "job-2", None, "Bloomberg", "market prices", "need it")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "data_request" in kinds, f"data_request missing from needs_you; got {kinds}"

    dr = next(i for i in data["needs_you"] if i["kind"] == "data_request")
    assert dr["count"] == 2
    # Summary should name the sources
    assert "Bloomberg" in dr["summary"] or "Crunchbase" in dr["summary"]


def test_briefing_resolved_data_requests_not_surfaced(tmp_path):
    """Resolved data requests must NOT appear in needs_you."""
    db = str(tmp_path / "b.db")
    s = Store(db)
    s.add_data_request("r1", "job-1", None, "Crunchbase", "q", "r")
    s.resolve_data_request("r1")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "data_request" not in kinds, (
        "Resolved data requests must not appear in needs_you"
    )


def test_briefing_no_data_requests_no_entry(tmp_path):
    """When there are no open data requests, data_request kind is absent from needs_you."""
    db = str(tmp_path / "b.db")
    Store(db)  # empty DB

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "data_request" not in kinds


# ---------------------------------------------------------------------------
# Portfolio counts include paused_awaiting_data
# ---------------------------------------------------------------------------

def test_portfolio_counts_include_paused(tmp_path):
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="paused_awaiting_data")
    _make_job(s, "B", batch_id="b", deps=[], status="passed")
    _make_job(s, "C", batch_id="b", deps=["B"], status="pending")

    p = s.portfolio("b")
    assert p["counts"].get("paused_awaiting_data") == 1
    assert p["counts"].get("passed") == 1
    assert p["counts"].get("ready") == 1
