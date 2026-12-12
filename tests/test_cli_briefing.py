"""Tests for `cub briefing` subcommand."""
import io
import json
import contextlib
import pathlib
import pytest
from overseer import cli
from overseer.store import Store


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _seed_briefing_state(db_path):
    """Seed DB with:
    - one escalated job
    - one reviewable iteration (job with needs_review=1, no feedback)
    - one ready portfolio job (pending status, no deps)
    - one undistilled feedback item (for a different iteration)
    """
    store = Store(str(db_path))

    # Escalated job
    store.create_job("j-esc", "/fake/brief.yaml", "goal escalated", "/wt/esc", "cub/esc", "sha0", 5)
    store.update_job_status("j-esc", "escalated")

    # Job with a reviewable iteration (needs_review=1, no feedback yet)
    store.create_job("j-rev", "/fake/brief.yaml", "goal reviewable", "/wt/rev", "cub/rev", "sha1", 5)
    store.update_job_status("j-rev", "passed")
    # confidence < CONFIDENCE_THRESHOLD triggers needs_review=1; no feedback added → reviewable
    store.add_iteration("j-rev", 1, "", "pass", "ok", "sha1a", confidence=0.4, needs_review=1)

    # A different job for undistilled feedback (iteration 1, feedback not yet distilled)
    store.create_job("j-fb", "/fake/brief.yaml", "goal feedback", "/wt/fb", "cub/fb", "sha3", 5)
    store.update_job_status("j-fb", "passed")
    store.add_iteration("j-fb", 1, "", "pass", "ok", "sha3a", confidence=0.9, needs_review=0)
    store.add_feedback("fb-1", "j-fb", 1, "good", note="nice work")

    # Ready portfolio job (pending status, no deps → ready)
    store.create_job("j-ready", "/fake/brief.yaml", "goal ready", "/wt/ready", "cub/ready", "sha2", 5, status="pending")

    return store


# ── AC1: JSON output has required structure ──────────────────────────────────

def test_briefing_json_needs_you_kinds(tmp_path):
    """Seeded state → needs_you includes escalated_jobs and reviewable_iters, each count > 0."""
    db = str(tmp_path / "b.db")
    _seed_briefing_state(tmp_path / "b.db")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    assert "needs_you" in data
    assert "needs_you_count" in data
    assert "could_do_next" in data
    assert "could_do_count" in data
    assert "health" in data

    kinds = {item["kind"] for item in data["needs_you"]}

    # Escalated job must surface
    assert "escalated_jobs" in kinds, f"escalated_jobs missing from needs_you; got {kinds}"
    esc = next(i for i in data["needs_you"] if i["kind"] == "escalated_jobs")
    assert esc["count"] == 1

    # Reviewable iteration must surface
    assert "reviewable_iters" in kinds, f"reviewable_iters missing from needs_you; got {kinds}"
    rev = next(i for i in data["needs_you"] if i["kind"] == "reviewable_iters")
    assert rev["count"] >= 1

    # Undistilled feedback must surface
    assert "undistilled_feedback" in kinds, f"undistilled_feedback missing from needs_you; got {kinds}"
    fb = next(i for i in data["needs_you"] if i["kind"] == "undistilled_feedback")
    assert fb["count"] >= 1

    # needs_you_count is total
    assert data["needs_you_count"] == sum(i["count"] for i in data["needs_you"])


def test_briefing_json_could_do_ready_jobs(tmp_path):
    """Ready portfolio job → appears in could_do_next."""
    db = str(tmp_path / "b.db")
    _seed_briefing_state(tmp_path / "b.db")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    kinds = {item["kind"] for item in data["could_do_next"]}
    assert "ready_jobs" in kinds, f"ready_jobs missing from could_do_next; got {kinds}"

    rj = next(i for i in data["could_do_next"] if i["kind"] == "ready_jobs")
    assert rj["count"] >= 1
    assert "j-ready" in rj["job_ids"]

    assert data["could_do_count"] == len(data["could_do_next"])


def test_briefing_json_health_fields(tmp_path):
    """health section has required fields."""
    db = str(tmp_path / "b.db")
    _seed_briefing_state(tmp_path / "b.db")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    h = data["health"]
    assert "agreement" in h
    assert "audit_rate" in h
    assert "critic_value_rate" in h
    assert "memory_count" in h
    assert "trend" in h

    # audit_rate must be a number
    assert isinstance(h["audit_rate"], float)
    # memory_count is an int
    assert isinstance(h["memory_count"], int)


