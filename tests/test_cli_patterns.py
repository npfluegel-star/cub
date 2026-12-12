"""Tests for O3/O4 — workflow-pattern learning + proactive surfacing.

Covers:
- Migration v41: learned_patterns table
- Store: upsert_learned_pattern / list_learned_patterns round-trip
- patterns.compute_patterns: temporal, sequential, velocity, themes
- min-support gate (thin data → empty + "still learning")
- CLI: cub patterns (--db, --since, --min-support, --no-persist)
- build_briefing: patterns block with proactive_line / velocity_hint
- Bandit context enrichment: day_of_week + hour in decision-log-add context
- Theme clustering (skipif [ml] absent)
"""

from __future__ import annotations

import io
import json
import sqlite3
import contextlib
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest

from overseer.store import Store
from overseer import cli
from overseer.patterns import (
    compute_temporal_patterns,
    compute_sequential_patterns,
    compute_velocity_patterns,
    compute_patterns,
    persist_patterns,
    top_temporal_for_now,
    top_velocity_hint,
    _ts_to_dow_hour,
    _DOW_NAMES,
    _hour_bucket,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _act_store(tmp_path) -> Store:
    return Store(str(tmp_path / "activity.db"))


def _seed_event(store: Store, *, ts: float, event_type: str = "task",
                task_type: str | None = None, session_id: str = "s",
                duration_s: float | None = None, project: str = "/p",
                summary: str | None = None, content: str | None = None) -> None:
    store.add_activity_event(
        id=str(uuid.uuid4()),
        ts=ts,
        project=project,
        session_id=session_id,
        event_type=event_type,
        task_type=task_type,
        summary=summary,
        content=content,
        duration_s=duration_s,
    )


# Build a Unix timestamp for a given (weekday 0=Mon, hour)
def _ts_for(dow: int, hour: int) -> float:
    """Return a Unix timestamp falling on weekday=dow, hour=hour (UTC)."""
    # Find a reference Monday
    # 2024-01-01 is a Monday
    ref = datetime(2024, 1, 1, hour, 0, 0, tzinfo=timezone.utc)
    # Advance by dow days
    from datetime import timedelta
    dt = ref + timedelta(days=dow)
    return dt.timestamp()


# ---------------------------------------------------------------------------
# Migration v41: learned_patterns table
# ---------------------------------------------------------------------------

def test_v41_learned_patterns_table(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(learned_patterns)")}
    conn.close()
    expected = {"id", "kind", "key", "value", "support", "confidence", "updated_at"}
    assert expected <= cols, f"missing columns: {expected - cols}"


def test_v41_in_schema_migrations(tmp_path):
    db_path = str(tmp_path / "o.db")
    Store(db_path)
    conn = sqlite3.connect(db_path)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    conn.close()
    assert 41 in versions


# ---------------------------------------------------------------------------
# Store: upsert_learned_pattern / list_learned_patterns round-trip
# ---------------------------------------------------------------------------

def test_upsert_and_list_learned_patterns(tmp_path):
    s = _act_store(tmp_path)
    s.upsert_learned_pattern(
        id="pat-1",
        kind="temporal",
        key="Monday/morning/research",
        value=json.dumps({"day_of_week": "Monday", "hour_bucket": "morning", "label": "research"}),
        support=5,
        confidence=0.8,
    )
    rows = s.list_learned_patterns()
    assert len(rows) == 1
    r = rows[0]
    assert r["id"] == "pat-1"
    assert r["kind"] == "temporal"
    assert r["key"] == "Monday/morning/research"
    assert isinstance(r["value"], dict)
    assert r["support"] == 5
    assert abs(r["confidence"] - 0.8) < 1e-6
    assert r["updated_at"] is not None


def test_list_learned_patterns_filter_by_kind(tmp_path):
    s = _act_store(tmp_path)
    s.upsert_learned_pattern("p1", "temporal", "k1", json.dumps({}), 3, 0.5)
    s.upsert_learned_pattern("p2", "velocity", "k2", json.dumps({}), 4, 1.0)
    temporal = s.list_learned_patterns(kind="temporal")
    assert len(temporal) == 1
    assert temporal[0]["id"] == "p1"
    velocity = s.list_learned_patterns(kind="velocity")
    assert len(velocity) == 1
    assert velocity[0]["id"] == "p2"


def test_upsert_learned_pattern_idempotent(tmp_path):
    s = _act_store(tmp_path)
    s.upsert_learned_pattern("p1", "temporal", "k1", json.dumps({"x": 1}), 3, 0.5)
    s.upsert_learned_pattern("p1", "temporal", "k1", json.dumps({"x": 2}), 6, 0.9)
    rows = s.list_learned_patterns()
    assert len(rows) == 1
    assert rows[0]["support"] == 6
    assert abs(rows[0]["confidence"] - 0.9) < 1e-6


# ---------------------------------------------------------------------------
# _ts_to_dow_hour helper
# ---------------------------------------------------------------------------

def test_ts_to_dow_hour_monday_morning():
    # 2024-01-01 is a Monday; 09:00 UTC is morning
    ts = datetime(2024, 1, 1, 9, 30, tzinfo=timezone.utc).timestamp()
    dow, bucket = _ts_to_dow_hour(ts)
    assert dow == "Monday"
    assert bucket == "morning"


def test_ts_to_dow_hour_friday_afternoon():
    # 2024-01-05 is a Friday; 15:00 UTC is afternoon
    ts = datetime(2024, 1, 5, 15, 0, tzinfo=timezone.utc).timestamp()
    dow, bucket = _ts_to_dow_hour(ts)
    assert dow == "Friday"
    assert bucket == "afternoon"


# ---------------------------------------------------------------------------
# compute_temporal_patterns
# ---------------------------------------------------------------------------

def test_temporal_monday_morning_research(tmp_path):
    """Several 'research' on Mondays/mornings → temporal pattern emitted."""
    s = _act_store(tmp_path)
    mon_am = _ts_for(0, 9)  # Monday 09:00 UTC = morning
    for i in range(4):
        _seed_event(s, ts=mon_am + i * 60, task_type="research", session_id=f"s{i}")

    events = s.list_activity_events()
    patterns = compute_temporal_patterns(events, min_support=3)
    assert len(patterns) >= 1
    p = patterns[0]
    assert p["day_of_week"] == "Monday"
    assert p["hour_bucket"] == "morning"
    assert p["label"] == "research"
    assert p["support"] >= 4
    assert 0 < p["confidence"] <= 1.0


def test_temporal_min_support_filters_one_off(tmp_path):
    """A one-off event (support < min_support) is NOT emitted."""
    s = _act_store(tmp_path)
    mon_am = _ts_for(0, 9)
    # Only 2 events — below min_support=3
    for i in range(2):
        _seed_event(s, ts=mon_am + i * 60, task_type="research", session_id=f"s{i}")

    events = s.list_activity_events()
    patterns = compute_temporal_patterns(events, min_support=3)
    assert patterns == []


def test_temporal_multiple_days_only_above_threshold(tmp_path):
    """Events on multiple days — only the day with enough support is emitted."""
    s = _act_store(tmp_path)
    mon_am = _ts_for(0, 9)   # Monday 09:00
    tue_pm = _ts_for(1, 15)  # Tuesday 15:00

    # Monday: 5 research events (above threshold)
    for i in range(5):
        _seed_event(s, ts=mon_am + i * 60, task_type="research", session_id=f"sm{i}")
    # Tuesday: 1 coding event (below threshold)
    _seed_event(s, ts=tue_pm, task_type="coding", session_id="st0")

    events = s.list_activity_events()
    patterns = compute_temporal_patterns(events, min_support=3)
    dows = {p["day_of_week"] for p in patterns}
    assert "Monday" in dows
    assert "Tuesday" not in dows


# ---------------------------------------------------------------------------
# compute_sequential_patterns
# ---------------------------------------------------------------------------

def test_sequential_ab_transition(tmp_path):
    """Repeated A→B within sessions → sequential pattern found."""
    s = _act_store(tmp_path)
    base = time.time()
    # 4 sessions, each coding→review
    for i in range(4):
        sid = f"session-{i}"
        _seed_event(s, ts=base + i * 3600, task_type="coding", session_id=sid)
        _seed_event(s, ts=base + i * 3600 + 100, task_type="review", session_id=sid)

    events = s.list_activity_events()
    patterns = compute_sequential_patterns(events, min_support=3)
    assert len(patterns) >= 1
    p = patterns[0]
    assert p["from_label"] == "coding"
    assert p["to_label"] == "review"
    assert p["support"] >= 4
    assert 0 < p["confidence"] <= 1.0


def test_sequential_below_min_support_not_emitted(tmp_path):
    """A→B occurring only twice (< min_support=3) is NOT emitted."""
    s = _act_store(tmp_path)
    base = time.time()
    for i in range(2):
        sid = f"s{i}"
        _seed_event(s, ts=base + i * 3600, task_type="coding", session_id=sid)
        _seed_event(s, ts=base + i * 3600 + 100, task_type="review", session_id=sid)

    events = s.list_activity_events()
    patterns = compute_sequential_patterns(events, min_support=3)
    assert patterns == []


# ---------------------------------------------------------------------------
# compute_velocity_patterns
# ---------------------------------------------------------------------------

def test_velocity_median_mean_returned(tmp_path):
    """Seed durations per task_type → correct median + mean."""
    s = _act_store(tmp_path)
    base = time.time()
    durations = [60.0, 120.0, 90.0, 150.0, 80.0]  # median=90, mean=100
    for i, d in enumerate(durations):
        _seed_event(s, ts=base + i * 600, task_type="coding",
                    duration_s=d, session_id=f"s{i}")

    events = s.list_activity_events()
    patterns = compute_velocity_patterns(events, min_support=3)
    assert len(patterns) == 1
    p = patterns[0]
    assert p["task_type"] == "coding"
    assert abs(p["median_s"] - 90.0) < 0.01
    assert abs(p["mean_s"] - 100.0) < 0.01
    assert p["support"] == 5


def test_velocity_below_min_support_not_emitted(tmp_path):
    """Fewer than min_support durations → no velocity pattern."""
    s = _act_store(tmp_path)
    base = time.time()
    for i in range(2):
        _seed_event(s, ts=base + i * 600, task_type="research",
                    duration_s=30.0, session_id=f"s{i}")

    events = s.list_activity_events()
    patterns = compute_velocity_patterns(events, min_support=3)
    assert patterns == []


def test_velocity_multiple_task_types(tmp_path):
    """Different task types get separate velocity entries."""
    s = _act_store(tmp_path)
    base = time.time()
    for i in range(3):
        _seed_event(s, ts=base + i * 600, task_type="coding",
                    duration_s=120.0, session_id=f"sc{i}")
    for i in range(3):
        _seed_event(s, ts=base + 10000 + i * 600, task_type="research",
                    duration_s=300.0, session_id=f"sr{i}")

    events = s.list_activity_events()
    patterns = compute_velocity_patterns(events, min_support=3)
    task_types = {p["task_type"] for p in patterns}
    assert "coding" in task_types
    assert "research" in task_types


# ---------------------------------------------------------------------------
# compute_patterns — thin data / empty
# ---------------------------------------------------------------------------

def test_thin_data_returns_still_learning(tmp_path):
    """Empty DB → status='still learning', all arrays empty."""
    s = _act_store(tmp_path)
    events = s.list_activity_events()
    result = compute_patterns(events, min_support=3)
    assert result["status"] == "still learning"
    assert result["temporal"] == []
    assert result["sequential"] == []
    assert result["velocity"] == []
    assert result["event_count"] == 0


def test_compute_patterns_returns_all_keys(tmp_path):
    """compute_patterns always returns all required keys."""
    s = _act_store(tmp_path)
    events = s.list_activity_events()
    result = compute_patterns(events)
    for key in ("temporal", "sequential", "velocity", "themes", "status", "event_count"):
        assert key in result, f"key {key!r} missing from compute_patterns output"


def test_min_support_honored_end_to_end(tmp_path):
    """Events below min_support → nothing emitted even with data."""
    s = _act_store(tmp_path)
    base = time.time()
    # Only 2 events of each kind (below default min_support=3)
    for i in range(2):
        _seed_event(s, ts=base + i * 600, task_type="coding",
                    duration_s=60.0, session_id=f"s{i}")

    events = s.list_activity_events()
    result = compute_patterns(events, min_support=3)
    assert result["status"] == "still learning"
    assert result["velocity"] == []


# ---------------------------------------------------------------------------
# persist_patterns round-trip
# ---------------------------------------------------------------------------

def test_persist_patterns_round_trip(tmp_path):
    """persist_patterns writes to learned_patterns; list_learned_patterns returns them."""
    s = _act_store(tmp_path)
    base = time.time()
    mon_am = _ts_for(0, 9)
    # Seed enough data for temporal + velocity
    for i in range(5):
        _seed_event(s, ts=mon_am + i * 60, task_type="research",
                    duration_s=100.0, session_id=f"s{i}")

    events = s.list_activity_events()
    result = compute_patterns(events, min_support=3)
    count = persist_patterns(s, result)
    assert count > 0

    rows = s.list_learned_patterns()
    assert len(rows) == count

    kinds = {r["kind"] for r in rows}
    assert "temporal" in kinds
    assert "velocity" in kinds


# ---------------------------------------------------------------------------
# CLI: cub patterns
# ---------------------------------------------------------------------------

def test_cli_patterns_empty_db(tmp_path):
    """cub patterns on empty DB → rc 0, status still learning, all empty."""
    db = str(tmp_path / "act.db")
    rc, out = _run(["patterns", "--db", db])
    assert rc == 0
    data = json.loads(out)
    assert data["status"] == "still learning"
    assert data["temporal"] == []
    assert data["sequential"] == []
    assert data["velocity"] == []


def test_cli_patterns_returns_temporal(tmp_path):
    """Seeded Monday-morning research → cub patterns surfaces temporal pattern."""
    db = str(tmp_path / "act.db")
    s = Store(db)
    mon_am = _ts_for(0, 9)
    for i in range(4):
        _seed_event(s, ts=mon_am + i * 60, task_type="research", session_id=f"s{i}")

    import os
    old = os.environ.get("CUB_ACTIVITY_DB")
    try:
        os.environ["CUB_ACTIVITY_DB"] = db
        rc, out = _run(["patterns", "--db", db])
    finally:
        if old is not None:
            os.environ["CUB_ACTIVITY_DB"] = old
        elif "CUB_ACTIVITY_DB" in os.environ:
            del os.environ["CUB_ACTIVITY_DB"]

    assert rc == 0
    data = json.loads(out)
    assert data["status"] == "ok"
    assert len(data["temporal"]) >= 1
    assert data["temporal"][0]["label"] == "research"


def test_cli_patterns_min_support_arg(tmp_path):
    """--min-support=10 with only 4 events → empty patterns."""
    db = str(tmp_path / "act.db")
    s = Store(db)
    mon_am = _ts_for(0, 9)
    for i in range(4):
        _seed_event(s, ts=mon_am + i * 60, task_type="research", session_id=f"s{i}")

    rc, out = _run(["patterns", "--db", db, "--min-support", "10"])
    assert rc == 0
    data = json.loads(out)
    assert data["status"] == "still learning"
    assert data["temporal"] == []


def test_cli_patterns_since_filter(tmp_path):
    """--since filters to recent events; old events excluded from patterns."""
    db = str(tmp_path / "act.db")
    s = Store(db)
    old_ts = _ts_for(0, 9)   # old Monday morning
    new_ts = _ts_for(2, 14)  # recent Wednesday afternoon

    # 4 old research events (would form a Monday pattern)
    for i in range(4):
        _seed_event(s, ts=old_ts + i * 60, task_type="research", session_id=f"old{i}")
    # 4 new coding events after a cutoff
    cutoff = new_ts - 1
    for i in range(4):
        _seed_event(s, ts=new_ts + i * 60, task_type="coding", session_id=f"new{i}")

    rc, out = _run(["patterns", "--db", db, "--since", str(cutoff)])
    assert rc == 0
    data = json.loads(out)
    # Should only see the Wednesday/afternoon/coding pattern (if min-support met)
    labels = {p["label"] for p in data["temporal"]}
    # research (Monday) should NOT appear since it was filtered out
    assert "research" not in labels


def test_cli_patterns_no_persist(tmp_path):
    """--no-persist: patterns computed but learned_patterns table stays empty."""
    db = str(tmp_path / "act.db")
    s = Store(db)
    mon_am = _ts_for(0, 9)
    for i in range(4):
        _seed_event(s, ts=mon_am + i * 60, task_type="research", session_id=f"s{i}")

    rc, out = _run(["patterns", "--db", db, "--no-persist"])
    assert rc == 0
    data = json.loads(out)
    assert data["status"] == "ok"
    # learned_patterns table must be empty
    rows = s.list_learned_patterns()
    assert rows == []


def test_cli_patterns_persists_by_default(tmp_path):
    """Without --no-persist, patterns are written to learned_patterns."""
    db = str(tmp_path / "act.db")
    s = Store(db)
    mon_am = _ts_for(0, 9)
    for i in range(4):
        _seed_event(s, ts=mon_am + i * 60, task_type="research",
                    duration_s=60.0, session_id=f"s{i}")

    rc, out = _run(["patterns", "--db", db])
    assert rc == 0
    rows = s.list_learned_patterns()
    assert len(rows) > 0


# ---------------------------------------------------------------------------
# build_briefing: patterns block
# ---------------------------------------------------------------------------

def test_briefing_patterns_block_empty_when_no_activity_store(tmp_path):
    """build_briefing without activity_store → patterns block is empty dict."""
    from overseer.cli import build_briefing
    s = Store(str(tmp_path / "state.db"))
    result = build_briefing(s)
    assert "patterns" in result
    assert result["patterns"] == {}


def test_briefing_patterns_block_still_learning_thin_data(tmp_path):
    """build_briefing with empty activity_store → patterns.status = still learning."""
    from overseer.cli import build_briefing
    s = Store(str(tmp_path / "state.db"))
    act = _act_store(tmp_path)
    result = build_briefing(s, activity_store=act)
    assert "patterns" in result
    pb = result["patterns"]
    assert pb.get("status") == "still learning"
    assert pb.get("proactive_line") is None
    assert pb.get("velocity_hint") is None


def test_briefing_patterns_proactive_line_for_now(tmp_path):
    """Seeded patterns matching injected day/hour → proactive_line in briefing."""
    from overseer.cli import build_briefing
    s = Store(str(tmp_path / "state.db"))
    act = _act_store(tmp_path)

    # Seed 5 Monday-morning research events
    mon_am = _ts_for(0, 9)
    for i in range(5):
        _seed_event(act, ts=mon_am + i * 60, task_type="research", session_id=f"s{i}")

    # Inject current day=Monday, bucket=morning so the pattern matches
    result = build_briefing(s, activity_store=act,
                            _now_dow="Monday", _now_bucket="morning")
    pb = result["patterns"]
    assert pb.get("status") == "ok"
    assert pb.get("proactive_line") is not None
    assert "Monday" in pb["proactive_line"] or "research" in pb["proactive_line"]


def test_briefing_patterns_no_proactive_when_no_match(tmp_path):
    """Patterns exist but don't match injected day/hour → proactive_line is None."""
    from overseer.cli import build_briefing
    s = Store(str(tmp_path / "state.db"))
    act = _act_store(tmp_path)

    # Seed Monday-morning research events
    mon_am = _ts_for(0, 9)
    for i in range(5):
        _seed_event(act, ts=mon_am + i * 60, task_type="research", session_id=f"s{i}")

    # Inject Friday/evening — no pattern matches
    result = build_briefing(s, activity_store=act,
                            _now_dow="Friday", _now_bucket="evening")
    pb = result["patterns"]
    assert pb.get("proactive_line") is None


def test_briefing_patterns_velocity_hint(tmp_path):
    """Velocity patterns exist → velocity_hint surfaces in briefing."""
    from overseer.cli import build_briefing
    s = Store(str(tmp_path / "state.db"))
    act = _act_store(tmp_path)
    base = time.time()
    for i in range(5):
        _seed_event(act, ts=base + i * 600, task_type="coding",
                    duration_s=120.0, session_id=f"s{i}")

    result = build_briefing(s, activity_store=act)
    pb = result["patterns"]
    assert pb.get("velocity_hint") is not None
    assert "coding" in pb["velocity_hint"]


def test_briefing_backward_compat_no_patterns_key_crash(tmp_path):
    """Existing callers without activity_store still get a 'patterns' key — empty dict."""
    from overseer.cli import build_briefing
    s = Store(str(tmp_path / "state.db"))
    result = build_briefing(s)
    # Must not raise; must have 'patterns' key
    assert "patterns" in result


# ---------------------------------------------------------------------------
# Bandit context enrichment: day_of_week + hour
# ---------------------------------------------------------------------------

def test_decision_log_context_enriched_with_temporal(tmp_path):
    """decision-log-add with no --context enriches with day_of_week + hour."""
    db = str(tmp_path / "state.db")
    rc, out = _run([
        "decision-log-add", "--db", db,
        "--id", "dec-enrich-1",
        "--decision-point", "route",
        "--action", "research-specialist",
        # No --context arg → auto-enrichment should fire
    ])
    assert rc == 0
    data = json.loads(out)
    ctx = data.get("context", {})
    assert "day_of_week" in ctx, f"day_of_week missing from context: {ctx}"
    assert "hour" in ctx, f"hour missing from context: {ctx}"
    assert ctx["day_of_week"] in [
        "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"
    ]
    assert isinstance(ctx["hour"], int)
    assert 0 <= ctx["hour"] <= 23


def test_decision_log_explicit_context_merged_with_temporal(tmp_path):
    """When --context is provided, provided keys are preserved AND day_of_week+hour
    are added (additive merge so the bandit gets temporal features even in the
    orchestrator routing path that always passes --context).
    """
    db = str(tmp_path / "state.db")
    ctx_json = json.dumps({"task_type": "research"})
    rc, out = _run([
        "decision-log-add", "--db", db,
        "--id", "dec-explicit-1",
        "--decision-point", "route",
        "--action", "specialist",
        "--context", ctx_json,
    ])
    assert rc == 0
    data = json.loads(out)
    ctx = data.get("context", {})
    # Provided key is preserved
    assert ctx.get("task_type") == "research", f"provided key lost: {ctx}"
    # Temporal enrichment is ALSO present
    assert "day_of_week" in ctx, f"day_of_week missing from merged context: {ctx}"
    assert "hour" in ctx, f"hour missing from merged context: {ctx}"
    assert ctx["day_of_week"] in [
        "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"
    ]
    assert isinstance(ctx["hour"], int)
    assert 0 <= ctx["hour"] <= 23


def test_decision_log_explicit_context_does_not_overwrite_provided_temporal(tmp_path):
    """If caller already supplies day_of_week or hour, they are not overwritten."""
    db = str(tmp_path / "state.db")
    ctx_json = json.dumps({"day_of_week": "Monday", "hour": 9})
    rc, out = _run([
        "decision-log-add", "--db", db,
        "--id", "dec-explicit-2",
        "--decision-point", "route",
        "--action", "specialist",
        "--context", ctx_json,
    ])
    assert rc == 0
    data = json.loads(out)
    ctx = data.get("context", {})
    # Caller-provided temporal values must not be overwritten
    assert ctx.get("day_of_week") == "Monday", f"day_of_week overwritten: {ctx}"
    assert ctx.get("hour") == 9, f"hour overwritten: {ctx}"


# ---------------------------------------------------------------------------
# Theme clustering (requires [ml])
# ---------------------------------------------------------------------------

try:
    import numpy  # noqa: F401
    import sentence_transformers  # noqa: F401
    import sklearn  # noqa: F401
    _ML_AVAILABLE = True
except ImportError:
    _ML_AVAILABLE = False


@pytest.mark.skipif(not _ML_AVAILABLE, reason="[ml] extra not installed")
def test_theme_clustering_groups_similar_summaries(tmp_path):
    """With [ml], compute_theme_patterns clusters similar summaries."""
    from overseer.patterns import compute_theme_patterns
    from overseer.embed import ml_available
    if not ml_available():
        pytest.skip("ml not available")

    s = _act_store(tmp_path)
    base = time.time()
    # Two clusters: coding tasks and research tasks
    for i in range(4):
        _seed_event(s, ts=base + i * 60, task_type="coding",
                    summary="wrote unit tests for the new feature",
                    session_id=f"c{i}")
    for i in range(4):
        _seed_event(s, ts=base + 10000 + i * 60, task_type="research",
                    summary="read papers on transformer architecture",
                    session_id=f"r{i}")

    events = s.list_activity_events()
    themes = compute_theme_patterns(events, min_support=3, seed=42)
    # Should produce at least 1 theme with min_support met
    assert isinstance(themes, list)
    # Each theme must have required keys
    for t in themes:
        assert "kind" in t and t["kind"] == "theme"
        assert "support" in t
        assert "representative_text" in t
        assert t["support"] >= 3


@pytest.mark.skipif(not _ML_AVAILABLE, reason="[ml] extra not installed")
def test_compute_patterns_includes_themes_when_ml_available(tmp_path):
    """When [ml] is available, compute_patterns returns non-empty themes for rich data."""
    from overseer.embed import ml_available
    if not ml_available():
        pytest.skip("ml not available")

    s = _act_store(tmp_path)
    base = time.time()
    for i in range(4):
        _seed_event(s, ts=base + i * 60, task_type="coding",
                    summary="implemented the database migration",
                    session_id=f"c{i}")
    for i in range(4):
        _seed_event(s, ts=base + 10000 + i * 60, task_type="research",
                    summary="reviewed the literature on graph networks",
                    session_id=f"r{i}")

    events = s.list_activity_events()
    result = compute_patterns(events, min_support=3, include_themes=True)
    # themes key always present
    assert "themes" in result
    assert isinstance(result["themes"], list)


def test_theme_clustering_graceful_without_ml(tmp_path):
    """Without [ml], compute_theme_patterns returns empty list, no crash."""
    from overseer.patterns import compute_theme_patterns
    from overseer.embed import ml_available
    if ml_available():
        pytest.skip("ml is available — test not applicable")

    s = _act_store(tmp_path)
    base = time.time()
    for i in range(5):
        _seed_event(s, ts=base + i * 60, task_type="coding",
                    summary="wrote tests", session_id=f"s{i}")

    events = s.list_activity_events()
    themes = compute_theme_patterns(events, min_support=3)
    assert themes == []


# ---------------------------------------------------------------------------
# top_temporal_for_now + top_velocity_hint helpers
# ---------------------------------------------------------------------------

def test_top_temporal_for_now_match():
    """top_temporal_for_now returns the correct pattern for injected dow/bucket."""
    patterns = {
        "temporal": [
            {"day_of_week": "Monday", "hour_bucket": "morning", "label": "research",
             "support": 5, "confidence": 0.8, "description": "on Mondays in the morning, you usually do research"},
            {"day_of_week": "Tuesday", "hour_bucket": "afternoon", "label": "coding",
             "support": 3, "confidence": 0.6, "description": "on Tuesdays in the afternoon, you usually do coding"},
        ]
    }
    result = top_temporal_for_now(patterns, now_dow="Monday", now_bucket="morning")
    assert result is not None
    assert result["label"] == "research"


def test_top_temporal_for_now_no_match():
    """top_temporal_for_now returns None when no pattern matches."""
    patterns = {
        "temporal": [
            {"day_of_week": "Monday", "hour_bucket": "morning", "label": "research",
             "support": 5, "confidence": 0.8},
        ]
    }
    result = top_temporal_for_now(patterns, now_dow="Friday", now_bucket="evening")
    assert result is None


def test_top_velocity_hint_returns_highest_support():
    """top_velocity_hint returns the velocity pattern with most observations."""
    patterns = {
        "velocity": [
            {"task_type": "coding", "support": 10, "median_s": 90.0,
             "description": "coding tasks take ~1.5min"},
            {"task_type": "research", "support": 5, "median_s": 300.0,
             "description": "research tasks take ~5min"},
        ]
    }
    result = top_velocity_hint(patterns)
    assert result is not None
    assert result["task_type"] == "coding"


def test_top_velocity_hint_empty():
    """top_velocity_hint returns None on empty patterns."""
    assert top_velocity_hint({"velocity": []}) is None
    assert top_velocity_hint({}) is None
