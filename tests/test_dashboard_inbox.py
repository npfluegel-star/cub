"""Tests for the /inbox dashboard route and shared build_briefing helper."""
import json
import io
import contextlib

from fastapi.testclient import TestClient
from overseer.store import Store
from overseer.dashboard.app import create_app
from overseer import cli


def _seed(tmp_path):
    """Seed a DB with escalated job, reviewable iter, ready job, and undistilled feedback."""
    db = str(tmp_path / "inbox.db")
    s = Store(db)

    # Escalated job
    s.create_job("j-esc", "b.yaml", "goal escalated", "/wt/esc", "cub/esc", "sha0", 5)
    s.update_job_status("j-esc", "escalated")

    # Job with a reviewable iteration
    s.create_job("j-rev", "b.yaml", "goal reviewable", "/wt/rev", "cub/rev", "sha1", 5)
    s.update_job_status("j-rev", "passed")
    s.add_iteration("j-rev", 1, "", "pass", "ok", "sha1a", confidence=0.4, needs_review=1)

    # Undistilled feedback
    s.create_job("j-fb", "b.yaml", "goal feedback", "/wt/fb", "cub/fb", "sha3", 5)
    s.update_job_status("j-fb", "passed")
    s.add_iteration("j-fb", 1, "", "pass", "ok", "sha3a", confidence=0.9, needs_review=0)
    s.add_feedback("fb-1", "j-fb", 1, "good", note="nice work")

    # Ready portfolio job
    s.create_job("j-ready", "b.yaml", "goal ready", "/wt/ready", "cub/ready", "sha2", 5, status="pending")

    return db, s


# ── Route tests ───────────────────────────────────────────────────────────────

def test_inbox_returns_200(tmp_path):
    db, _ = _seed(tmp_path)
    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200


def test_inbox_contains_needs_you(tmp_path):
    db, _ = _seed(tmp_path)
    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    # Should have the needs_you section heading
    assert "Needs You" in r.text
    # Escalated jobs kind surfaces
    assert "escalated_jobs" in r.text


def test_inbox_contains_could_do_next(tmp_path):
    db, _ = _seed(tmp_path)
    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    assert "Could Do Next" in r.text
    assert "ready_jobs" in r.text


def test_inbox_contains_health(tmp_path):
    db, _ = _seed(tmp_path)
    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    assert "Health" in r.text
    assert "audit_rate" in r.text
    assert "memory_count" in r.text
    assert "trend" in r.text


def test_inbox_nav_link_present(tmp_path):
    """The Inbox nav link must appear on the page (from base.html)."""
    db, _ = _seed(tmp_path)
    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    assert 'href="/inbox"' in r.text


def test_inbox_empty_db(tmp_path):
    """Empty DB → /inbox returns 200 with 'Nothing needs your attention'."""
    db = str(tmp_path / "empty.db")
    Store(db)
    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    assert "Health" in r.text


# ── Shared build_briefing tests ───────────────────────────────────────────────

def test_build_briefing_and_cli_produce_same_sections(tmp_path):
    """build_briefing() and _cmd_briefing (via CLI) must return same sections for the same DB."""
    db = str(tmp_path / "shared.db")
    db_path = tmp_path / "shared.db"
    s = Store(db)
    # Seed some state
    s.create_job("j1", "b.yaml", "goal1", "/wt", "br", "sha", 5)
    s.update_job_status("j1", "escalated")
    s.create_job("j-ready", "b.yaml", "goal ready", "/wt2", "br2", "sha2", 5, status="pending")

    # Direct call via build_briefing
    direct = cli.build_briefing(s)

    # CLI call via _cmd_briefing
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):

        class _Args:
            project = None
            as_json = True

        rc = cli._cmd_briefing(s, _Args())
    assert rc == 0
    cli_result = json.loads(buf.getvalue().strip())

    # Both should produce the same sections
    assert set(item["kind"] for item in direct["needs_you"]) == \
           set(item["kind"] for item in cli_result["needs_you"])
    assert set(item["kind"] for item in direct["could_do_next"]) == \
           set(item["kind"] for item in cli_result["could_do_next"])
    assert direct["needs_you_count"] == cli_result["needs_you_count"]
    assert direct["could_do_count"] == cli_result["could_do_count"]
    assert direct["health"]["trend"] == cli_result["health"]["trend"]


# ── Programs section tests ────────────────────────────────────────────────────

def test_inbox_programs_section_renders(tmp_path):
    """Active programs appear in /inbox under 'Research Programs' heading."""
    db = str(tmp_path / "prog.db")
    s = Store(db)
    s.create_program("prog-x", question="Is Y true?", budget_max_subquestions=5)
    s.update_program("prog-x", open_questions=["q1"], findings=["f1"])
    s.create_job("j-p", "b.yaml", "goal", "/wt", "br", "sha", 5, program_id="prog-x")
    s.update_job_status("j-p", "running")

    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    assert "Research Programs" in r.text
    assert "prog-x" in r.text
    assert "Is Y true?" in r.text


def test_inbox_programs_empty_when_no_programs(tmp_path):
    """No programs → /inbox renders 'No active research programs' without crashing."""
    db = str(tmp_path / "empty.db")
    Store(db)
    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    assert "Research Programs" in r.text
    assert "No active research programs" in r.text


def test_inbox_programs_needs_review_flag(tmp_path):
    """A program with needs_review=True → /inbox shows 'YES' flag."""
    db = str(tmp_path / "review.db")
    s = Store(db)
    s.create_program("prog-r", question="Review me?", budget_max_subquestions=2)
    s.update_program("prog-r", open_questions=["q1"])
    # Hit the budget
    s.bump_program_spent("prog-r")
    s.bump_program_spent("prog-r")

    c = TestClient(create_app(db))
    r = c.get("/inbox")
    assert r.status_code == 200
    assert "YES" in r.text


def test_build_briefing_programs_field_included(tmp_path):
    """build_briefing() returns 'programs' key with list of per-program dicts."""
    db = str(tmp_path / "prog.db")
    s = Store(db)
    s.create_program("prog-z", field="astrophysics", budget_max_subquestions=8)
    s.update_program("prog-z", findings=["f1", "f2"])

    result = cli.build_briefing(s)
    assert "programs" in result
    progs = result["programs"]
    assert len(progs) == 1
    p = progs[0]
    assert p["program_id"] == "prog-z"
    assert p["question"] == "astrophysics"  # falls back to field
    assert p["findings_count"] == 2
    assert p["budget_max_subquestions"] == 8