def test_briefing_json_project_session_next_action(tmp_path):
    """--project arg surfaces session next_action in could_do_next."""
    db = str(tmp_path / "b.db")
    store = Store(db)
    store.set_session_state("myproject", next_action="Deploy the new feature")

    rc, out = _run(["briefing", "--db", db, "--project", "myproject", "--json"])
    assert rc == 0
    data = json.loads(out)

    kinds = {item["kind"] for item in data["could_do_next"]}
    assert "session_next_action" in kinds

    na = next(i for i in data["could_do_next"] if i["kind"] == "session_next_action")
    assert "Deploy" in na["summary"]


def test_briefing_json_no_zero_count_items(tmp_path):
    """Only items with count > 0 appear in needs_you."""
    db = str(tmp_path / "b.db")
    store = Store(db)
    # just one escalated job, nothing else
    store.create_job("j1", "/b.yaml", "g", "/wt", "br", "sha", 5)
    store.update_job_status("j1", "escalated")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    for item in data["needs_you"]:
        assert item["count"] > 0, f"kind={item['kind']} has count=0 but should be excluded"


# ── AC2: text mode ────────────────────────────────────────────────────────────

def test_briefing_text_headline(tmp_path):
    """Without --json, output contains a headline with needs_you count and agreement."""
    db = str(tmp_path / "b.db")
    _seed_briefing_state(tmp_path / "b.db")

    rc, out = _run(["briefing", "--db", db])
    assert rc == 0
    # headline format: "⚠ N need you · M ready · agreement=X.XX" (or similar)
    assert "agreement=" in out
    # Since we have escalated jobs and reviewable iters, needs_you_count > 0
    assert "need you" in out or "needs you" in out.lower()


def test_briefing_text_needs_you_lines(tmp_path):
    """Text mode includes one line per needs_you item."""
    db = str(tmp_path / "b.db")
    _seed_briefing_state(tmp_path / "b.db")

    rc, out = _run(["briefing", "--db", db])
    assert rc == 0
    assert "escalated_jobs" in out
    assert "NEEDS YOU" in out


# ── AC3: empty DB ─────────────────────────────────────────────────────────────

def test_briefing_empty_db_json(tmp_path):
    """Empty DB → empty sections, counts 0, rc 0, no crash."""
    db = str(tmp_path / "empty.db")
    Store(db)  # create schema only

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    assert data["needs_you"] == []
    assert data["needs_you_count"] == 0
    assert data["could_do_next"] == []
    assert data["could_do_count"] == 0
    assert "health" in data
    # health fields present even when empty
    assert "agreement" in data["health"]
    assert "audit_rate" in data["health"]
    assert "memory_count" in data["health"]


def test_briefing_empty_db_text(tmp_path):
    """Empty DB in text mode → rc 0, no crash, output has agreement= line."""
    db = str(tmp_path / "empty.db")
    Store(db)

    rc, out = _run(["briefing", "--db", db])
    assert rc == 0
    assert "agreement=" in out


# ── AC3: crosscheck + probes + drift also surface ─────────────────────────────

def test_briefing_crosscheck_surfaces(tmp_path):
    """Pending crosscheck adjudication → pending_crosscheck in needs_you."""
    db = str(tmp_path / "cc.db")
    store = Store(db)
    store.add_crosscheck("cc1", "ctx", "art", "pass", "fail", agree=0)
    # No adjudication → pending

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    kinds = {item["kind"] for item in data["needs_you"]}
    assert "pending_crosscheck" in kinds
    cc = next(i for i in data["needs_you"] if i["kind"] == "pending_crosscheck")
    assert cc["count"] == 1


def test_briefing_pending_audit_surfaces(tmp_path):
    """Dataset example with audit_status=pending_audit → pending_audit in needs_you."""
    db = str(tmp_path / "pa.db")
    store = Store(db)
    store.add_dataset_example(
        "ex1", "ctx", "art", "done", 0.9, "good", None, "real_run", 0,
        audit_status="pending_audit"
    )

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    kinds = {item["kind"] for item in data["needs_you"]}
    assert "pending_audit" in kinds
    pa = next(i for i in data["needs_you"] if i["kind"] == "pending_audit")
    assert pa["count"] == 1


def test_briefing_surfaced_probes_surfaces(tmp_path):
    """Probe with status=surfaced → surfaced_probes in needs_you."""
    db = str(tmp_path / "pr.db")
    store = Store(db)
    store.add_principle("p1", "be good", "quality")
    store.add_probe(
        "probe1", "p1", "scenario", "candidate", "pass", 0,
        "pass", 0.9, "surfaced"
    )

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    kinds = {item["kind"] for item in data["needs_you"]}
    assert "surfaced_probes" in kinds
    sp = next(i for i in data["needs_you"] if i["kind"] == "surfaced_probes")
    assert sp["count"] == 1


