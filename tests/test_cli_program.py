"""Tests for program_state store + CLI (migration v15 + program methods)."""
import json
import os
import sqlite3
import subprocess

import pytest

from overseer.store import Store
from overseer.cli import program_display_names
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_store(tmp_path) -> Store:
    return Store(str(tmp_path / "o.db"))


# ---------------------------------------------------------------------------
# Migration v15: table columns + jobs.program_id present
# ---------------------------------------------------------------------------

def test_v15_program_state_columns(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(program_state)")}
    conn.close()
    expected = {
        "program_id", "question", "field",
        "open_questions", "findings", "threads", "iteration_history",
        "status", "budget_max_wall_seconds", "budget_max_subquestions",
        "budget_max_depth", "spent_subquestions",
        "created_at", "updated_at",
    }
    assert expected <= cols


def test_v15_jobs_has_program_id_column(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    conn.close()
    assert "program_id" in cols


# ---------------------------------------------------------------------------
# create_program / get_program round-trip
# ---------------------------------------------------------------------------

def test_create_and_get_program(tmp_path):
    s = make_store(tmp_path)
    s.create_program(
        "prog-1",
        question="What causes X?",
        field="biology",
        budget_max_wall_seconds=3600.0,
        budget_max_subquestions=50,
        budget_max_depth=5,
    )
    p = s.get_program("prog-1")
    assert p is not None
    assert p["program_id"] == "prog-1"
    assert p["question"] == "What causes X?"
    assert p["field"] == "biology"
    assert p["status"] == "active"
    assert p["budget_max_wall_seconds"] == 3600.0
    assert p["budget_max_subquestions"] == 50
    assert p["budget_max_depth"] == 5
    assert p["spent_subquestions"] == 0
    assert p["created_at"] > 0
    assert p["updated_at"] > 0


def test_get_program_missing_returns_none(tmp_path):
    s = make_store(tmp_path)
    assert s.get_program("nonexistent") is None


def test_create_program_json_lists_start_empty(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-2")
    p = s.get_program("prog-2")
    assert p["open_questions"] == []
    assert p["findings"] == []
    assert p["threads"] == []
    assert p["iteration_history"] == []


# ---------------------------------------------------------------------------
# update_program: JSON list columns append correctly
# ---------------------------------------------------------------------------

def test_update_program_open_questions(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-3", question="original")
    p = s.get_program("prog-3")
    oq = p["open_questions"]
    oq.append("Q1")
    s.update_program("prog-3", open_questions=oq)
    p2 = s.get_program("prog-3")
    assert p2["open_questions"] == ["Q1"]

    # Append a second question
    oq2 = p2["open_questions"]
    oq2.append("Q2")
    s.update_program("prog-3", open_questions=oq2)
    p3 = s.get_program("prog-3")
    assert p3["open_questions"] == ["Q1", "Q2"]


def test_update_program_findings(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-4")
    s.update_program("prog-4", findings=["F1", "F2"])
    p = s.get_program("prog-4")
    assert p["findings"] == ["F1", "F2"]


def test_update_program_status(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-5")
    s.update_program("prog-5", status="complete")
    p = s.get_program("prog-5")
    assert p["status"] == "complete"


def test_update_program_stamps_updated_at(tmp_path):
    import time
    s = make_store(tmp_path)
    s.create_program("prog-6")
    p0 = s.get_program("prog-6")
    time.sleep(0.02)
    s.update_program("prog-6", status="complete")
    p1 = s.get_program("prog-6")
    assert p1["updated_at"] > p0["updated_at"]


# ---------------------------------------------------------------------------
# bump_program_spent
# ---------------------------------------------------------------------------

def test_bump_program_spent_default(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-7")
    s.bump_program_spent("prog-7")
    p = s.get_program("prog-7")
    assert p["spent_subquestions"] == 1


def test_bump_program_spent_n(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-8")
    s.bump_program_spent("prog-8", n=5)
    s.bump_program_spent("prog-8", n=3)
    p = s.get_program("prog-8")
    assert p["spent_subquestions"] == 8


# ---------------------------------------------------------------------------
# list_programs with status filter
# ---------------------------------------------------------------------------

def test_list_programs_all(tmp_path):
    s = make_store(tmp_path)
    s.create_program("p-a")
    s.create_program("p-b")
    all_progs = s.list_programs()
    assert len(all_progs) == 2


def test_list_programs_status_filter(tmp_path):
    s = make_store(tmp_path)
    s.create_program("p-active")
    s.create_program("p-done")
    s.update_program("p-done", status="complete")
    active = s.list_programs(status="active")
    assert len(active) == 1
    assert active[0]["program_id"] == "p-active"

    complete = s.list_programs(status="complete")
    assert len(complete) == 1
    assert complete[0]["program_id"] == "p-done"


# ---------------------------------------------------------------------------
# Budgets: queryable via get_program
# ---------------------------------------------------------------------------

def test_budgets_stored_and_readable(tmp_path):
    s = make_store(tmp_path)
    s.create_program(
        "prog-budget",
        budget_max_wall_seconds=7200.0,
        budget_max_subquestions=100,
        budget_max_depth=10,
    )
    p = s.get_program("prog-budget")
    assert p["budget_max_wall_seconds"] == 7200.0
    assert p["budget_max_subquestions"] == 100
    assert p["budget_max_depth"] == 10


# ---------------------------------------------------------------------------
# create_job gains program_id; get_job/list_jobs return it
# ---------------------------------------------------------------------------

def test_create_job_with_program_id(tmp_path):
    s = make_store(tmp_path)
    s.create_job("j1", "b.yaml", "goal", "/wt", "br", "sha", 3, program_id="prog-1")
    j = s.get_job("j1")
    assert j["program_id"] == "prog-1"


def test_create_job_no_program_id_defaults_none(tmp_path):
    s = make_store(tmp_path)
    s.create_job("j2", "b.yaml", "goal", "/wt", "br", "sha", 3)
    j = s.get_job("j2")
    assert j["program_id"] is None


def test_list_jobs_returns_program_id(tmp_path):
    s = make_store(tmp_path)
    s.create_job("j3", "b.yaml", "goal", "/wt", "br", "sha", 3, program_id="prog-x")
    jobs = s.list_jobs()
    j = next(j for j in jobs if j["job_id"] == "j3")
    assert j["program_id"] == "prog-x"


# ---------------------------------------------------------------------------
# list_jobs_by_program
# ---------------------------------------------------------------------------

def test_list_jobs_by_program(tmp_path):
    s = make_store(tmp_path)
    s.create_job("ja", "b.yaml", "goal", "/wt", "br", "sha", 3, program_id="prog-A")
    s.create_job("jb", "b.yaml", "goal", "/wt", "br", "sha", 3, program_id="prog-A")
    s.create_job("jc", "b.yaml", "goal", "/wt", "br", "sha", 3, program_id="prog-B")
    results_a = s.list_jobs_by_program("prog-A")
    assert len(results_a) == 2
    assert all(j["program_id"] == "prog-A" for j in results_a)

    results_b = s.list_jobs_by_program("prog-B")
    assert len(results_b) == 1
    assert results_b[0]["job_id"] == "jc"


def test_list_jobs_by_program_empty(tmp_path):
    s = make_store(tmp_path)
    assert s.list_jobs_by_program("nonexistent-prog") == []


# ---------------------------------------------------------------------------
# CLI: program-create
# ---------------------------------------------------------------------------

def test_cli_program_create(tmp_path):
    db = str(tmp_path / "o.db")
    rc, out = _run([
        "program-create", "--db", db,
        "--program-id", "cli-prog-1",
        "--question", "What is X?",
        "--field", "physics",
        "--budget-wall", "3600",
        "--budget-subquestions", "50",
        "--budget-depth", "5",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["program_id"] == "cli-prog-1"
    assert data["question"] == "What is X?"
    assert data["field"] == "physics"
    assert data["status"] == "active"
    assert data["budget_max_wall_seconds"] == 3600.0
    assert data["budget_max_subquestions"] == 50
    assert data["budget_max_depth"] == 5
    assert data["open_questions"] == []
    assert data["findings"] == []
    assert data["threads"] == []


# ---------------------------------------------------------------------------
# CLI: program-get
# ---------------------------------------------------------------------------

def test_cli_program_get(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "cli-prog-get"])
    rc, out = _run(["program-get", "--db", db, "--program-id", "cli-prog-get"])
    assert rc == 0
    data = json.loads(out)
    assert data["program_id"] == "cli-prog-get"


def test_cli_program_get_missing_rc1(tmp_path):
    db = str(tmp_path / "o.db")
    # Initialize db
    _run(["program-list", "--db", db])
    rc, out = _run(["program-get", "--db", db, "--program-id", "nonexistent"])
    assert rc == 1


# ---------------------------------------------------------------------------
# CLI: program-update: --add-open-question appends; --add-finding appends
# ---------------------------------------------------------------------------

def test_cli_program_update_add_open_question(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "cli-prog-upd"])
    rc, out = _run([
        "program-update", "--db", db,
        "--program-id", "cli-prog-upd",
        "--add-open-question", "Q1",
    ])
    assert rc == 0
    data = json.loads(out)
    assert "Q1" in data["open_questions"]

    # Append another
    rc2, out2 = _run([
        "program-update", "--db", db,
        "--program-id", "cli-prog-upd",
        "--add-open-question", "Q2",
    ])
    assert rc2 == 0
    data2 = json.loads(out2)
    assert data2["open_questions"] == ["Q1", "Q2"]


def test_cli_program_update_add_finding(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "cli-prog-find"])
    rc, out = _run([
        "program-update", "--db", db,
        "--program-id", "cli-prog-find",
        "--add-finding", "Finding 1",
    ])
    assert rc == 0
    data = json.loads(out)
    assert "Finding 1" in data["findings"]


def test_cli_program_update_add_thread(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "cli-prog-thread"])
    thread_json = json.dumps({"title": "Thread A", "status": "open"})
    rc, out = _run([
        "program-update", "--db", db,
        "--program-id", "cli-prog-thread",
        "--add-thread", thread_json,
    ])
    assert rc == 0
    data = json.loads(out)
    assert len(data["threads"]) == 1
    assert data["threads"][0]["title"] == "Thread A"


def test_cli_program_update_set_status(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "cli-prog-st"])
    rc, out = _run([
        "program-update", "--db", db,
        "--program-id", "cli-prog-st",
        "--set-status", "paused",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["status"] == "paused"


# ---------------------------------------------------------------------------
# CLI: program-list (with optional --status)
# ---------------------------------------------------------------------------

def test_cli_program_list(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "pA"])
    _run(["program-create", "--db", db, "--program-id", "pB"])
    rc, out = _run(["program-list", "--db", db])
    assert rc == 0
    progs = json.loads(out)
    assert len(progs) == 2


def test_cli_program_list_status_filter(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "pActive"])
    _run(["program-create", "--db", db, "--program-id", "pDone"])
    _run(["program-update", "--db", db, "--program-id", "pDone", "--set-status", "complete"])
    rc, out = _run(["program-list", "--db", db, "--status", "active"])
    assert rc == 0
    progs = json.loads(out)
    assert len(progs) == 1
    assert progs[0]["program_id"] == "pActive"


# ---------------------------------------------------------------------------
# CLI: job-create gains --program-id + list_jobs_by_program
# ---------------------------------------------------------------------------

def test_cli_job_create_with_program_id(tmp_path):
    """Store persists program_id on job; list_jobs_by_program retrieves it."""
    s = make_store(tmp_path)
    s.create_program("test-prog")
    s.create_job("j-prog-1", "b.yaml", "goal", "/wt", "br", "sha", 3, program_id="test-prog")
    j = s.get_job("j-prog-1")
    assert j["program_id"] == "test-prog"

    by_prog = s.list_jobs_by_program("test-prog")
    assert len(by_prog) == 1
    assert by_prog[0]["job_id"] == "j-prog-1"


# ---------------------------------------------------------------------------
# OBJECTION 1 FIX: CLI job-create increments spent_subquestions (budget gate)
# ---------------------------------------------------------------------------

def _make_brief_and_repo(tmp_path):
    """Helper: create a real git repo + brief YAML, return (db_path, brief_path)."""
    import subprocess
    db = str(tmp_path / "o.db")
    r = tmp_path / "repo"
    r.mkdir(exist_ok=True)
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t.t")
    g("config", "user.name", "T")
    (r / "s.txt").write_text("s")
    g("add", "-A")
    g("commit", "-q", "-m", "seed")
    brief = tmp_path / "b.yaml"
    brief.write_text(
        "goal: G\ncheck_command: 'true'\ntarget_dir: %s\nmax_iterations: 3\n" % str(r)
    )
    return db, str(brief)


def test_job_create_with_program_id_increments_spent(tmp_path):
    """cub job-create --program-id <id> increments spent_subquestions from N to N+1."""
    db, brief = _make_brief_and_repo(tmp_path)
    s = Store(db)
    s.create_program("prog-spend", budget_max_subquestions=10)
    assert s.get_program("prog-spend")["spent_subquestions"] == 0

    rc, out = _run([
        "job-create", "--db", db,
        "--job-id", "j-spend-1",
        "--brief", brief,
        "--program-id", "prog-spend",
        "--status", "pending",
    ])
    assert rc == 0

    prog = s.get_program("prog-spend")
    assert prog["spent_subquestions"] == 1, (
        f"expected spent_subquestions=1 after job-create with --program-id, got {prog['spent_subquestions']}"
    )


def test_job_create_without_program_id_does_not_touch_program(tmp_path):
    """cub job-create without --program-id leaves all programs untouched."""
    db, brief = _make_brief_and_repo(tmp_path)
    s = Store(db)
    s.create_program("prog-untouched", budget_max_subquestions=10)

    rc, out = _run([
        "job-create", "--db", db,
        "--job-id", "j-no-prog",
        "--brief", brief,
        "--status", "pending",
    ])
    assert rc == 0

    prog = s.get_program("prog-untouched")
    assert prog["spent_subquestions"] == 0, (
        f"expected spent_subquestions=0 when job created without --program-id, got {prog['spent_subquestions']}"
    )


def test_job_create_increments_each_time(tmp_path):
    """Multiple cub job-create calls each increment spent_subquestions by 1."""
    db, brief = _make_brief_and_repo(tmp_path)
    s = Store(db)
    s.create_program("prog-multi", budget_max_subquestions=20)

    for i in range(3):
        rc, out = _run([
            "job-create", "--db", db,
            "--job-id", f"j-multi-{i}",
            "--brief", brief,
            "--program-id", "prog-multi",
            "--status", "pending",
        ])
        assert rc == 0

    prog = s.get_program("prog-multi")
    assert prog["spent_subquestions"] == 3


# ---------------------------------------------------------------------------
# OBJECTION 2 FIX: escalation_count is durable (migration v17)
# ---------------------------------------------------------------------------

def test_v17_jobs_has_escalation_count_column(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    import sqlite3
    cols = {r[1] for r in sqlite3.connect(db_path).execute("PRAGMA table_info(jobs)")}
    assert "escalation_count" in cols


def test_escalation_count_defaults_zero(tmp_path):
    s = make_store(tmp_path)
    s.create_job("j-esc-def", "b.yaml", "goal", "/wt", "br", "sha", 3)
    j = s.get_job("j-esc-def")
    assert j["escalation_count"] == 0


def test_bump_escalation_count_increments(tmp_path):
    s = make_store(tmp_path)
    s.create_job("j-esc-1", "b.yaml", "goal", "/wt", "br", "sha", 3)
    v1 = s.bump_escalation_count("j-esc-1")
    assert v1 == 1
    v2 = s.bump_escalation_count("j-esc-1")
    assert v2 == 2
    v3 = s.bump_escalation_count("j-esc-1")
    assert v3 == 3
    j = s.get_job("j-esc-1")
    assert j["escalation_count"] == 3


def test_bump_escalation_count_persists_in_get_job(tmp_path):
    """escalation_count survives a fresh store/connection (durable)."""
    db_path = str(tmp_path / "o.db")
    s1 = Store(db_path)
    s1.create_job("j-esc-durable", "b.yaml", "goal", "/wt", "br", "sha", 3)
    s1.bump_escalation_count("j-esc-durable")
    s1.bump_escalation_count("j-esc-durable")

    s2 = Store(db_path)
    j = s2.get_job("j-esc-durable")
    assert j["escalation_count"] == 2


def test_bump_escalation_count_cap_enforceable(tmp_path):
    """The cap (e.g. 3) is enforceable using the stored escalation_count."""
    s = make_store(tmp_path)
    s.create_job("j-cap", "b.yaml", "goal", "/wt", "br", "sha", 3)
    cap = 3
    reached_cap = False
    for _ in range(5):
        new_val = s.bump_escalation_count("j-cap")
        if new_val >= cap:
            reached_cap = True
            break
    assert reached_cap
    j = s.get_job("j-cap")
    assert j["escalation_count"] == cap


def test_bump_escalation_count_unknown_job_raises(tmp_path):
    s = make_store(tmp_path)
    with pytest.raises(KeyError):
        s.bump_escalation_count("no-such-job")


def test_cli_job_bump_escalation(tmp_path):
    """cub job-bump-escalation --db --job-id returns {escalation_count: N}."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.create_job("j-cli-esc", "b.yaml", "goal", "/wt", "br", "sha", 3)

    rc, out = _run(["job-bump-escalation", "--db", db, "--job-id", "j-cli-esc"])
    assert rc == 0
    data = json.loads(out)
    assert data == {"escalation_count": 1}

    rc2, out2 = _run(["job-bump-escalation", "--db", db, "--job-id", "j-cli-esc"])
    assert rc2 == 0
    data2 = json.loads(out2)
    assert data2 == {"escalation_count": 2}


def test_cli_job_bump_escalation_unknown_job(tmp_path):
    """cub job-bump-escalation on a missing job returns rc=1."""
    db = str(tmp_path / "o.db")
    Store(db)  # initialize db
    rc, _ = _run(["job-bump-escalation", "--db", db, "--job-id", "no-such"])
    assert rc == 1


def test_list_jobs_returns_escalation_count(tmp_path):
    """list_jobs includes escalation_count for each job."""
    s = make_store(tmp_path)
    s.create_job("j-list-esc", "b.yaml", "goal", "/wt", "br", "sha", 3)
    s.bump_escalation_count("j-list-esc")
    jobs = s.list_jobs()
    j = next(j for j in jobs if j["job_id"] == "j-list-esc")
    assert j["escalation_count"] == 1


# ---------------------------------------------------------------------------
# Migration v18: kind + program_branch columns present
# ---------------------------------------------------------------------------

def test_v18_program_state_has_kind_and_program_branch(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(program_state)")}
    conn.close()
    assert "kind" in cols
    assert "program_branch" in cols


# ---------------------------------------------------------------------------
# create_program / get_program: kind + program_branch round-trip
# ---------------------------------------------------------------------------

def test_create_program_default_kind_is_research(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-kind-default")
    p = s.get_program("prog-kind-default")
    assert p["kind"] == "research"
    assert p["program_branch"] is None


def test_create_program_coding_kind(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-coding", kind="coding", program_branch="prog/coding-1")
    p = s.get_program("prog-coding")
    assert p["kind"] == "coding"
    assert p["program_branch"] == "prog/coding-1"


def test_create_program_cowork_kind(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-cowork", kind="cowork", program_branch="cowork/main")
    p = s.get_program("prog-cowork")
    assert p["kind"] == "cowork"
    assert p["program_branch"] == "cowork/main"


def test_update_program_can_set_kind_and_branch(tmp_path):
    s = make_store(tmp_path)
    s.create_program("prog-upd-kind")
    s.update_program("prog-upd-kind", kind="coding", program_branch="feat/prog")
    p = s.get_program("prog-upd-kind")
    assert p["kind"] == "coding"
    assert p["program_branch"] == "feat/prog"


# ---------------------------------------------------------------------------
# list_programs(kind=...) filter
# ---------------------------------------------------------------------------

def test_list_programs_kind_filter(tmp_path):
    s = make_store(tmp_path)
    s.create_program("r1", kind="research")
    s.create_program("c1", kind="coding")
    s.create_program("c2", kind="coding")
    s.create_program("cw1", kind="cowork")

    research = s.list_programs(kind="research")
    assert len(research) == 1
    assert research[0]["program_id"] == "r1"

    coding = s.list_programs(kind="coding")
    assert len(coding) == 2
    assert {p["program_id"] for p in coding} == {"c1", "c2"}

    cowork = s.list_programs(kind="cowork")
    assert len(cowork) == 1
    assert cowork[0]["program_id"] == "cw1"


def test_list_programs_kind_and_status_filter(tmp_path):
    s = make_store(tmp_path)
    s.create_program("r-active", kind="research")
    s.create_program("r-done", kind="research")
    s.update_program("r-done", status="complete")
    s.create_program("c-active", kind="coding")

    result = s.list_programs(kind="research", status="active")
    assert len(result) == 1
    assert result[0]["program_id"] == "r-active"


# ---------------------------------------------------------------------------
# CLI: program-create --kind validation
# ---------------------------------------------------------------------------

def test_cli_program_create_default_kind(tmp_path):
    db = str(tmp_path / "o.db")
    rc, out = _run(["program-create", "--db", db, "--program-id", "cli-kind-default"])
    assert rc == 0
    data = json.loads(out)
    assert data["kind"] == "research"
    assert data["program_branch"] is None


def test_cli_program_create_coding_kind(tmp_path):
    db = str(tmp_path / "o.db")
    rc, out = _run([
        "program-create", "--db", db, "--program-id", "cli-kind-coding",
        "--kind", "coding", "--program-branch", "prog/coding-x",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["kind"] == "coding"
    assert data["program_branch"] == "prog/coding-x"


def test_cli_program_create_bad_kind_returns_rc1(tmp_path):
    db = str(tmp_path / "o.db")
    rc, _ = _run(["program-create", "--db", db, "--program-id", "cli-bad-kind", "--kind", "badkind"])
    assert rc == 1


def test_cli_program_create_cowork_kind(tmp_path):
    db = str(tmp_path / "o.db")
    rc, out = _run(["program-create", "--db", db, "--program-id", "cli-cowork", "--kind", "cowork"])
    assert rc == 0
    data = json.loads(out)
    assert data["kind"] == "cowork"


# ---------------------------------------------------------------------------
# CLI: program-get surfaces kind + program_branch
# ---------------------------------------------------------------------------

def test_cli_program_get_returns_kind_and_branch(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "cli-get-kind",
          "--kind", "coding", "--program-branch", "pb/1"])
    rc, out = _run(["program-get", "--db", db, "--program-id", "cli-get-kind"])
    assert rc == 0
    data = json.loads(out)
    assert data["kind"] == "coding"
    assert data["program_branch"] == "pb/1"


# ---------------------------------------------------------------------------
# CLI: program-list --kind filter
# ---------------------------------------------------------------------------

def test_cli_program_list_kind_filter(tmp_path):
    db = str(tmp_path / "o.db")
    _run(["program-create", "--db", db, "--program-id", "pR", "--kind", "research"])
    _run(["program-create", "--db", db, "--program-id", "pC", "--kind", "coding"])
    rc, out = _run(["program-list", "--db", db, "--kind", "research"])
    assert rc == 0
    progs = json.loads(out)
    assert len(progs) == 1
    assert progs[0]["program_id"] == "pR"


# ---------------------------------------------------------------------------
# program_display_names helper
# ---------------------------------------------------------------------------

def test_program_display_names_research():
    labels = program_display_names("research")
    assert labels == {"results": "findings", "groups": "threads", "open": "open_questions"}


def test_program_display_names_coding():
    labels = program_display_names("coding")
    assert labels == {"results": "artifacts", "groups": "workstreams", "open": "open_issues"}


def test_program_display_names_cowork():
    labels = program_display_names("cowork")
    assert labels == {"results": "outcomes", "groups": "workstreams", "open": "next_actions"}


def test_program_display_names_unknown_raises():
    with pytest.raises(KeyError):
        program_display_names("unknown")


def test_program_display_names_returns_copy():
    """Mutating the returned dict does not affect subsequent calls."""
    labels1 = program_display_names("research")
    labels1["results"] = "MUTATED"
    labels2 = program_display_names("research")
    assert labels2["results"] == "findings"


# ---------------------------------------------------------------------------
# advance-target --into: branch-only merge primitive
# ---------------------------------------------------------------------------

def _make_git_repo(path):
    """Set up a git repo at path with an initial commit on main."""
    path.mkdir(exist_ok=True)
    g = lambda *a: subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t.t")
    g("config", "user.name", "T")
    (path / "seed.txt").write_text("seed")
    g("add", "-A")
    g("commit", "-q", "-m", "seed")
    return g


def test_advance_target_into_merges_into_program_branch(tmp_path):
    """--into merges feature branch into program branch; main HEAD is unchanged."""
    repo = tmp_path / "repo"
    g = _make_git_repo(repo)

    # Record main's HEAD before anything.
    main_sha_before = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    # Create the program branch from main.
    g("checkout", "-b", "prog/v1")
    g("checkout", "main")

    # Create a feature branch with a new commit.
    g("checkout", "-b", "feature/x")
    (repo / "feature.txt").write_text("feature work")
    g("add", "-A")
    g("commit", "-q", "-m", "feature commit")
    feature_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "feature/x"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    # Return to main so we can verify it stays unchanged.
    g("checkout", "main")

    rc, out = _run([
        "advance-target", "--target", str(repo),
        "--branch", "feature/x",
        "--into", "prog/v1",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["merged"] is True
    assert data["into"] == "prog/v1"

    # prog/v1 should now point at feature/x (ff-only).
    prog_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "prog/v1"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert prog_sha == feature_sha

    # CRITICAL: main must be unchanged.
    main_sha_after = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "main"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert main_sha_after == main_sha_before, (
        f"main moved from {main_sha_before} to {main_sha_after} — branch-only guarantee violated"
    )

    # HEAD should be restored to main.
    current = subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert current == "main"


def test_advance_target_into_file_appears_on_program_branch_not_main(tmp_path):
    """Feature file is visible on program branch but NOT on main."""
    repo = tmp_path / "repo"
    g = _make_git_repo(repo)

    g("checkout", "-b", "prog/v2")
    g("checkout", "main")

    g("checkout", "-b", "feat/y")
    (repo / "feat_file.txt").write_text("new feature")
    g("add", "-A")
    g("commit", "-q", "-m", "feat y")
    g("checkout", "main")

    rc, out = _run([
        "advance-target", "--target", str(repo),
        "--branch", "feat/y",
        "--into", "prog/v2",
    ])
    assert rc == 0
    assert json.loads(out)["merged"] is True

    # Feature file must be on prog/v2.
    g("checkout", "prog/v2")
    assert (repo / "feat_file.txt").exists()

    # Feature file must NOT be on main.
    g("checkout", "main")
    assert not (repo / "feat_file.txt").exists()


def test_advance_target_without_into_unchanged(tmp_path):
    """Without --into, advance-target merges into current HEAD (backward-compat)."""
    repo = tmp_path / "repo"
    g = _make_git_repo(repo)

    g("checkout", "-b", "feat/z")
    (repo / "z.txt").write_text("z")
    g("add", "-A")
    g("commit", "-q", "-m", "feat z")
    g("checkout", "main")

    rc, out = _run(["advance-target", "--target", str(repo), "--branch", "feat/z"])
    assert rc == 0
    data = json.loads(out)
    assert data["merged"] is True
    assert "into" not in data, "no-into path must be byte-identical to original: no 'into' key"
    # z.txt should now be on main (current HEAD).
    assert os.path.exists(str(repo / "z.txt"))


def test_advance_target_into_restores_prior_branch_on_merge_fail(tmp_path):
    """Even on a merge failure (diverged branches), HEAD is restored."""
    repo = tmp_path / "repo"
    g = _make_git_repo(repo)

    # Create diverged program branch.
    g("checkout", "-b", "prog/div")
    (repo / "prog_only.txt").write_text("prog")
    g("add", "-A")
    g("commit", "-q", "-m", "prog commit")
    g("checkout", "main")

    # Create diverged feature branch (conflict on same file).
    g("checkout", "-b", "feat/conflict")
    (repo / "prog_only.txt").write_text("conflict content")
    g("add", "-A")
    g("commit", "-q", "-m", "conflicting feat")
    g("checkout", "main")

    rc, out = _run([
        "advance-target", "--target", str(repo),
        "--branch", "feat/conflict",
        "--into", "prog/div",
    ])
    # rc is 0 even on merge failure (WARNING is emitted, merged=False returned).
    assert rc == 0
    data = json.loads(out)
    # merged may be True or False depending on git's merge strategy;
    # the important thing is HEAD is restored to main.
    current = subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert current == "main"
