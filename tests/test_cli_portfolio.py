"""Tests for deps column (migration v12) and portfolio/ready_jobs graph computation.

Also contains CLI tests for the portfolio-status and portfolio-next subcommands.
"""
import io
import contextlib
import json
import sqlite3

import pytest
from overseer.store import Store
from overseer import cli


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _store(tmp_path):
    return Store(str(tmp_path / "o.db"))


def _make_job(store, job_id, batch_id=None, deps=None, status="running"):
    """Create a job (status starts as 'running') then optionally transition status."""
    store.create_job(
        job_id, "b.yaml", f"goal-{job_id}", "/wt", "br", "sha", 5,
        batch_id=batch_id, deps=deps,
    )
    if status != "running":
        store.update_job_status(job_id, status)


# ---------------------------------------------------------------------------
# Acceptance criterion 1: migration v12 adds deps column
# ---------------------------------------------------------------------------

def test_v12_deps_column_present(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
    assert "deps" in cols


# ---------------------------------------------------------------------------
# Acceptance criterion 2: create_job / get_job deps round-trip
# ---------------------------------------------------------------------------

def test_deps_round_trip_list(tmp_path):
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5, deps=["a", "b"])
    job = s.get_job("j1")
    assert job["deps"] == ["a", "b"]


def test_deps_default_none_returns_empty_list(tmp_path):
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    job = s.get_job("j1")
    assert job["deps"] == []


def test_deps_explicit_empty_list(tmp_path):
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5, deps=[])
    job = s.get_job("j1")
    assert job["deps"] == []


def test_list_jobs_includes_deps_as_list(tmp_path):
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5, deps=["x"])
    s.create_job("j2", "b.yaml", "g", "/wt", "br", "sha", 5)
    jobs = {j["job_id"]: j for j in s.list_jobs()}
    assert jobs["j1"]["deps"] == ["x"]
    assert jobs["j2"]["deps"] == []


# ---------------------------------------------------------------------------
# Acceptance criterion 3: cub job-create --deps
# ---------------------------------------------------------------------------

def _brief(tmp_path):
    p = tmp_path / "b.yaml"
    r = tmp_path / "repo"
    r.mkdir(exist_ok=True)
    import subprocess
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t.t")
    g("config", "user.name", "t")
    (r / "s.txt").write_text("s")
    g("add", "-A")
    g("commit", "-q", "-m", "seed")
    p.write_text(f"goal: G\ncheck_command: 'true'\ntarget_dir: {r}\nmax_iterations: 3\n")
    return str(p)


def _run(args):
    import io, contextlib
    from overseer import cli
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def test_job_create_with_deps(tmp_path):
    db = str(tmp_path / "o.db")
    brief = _brief(tmp_path)
    rc, out = _run([
        "job-create", "--db", db, "--job-id", "jdeps",
        "--brief", brief, "--batch-id", "b1",
        "--deps", '["a","b"]',
    ])
    assert rc == 0
    s = Store(db)
    job = s.get_job("jdeps")
    assert job["deps"] == ["a", "b"]
    assert job["batch_id"] == "b1"


def test_job_create_without_deps_still_works(tmp_path):
    db = str(tmp_path / "o.db")
    brief = _brief(tmp_path)
    rc, out = _run([
        "job-create", "--db", db, "--job-id", "jnodeps",
        "--brief", brief,
    ])
    assert rc == 0
    s = Store(db)
    job = s.get_job("jnodeps")
    assert job["deps"] == []


# ---------------------------------------------------------------------------
# Acceptance criterion 4 & 5: portfolio() and ready_jobs()
# DAG: A→{B,C}→D  (B=[A], C=[A], D=[B,C])
# ---------------------------------------------------------------------------