def test_briefing_metric_drift_surfaces(tmp_path):
    """Declining agreement snapshots → metric_drift in needs_you."""
    db = str(tmp_path / "drift.db")
    store = Store(db)
    import uuid, time

    # Insert 3 snapshots with declining agreement
    for i, agreement in enumerate([0.90, 0.80, 0.70]):
        store.add_snapshot(
            id=str(uuid.uuid4()),
            agreement=agreement,
            n_gold=10,
            audit_rate=0.05,
            critic_precision=0.8,
            critic_value_rate=0.9,
            principles_count=3,
            jobs_passed=5,
            jobs_total=10,
            median_iters_to_done=2.0,
            memory_count=5,
        )

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    kinds = {item["kind"] for item in data["needs_you"]}
    assert "metric_drift" in kinds, f"metric_drift missing; got {kinds}"


def test_briefing_health_trend_improving(tmp_path):
    """Improving agreement across snapshots → trend=improving."""
    db = str(tmp_path / "trend.db")
    store = Store(db)
    import uuid

    for agreement in [0.70, 0.80, 0.90]:
        store.add_snapshot(
            id=str(uuid.uuid4()),
            agreement=agreement,
            n_gold=10,
            audit_rate=0.05,
            critic_precision=0.8,
            critic_value_rate=0.9,
            principles_count=3,
            jobs_passed=5,
            jobs_total=10,
            median_iters_to_done=2.0,
            memory_count=5,
        )

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["health"]["trend"] == "improving"


def test_briefing_command_file_exists():
    """cub/commands/cub-briefing.md must exist with description."""
    p = pathlib.Path("cub/commands/cub-briefing.md")
    assert p.exists(), "cub/commands/cub-briefing.md does not exist"
    content = p.read_text()
    assert "description" in content
    assert "briefing" in content.lower()


# ── Programs section tests ────────────────────────────────────────────────────

def test_briefing_programs_section_present(tmp_path):
    """build_briefing always includes a 'programs' key."""
    db = str(tmp_path / "p.db")
    store = Store(db)

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "programs" in data
    assert isinstance(data["programs"], list)


def test_briefing_programs_empty_when_no_programs(tmp_path):
    """No active programs → programs list is empty, no crash."""
    db = str(tmp_path / "p.db")
    Store(db)

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["programs"] == []


def test_briefing_programs_active_program_fields(tmp_path):
    """An active program appears in programs with all required fields."""
    db = str(tmp_path / "p.db")
    store = Store(db)
    store.create_program("prog-1", question="What is X?", budget_max_subquestions=10)
    store.update_program("prog-1", open_questions=["q1", "q2"], findings=["f1"])
    # Create a running job for this program
    store.create_job("j-prog", "/b.yaml", "goal", "/wt", "br", "sha", 5, program_id="prog-1")
    store.update_job_status("j-prog", "running")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    progs = data["programs"]
    assert len(progs) == 1
    p = progs[0]
    assert p["program_id"] == "prog-1"
    assert p["question"] == "What is X?"
    assert p["status"] == "active"
    assert p["open_questions_count"] == 2
    assert p["findings_count"] == 1
    assert p["spent_subquestions"] == 0
    assert p["budget_max_subquestions"] == 10
    assert p["jobs_running"] == 1
    assert p["jobs_paused_awaiting_data"] == 0
    assert "needs_review" in p


def test_briefing_programs_needs_review_at_budget(tmp_path):
    """A program at budget (spent >= budget_max_subquestions) → needs_review=True + program_review in needs_you."""
    db = str(tmp_path / "p.db")
    store = Store(db)
    store.create_program("prog-budget", question="Budget Q", budget_max_subquestions=3)
    # Manually set spent = 3 = budget
    store.update_program("prog-budget", open_questions=["q1"])
    # Simulate 3 spent by bumping
    for _ in range(3):
        store.bump_program_spent("prog-budget")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    progs = data["programs"]
    assert len(progs) == 1
    p = progs[0]
    assert p["needs_review"] is True, "budget reached → needs_review must be True"
    assert p["spent_subquestions"] == 3
    assert p["budget_max_subquestions"] == 3

    # Also check needs_you
    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" in kinds, f"program_review missing from needs_you; got {kinds}"
    pr = next(i for i in data["needs_you"] if i["kind"] == "program_review")
    assert pr["count"] == 1
    assert pr["program_id"] == "prog-budget"


def test_briefing_programs_needs_review_false_with_running_jobs(tmp_path):
    """A program with running jobs + budget remaining → needs_review=False."""
    db = str(tmp_path / "p.db")
    store = Store(db)
    store.create_program("prog-ok", question="Running Q", budget_max_subquestions=10)
    store.update_program("prog-ok", open_questions=["q1"])
    store.bump_program_spent("prog-ok")  # spent=1, budget=10
    store.create_job("j-r", "/b.yaml", "goal", "/wt", "br", "sha", 5, program_id="prog-ok")
    store.update_job_status("j-r", "running")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    progs = data["programs"]
    assert len(progs) == 1
    p = progs[0]
    assert p["needs_review"] is False, "running jobs + budget remaining → needs_review must be False"

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" not in kinds


def test_briefing_programs_no_active_programs_no_program_review(tmp_path):
    """No active programs → no program_review entries in needs_you."""
    db = str(tmp_path / "p.db")
    Store(db)

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" not in kinds


def test_briefing_programs_stalled_triggers_needs_review(tmp_path):
    """A program with open questions but no active/ready jobs → needs_review=True."""
    db = str(tmp_path / "p.db")
    store = Store(db)
    store.create_program("prog-stall", question="Stalled Q", budget_max_subquestions=10)
    store.update_program("prog-stall", open_questions=["q1", "q2"])
    # Create a job that is passed (terminal), no running jobs
    store.create_job("j-done", "/b.yaml", "goal", "/wt", "br", "sha", 5, program_id="prog-stall")
    store.update_job_status("j-done", "passed")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    progs = data["programs"]
    assert len(progs) == 1
    assert progs[0]["needs_review"] is True

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" in kinds


# ── PM6 critic fix: converged/done programs surface for end-review ────────────

def test_briefing_programs_converged_surfaces_with_needs_review(tmp_path):
    """A program with status='converged' appears in programs with needs_review=True
    and produces a program_review entry in needs_you (Touchpoint B)."""
    db = str(tmp_path / "conv.db")
    store = Store(db)
    store.create_program("prog-conv", question="Converged Q?", budget_max_subquestions=10)
    store.update_program("prog-conv", status="converged")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    progs = data["programs"]
    assert len(progs) == 1, f"Expected 1 program, got {len(progs)}"
    p = progs[0]
    assert p["program_id"] == "prog-conv"
    assert p["status"] == "converged"
    assert p["needs_review"] is True, "converged status → needs_review must be True"

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" in kinds, f"program_review missing from needs_you; got {kinds}"
    pr = next(i for i in data["needs_you"] if i["kind"] == "program_review")
    assert pr["program_id"] == "prog-conv"


def test_briefing_programs_done_surfaces_with_needs_review(tmp_path):
    """A program with status='done' appears in programs with needs_review=True
    and produces a program_review entry in needs_you."""
    db = str(tmp_path / "done.db")
    store = Store(db)
    store.create_program("prog-done", question="Done Q?", budget_max_subquestions=5)
    store.update_program("prog-done", status="done")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    progs = data["programs"]
    assert len(progs) == 1, f"Expected 1 program, got {len(progs)}"
    p = progs[0]
    assert p["status"] == "done"
    assert p["needs_review"] is True, "done status → needs_review must be True"

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" in kinds
    pr = next(i for i in data["needs_you"] if i["kind"] == "program_review")
    assert pr["program_id"] == "prog-done"


def test_briefing_programs_healthy_active_stays_needs_review_false(tmp_path):
    """A healthy active program with budget remaining → needs_review=False,
    no program_review in needs_you."""
    db = str(tmp_path / "ok.db")
    store = Store(db)
    store.create_program("prog-healthy", question="Healthy Q?", budget_max_subquestions=10)
    store.update_program("prog-healthy", open_questions=["q1"])
    store.bump_program_spent("prog-healthy")  # spent=1, budget=10, plenty of room
    store.create_job("j-h", "/b.yaml", "goal", "/wt", "br", "sha", 5, program_id="prog-healthy")
    store.update_job_status("j-h", "running")

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    progs = data["programs"]
    assert len(progs) == 1
    assert progs[0]["needs_review"] is False, "healthy active program → needs_review must be False"

    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" not in kinds


def test_briefing_programs_empty_no_crash(tmp_path):
    """No programs at all → programs list is [], no crash."""
    db = str(tmp_path / "empty.db")
    Store(db)

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["programs"] == []
    kinds = {item["kind"] for item in data["needs_you"]}
    assert "program_review" not in kinds