def test_dag_a_ready_first(tmp_path):
    """Initial state: all pending. A has no deps → ready; B,C,D wait."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="pending")
    _make_job(s, "B", batch_id="b", deps=["A"], status="pending")
    _make_job(s, "C", batch_id="b", deps=["A"], status="pending")
    _make_job(s, "D", batch_id="b", deps=["B", "C"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["A"] == "ready"
    assert by_id["B"] == "waiting"
    assert by_id["C"] == "waiting"
    assert by_id["D"] == "waiting"
    assert s.ready_jobs("b") == ["A"]


def test_dag_a_passed_bc_ready_d_waiting(tmp_path):
    """A passes → B and C become ready; D still waiting (B,C not yet done)."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="passed")
    _make_job(s, "B", batch_id="b", deps=["A"], status="pending")
    _make_job(s, "C", batch_id="b", deps=["A"], status="pending")
    _make_job(s, "D", batch_id="b", deps=["B", "C"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["A"] == "passed"
    assert by_id["B"] == "ready"
    assert by_id["C"] == "ready"
    assert by_id["D"] == "waiting"
    ready = s.ready_jobs("b")
    assert set(ready) == {"B", "C"}


def test_dag_bc_passed_d_ready(tmp_path):
    """A, B, C all passed → D becomes ready."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="passed")
    _make_job(s, "B", batch_id="b", deps=["A"], status="passed")
    _make_job(s, "C", batch_id="b", deps=["A"], status="passed")
    _make_job(s, "D", batch_id="b", deps=["B", "C"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["D"] == "ready"
    assert s.ready_jobs("b") == ["D"]


def test_dag_c_escalated_d_blocked_b_unaffected(tmp_path):
    """A passed, C escalated → D blocked, B still ready (B only depends on A)."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="passed")
    _make_job(s, "B", batch_id="b", deps=["A"], status="pending")
    _make_job(s, "C", batch_id="b", deps=["A"], status="escalated")
    _make_job(s, "D", batch_id="b", deps=["B", "C"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["A"] == "passed"
    assert by_id["B"] == "ready"
    assert by_id["C"] == "escalated"
    assert by_id["D"] == "blocked"


# ---------------------------------------------------------------------------
# Acceptance criterion 4: transitive blocked — chain A→B→C, A escalated → B and C blocked
# ---------------------------------------------------------------------------

def test_transitive_blocked_chain(tmp_path):
    """Chain A→B→C: A escalated → B blocked (direct) and C blocked (transitive)."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="escalated")
    _make_job(s, "B", batch_id="b", deps=["A"], status="pending")
    _make_job(s, "C", batch_id="b", deps=["B"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["A"] == "escalated"
    assert by_id["B"] == "blocked"
    assert by_id["C"] == "blocked"


# ---------------------------------------------------------------------------
# Additional: counts dict is correct
# ---------------------------------------------------------------------------

def test_portfolio_counts(tmp_path):
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="passed")
    _make_job(s, "B", batch_id="b", deps=["A"], status="pending")
    _make_job(s, "C", batch_id="b", deps=["A"], status="pending")

    p = s.portfolio("b")
    assert p["counts"]["passed"] == 1
    assert p["counts"]["ready"] == 2


# ---------------------------------------------------------------------------
# Additional: running status maps to "running" state
# ---------------------------------------------------------------------------

def test_running_job_state(tmp_path):
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b", deps=[], status="running")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["A"] == "running"


# ---------------------------------------------------------------------------
# Additional: dep not in the batch → treated conservatively (waiting, not blocked)
# ---------------------------------------------------------------------------

def test_missing_dep_treated_as_unresolved_not_blocked(tmp_path):
    """A dep_id missing from the batch should not cascade to blocked.
    The job should remain 'waiting' since the dep's fate is unknown."""
    s = _store(tmp_path)
    # "external" is not in the batch
    _make_job(s, "B", batch_id="b", deps=["external"], status="pending")

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    # Conservative: can't know if external passed; B stays waiting
    assert by_id["B"] == "waiting"


# ---------------------------------------------------------------------------
# store.portfolio(None) — aggregate over all batches
# ---------------------------------------------------------------------------

def test_portfolio_none_aggregates_all_batches(tmp_path):
    """portfolio(None) returns all jobs across all batches."""
    s = _store(tmp_path)
    _make_job(s, "A", batch_id="b1", deps=[], status="passed")
    _make_job(s, "B", batch_id="b2", deps=[], status="pending")

    p = s.portfolio(None)
    ids = {j["id"] for j in p["jobs"]}
    assert ids == {"A", "B"}
    assert p["counts"].get("passed", 0) >= 1
    assert p["counts"].get("ready", 0) >= 1


def test_portfolio_none_empty(tmp_path):
    """portfolio(None) with no jobs → empty jobs, empty counts."""
    s = _store(tmp_path)
    p = s.portfolio(None)
    assert p["jobs"] == []
    assert p["counts"] == {}


# ---------------------------------------------------------------------------
# CLI: portfolio-status --batch-id --json
# ---------------------------------------------------------------------------

def _run_cli(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue()


def _make_dag(db_path):
    """Seed a A→{B,C}→D DAG with A passed, B/C/D pending."""
    s = Store(db_path)
    _make_job(s, "A", batch_id="b1", deps=[], status="passed")
    _make_job(s, "B", batch_id="b1", deps=["A"], status="pending")
    _make_job(s, "C", batch_id="b1", deps=["A"], status="pending")
    _make_job(s, "D", batch_id="b1", deps=["B", "C"], status="pending")
    return s


def test_cli_portfolio_status_batch_json(tmp_path):
    """portfolio-status --batch-id --json shows correct counts and per-job state."""
    db = str(tmp_path / "o.db")
    _make_dag(db)

    rc, out = _run_cli(["portfolio-status", "--db", db, "--batch-id", "b1", "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "jobs" in data
    assert "counts" in data

    by_id = {j["id"]: j["state"] for j in data["jobs"]}
    assert by_id["A"] == "passed"
    assert by_id["B"] == "ready"
    assert by_id["C"] == "ready"
    assert by_id["D"] == "waiting"

    counts = data["counts"]
    assert counts.get("passed") == 1
    assert counts.get("ready") == 2
    assert counts.get("waiting") == 1


def test_cli_portfolio_status_no_batch_id_aggregates(tmp_path):
    """portfolio-status without --batch-id aggregates all batches."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _make_job(s, "X", batch_id="bx", deps=[], status="passed")
    _make_job(s, "Y", batch_id="by", deps=[], status="pending")

    rc, out = _run_cli(["portfolio-status", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    ids = {j["id"] for j in data["jobs"]}
    assert ids == {"X", "Y"}
    counts = data["counts"]
    assert counts.get("passed", 0) == 1
    assert counts.get("ready", 0) == 1


def test_cli_portfolio_next_batch_id(tmp_path):
    """portfolio-next --batch-id returns exactly the ready set."""
    db = str(tmp_path / "o.db")
    _make_dag(db)

    rc, out = _run_cli(["portfolio-next", "--db", db, "--batch-id", "b1"])
    assert rc == 0
    data = json.loads(out)
    assert set(data["ready"]) == {"B", "C"}


def test_cli_portfolio_status_empty_batch(tmp_path):
    """portfolio-status on an empty batch → zero counts / empty jobs, no crash."""
    db = str(tmp_path / "o.db")
    Store(db)  # initialise DB only

    rc, out = _run_cli(["portfolio-status", "--db", db, "--batch-id", "nonexistent", "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["jobs"] == []
    assert data["counts"] == {}


def test_cli_portfolio_next_empty_batch(tmp_path):
    """portfolio-next on empty/nonexistent batch → empty ready list, no crash."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run_cli(["portfolio-next", "--db", db, "--batch-id", "empty"])
    assert rc == 0
    data = json.loads(out)
    assert data["ready"] == []


def test_cli_portfolio_status_text_mode(tmp_path):
    """portfolio-status without --json prints human-readable text mentioning states."""
    db = str(tmp_path / "o.db")
    _make_dag(db)

    rc, out = _run_cli(["portfolio-status", "--db", db, "--batch-id", "b1"])
    assert rc == 0
    # counts line present
    assert "counts:" in out
    # states appear in the output
    assert "passed" in out
    assert "ready" in out
    assert "waiting" in out
    # job ids appear
    assert "A" in out
    assert "B" in out


# ---------------------------------------------------------------------------
# New tests: create_job status param + regression for DAG scheduler
# ---------------------------------------------------------------------------

def test_create_job_default_status_is_running(tmp_path):
    """create_job with no status kwarg → status defaults to 'running'."""
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    job = s.get_job("j1")
    assert job["status"] == "running"


def test_create_job_status_pending(tmp_path):
    """create_job(status='pending') → status stored as 'pending'."""
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5, status="pending")
    job = s.get_job("j1")
    assert job["status"] == "pending"


def test_create_job_status_running_explicit(tmp_path):
    """create_job(status='running') → status stored as 'running' (explicit)."""
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5, status="running")
    job = s.get_job("j1")
    assert job["status"] == "running"


def test_cli_job_create_status_pending(tmp_path):
    """cub job-create --status pending → job stored with status='pending'."""
    db = str(tmp_path / "o.db")
    brief = _brief(tmp_path)
    rc, out = _run([
        "job-create", "--db", db, "--job-id", "jpending",
        "--brief", brief, "--status", "pending",
    ])
    assert rc == 0
    job = Store(db).get_job("jpending")
    assert job["status"] == "pending"


def test_cli_job_create_default_status_running(tmp_path):
    """cub job-create without --status → defaults to 'running' (backward-compat)."""
    db = str(tmp_path / "o.db")
    brief = _brief(tmp_path)
    rc, out = _run([
        "job-create", "--db", db, "--job-id", "jdefault",
        "--brief", brief,
    ])
    assert rc == 0
    job = Store(db).get_job("jdefault")
    assert job["status"] == "running"


def test_pending_job_with_satisfied_deps_appears_in_ready_jobs(tmp_path):
    """Regression: a job created with status='pending' whose deps are all passed
    must be returned by ready_jobs() and have state='ready' in portfolio().
    This is the live bug: create_job hardcoded 'running' so fresh jobs were
    never schedulable."""
    s = _store(tmp_path)
    # dep A is already passed
    s.create_job("A", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b", deps=[], status="pending")
    s.update_job_status("A", "passed")
    # B depends on A; created pending (intake flow)
    s.create_job("B", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b", deps=["A"], status="pending")

    ready = s.ready_jobs("b")
    assert "B" in ready, f"B should be ready (deps satisfied) but ready_jobs returned {ready}"

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["B"] == "ready"


def test_pending_job_no_deps_appears_in_ready_jobs(tmp_path):
    """A job created with status='pending' and no deps must be immediately ready."""
    s = _store(tmp_path)
    s.create_job("solo", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b", deps=[], status="pending")

    ready = s.ready_jobs("b")
    assert "solo" in ready

    p = s.portfolio("b")
    by_id = {j["id"]: j["state"] for j in p["jobs"]}
    assert by_id["solo"] == "ready"


def test_running_job_not_in_ready_jobs(tmp_path):
    """A job with status='running' (actively executing) must NOT appear in ready_jobs."""
    s = _store(tmp_path)
    s.create_job("active", "b.yaml", "g", "/wt", "br", "sha", 5, batch_id="b", deps=[], status="running")

    ready = s.ready_jobs("b")
    assert "active" not in ready


# ---------------------------------------------------------------------------
# Structural: skill files contain the required text
# ---------------------------------------------------------------------------

import pathlib

_SKILLS_ROOT = pathlib.Path(__file__).parent.parent / "cub" / "skills"


def test_intake_skill_job_create_uses_status_pending():
    """cub-intake SKILL.md must pass --status pending to cub job-create."""
    text = (_SKILLS_ROOT / "cub-intake" / "SKILL.md").read_text()
    assert "--status pending" in text, (
        "cub-intake SKILL.md must include --status pending in the cub job-create call"
    )


def test_orchestrator_skill_marks_job_running_at_start():
    """cub-orchestrator SKILL.md must call job-set-status --status running at the start."""
    text = (_SKILLS_ROOT / "cub-orchestrator" / "SKILL.md").read_text()
    assert "--status running" in text, (
        "cub-orchestrator SKILL.md must call cub job-set-status --status running at job start"
    )