# ── finetune key ─────────────────────────────────────────────────────────────

def test_briefing_has_finetune_key(tmp_path):
    """build_briefing dict has a top-level 'finetune' key with ready/agreement/n."""
    db = str(tmp_path / "ft.db")
    Store(db)

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    assert "finetune" in data, f"'finetune' key missing from briefing; keys={list(data.keys())}"
    ft = data["finetune"]
    assert "ready" in ft, f"'ready' missing from finetune section; keys={list(ft.keys())}"
    assert "agreement" in ft, f"'agreement' missing from finetune section"
    assert "n" in ft, f"'n' missing from finetune section"

    # Empty DB → not ready
    assert ft["ready"] is False
    assert ft["agreement"] is None
    assert ft["n"] == 0


def test_briefing_finetune_key_is_sibling_not_inside_health(tmp_path):
    """'finetune' must be a sibling of 'health', not inside it."""
    db = str(tmp_path / "ft.db")
    Store(db)

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    # finetune is top-level
    assert "finetune" in data
    # finetune is not inside health
    h = data["health"]
    assert "finetune" not in h, "'finetune' must not be nested inside 'health'"


# ── End-to-end patterns wiring via $CUB_ACTIVITY_DB ─────────────────────────

def test_briefing_patterns_wired_via_env(tmp_path, monkeypatch):
    """End-to-end: `cub briefing --json` picks up patterns when CUB_ACTIVITY_DB
    points at a seeded activity DB containing a temporal pattern matching 'now'.

    This test verifies that the REAL call site (_cmd_briefing) passes activity_store
    to build_briefing — not just that build_briefing works when activity_store is
    injected directly.
    """
    import uuid
    import time
    from datetime import datetime, timezone
    from overseer.patterns import _DOW_NAMES, _hour_bucket

    db = str(tmp_path / "state.db")
    activity_db = str(tmp_path / "activity.db")
    Store(db)

    # Point CUB_ACTIVITY_DB at our seeded activity DB
    monkeypatch.setenv("CUB_ACTIVITY_DB", activity_db)

    act = Store(activity_db)

    # Compute real now (UTC) so seeds fall on the current (dow, bucket)
    now = datetime.now(tz=timezone.utc)
    now_dow = now.weekday()   # 0=Monday
    now_hour = now.hour

    # Build a UTC timestamp that falls on the current dow + hour
    # Use 2024-01-01 (Monday) as the reference Monday and offset by days.
    from datetime import timedelta
    ref_monday = datetime(2024, 1, 1, now_hour, 15, 0, tzinfo=timezone.utc)
    seed_ts = (ref_monday + timedelta(days=now_dow)).timestamp()

    # Seed 5 events matching the current (dow, bucket) → above min_support=3
    for i in range(5):
        act.add_activity_event(
            id=str(uuid.uuid4()),
            ts=seed_ts + i * 60,
            project="/p",
            session_id=f"s{i}",
            event_type="task",
            task_type="research",
            summary=None,
            content=None,
            duration_s=None,
        )

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    # patterns block must be present and non-empty (not {})
    assert "patterns" in data, f"'patterns' key missing from briefing; keys={list(data.keys())}"
    pb = data["patterns"]
    assert pb != {}, (
        "patterns block is empty dict — activity_store was not wired in by _cmd_briefing. "
        "Expected a non-empty block with at least 'status' key."
    )
    assert "status" in pb, f"patterns block missing 'status': {pb}"
    # With 5 seeded events above support threshold, status should be 'ok'
    assert pb.get("status") == "ok", (
        f"Expected patterns.status='ok' with 5 seeded events, got: {pb.get('status')!r}"
    )
    # The proactive_line should match the current day since we seeded for it
    assert pb.get("proactive_line") is not None, (
        f"Expected proactive_line to surface for current day/bucket; got: {pb}"
    )


def test_briefing_patterns_no_crash_when_activity_db_missing(tmp_path, monkeypatch):
    """cub briefing must not crash when $CUB_ACTIVITY_DB points to a non-existent file."""
    db = str(tmp_path / "state.db")
    Store(db)

    # Point at a path that doesn't exist
    monkeypatch.setenv("CUB_ACTIVITY_DB", str(tmp_path / "nonexistent_activity.db"))

    rc, out = _run(["briefing", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "patterns" in data
    # patterns must be empty dict (file doesn't exist → fail-safe)
    assert data["patterns"] == {}, f"Expected empty patterns when activity db missing; got: {data['patterns']}"
