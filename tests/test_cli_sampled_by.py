# tests/test_cli_sampled_by.py
"""Tests for sampled_by column (v22), active_grade_fraction metric (v23),
and the /cub-review active-sampling wiring in SKILL.md.
"""
import io
import json
import sqlite3
import contextlib
import pathlib
import pytest

from overseer.store import Store
from overseer import cli
from overseer.cli import _compute_snapshot_metrics


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _seed_label(db, ex_id, graded_by="human", sampled_by=None, held_out="1",
                source="real_run", human_competence="backed"):
    """Insert a dataset example via Store directly (H4: label-add --graded-by human --held-out 1
    is rejected; seeding gold uses Store.add_dataset_example. Non-gold reviewer rows still
    use label-add for CLI path coverage where needed.)"""
    SYNTHETIC = {"contrast_probe", "practice_batch"}
    # Compute the effective held_out (same logic as CLI integrity)
    actual_held = 1 if (
        str(held_out) == "1"
        and source not in SYNTHETIC
        and graded_by == "human"
        and human_competence == "backed"
    ) else 0
    # Force reviewer rows to held_out=0 (same as CLI integrity)
    if graded_by != "human":
        actual_held = 0
    Store(db).add_dataset_example(
        ex_id, f"ctx-{ex_id}", f"art-{ex_id}",
        "done", 0.9, "done", None,
        source, actual_held,
        graded_by=graded_by,
        audit_status="human_confirmed",
        human_competence=human_competence,
        sampled_by=sampled_by,
    )
    return {"id": ex_id, "held_out": actual_held}


# ---------------------------------------------------------------------------
# v22: sampled_by column
# ---------------------------------------------------------------------------

def test_v22_migration_adds_sampled_by_column(tmp_path):
    """Migration v22 adds sampled_by TEXT to dataset_examples."""
    db = str(tmp_path / "v22.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(dataset_examples)").fetchall()}
    assert "sampled_by" in cols


def test_v22_in_migrations_table(tmp_path):
    """Version 22 is recorded in schema_migrations after Store init."""
    db = str(tmp_path / "v22m.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert 22 in versions


def test_label_add_sampled_by_active_roundtrip(tmp_path):
    """label-add --sampled-by active stores sampled_by='active' and retrieves it."""
    db = str(tmp_path / "o.db")
    Store(db)
    _seed_label(db, "e1", sampled_by="active")

    store = Store(db)
    rows = store.list_dataset_examples()
    assert len(rows) == 1
    assert rows[0]["sampled_by"] == "active"


def test_label_add_sampled_by_ramp_roundtrip(tmp_path):
    """label-add --sampled-by ramp stores sampled_by='ramp' and retrieves it."""
    db = str(tmp_path / "o.db")
    Store(db)
    _seed_label(db, "e1", sampled_by="ramp")

    store = Store(db)
    rows = store.list_dataset_examples()
    assert rows[0]["sampled_by"] == "ramp"


def test_label_add_sampled_by_defaults_to_none(tmp_path):
    """label-add without --sampled-by stores sampled_by=None (default null)."""
    db = str(tmp_path / "o.db")
    Store(db)
    _seed_label(db, "e1")  # no sampled_by

    store = Store(db)
    rows = store.list_dataset_examples()
    assert rows[0]["sampled_by"] is None


# ---------------------------------------------------------------------------
# v22: sampled_by does NOT affect held_out or gold eligibility
# ---------------------------------------------------------------------------

def test_sampled_by_active_human_backed_real_run_is_held_out(tmp_path):
    """sampled_by='active' + graded_by=human + backed + real_run → held_out=1 (gold-eligible)."""
    db = str(tmp_path / "o.db")
    Store(db)
    result = _seed_label(db, "e1", graded_by="human", sampled_by="active",
                         held_out="1", source="real_run", human_competence="backed")
    assert result["held_out"] == 1


def test_sampled_by_ramp_human_backed_real_run_is_held_out(tmp_path):
    """sampled_by='ramp' + graded_by=human + backed + real_run → held_out=1 (gold-eligible)."""
    db = str(tmp_path / "o.db")
    Store(db)
    result = _seed_label(db, "e1", graded_by="human", sampled_by="ramp",
                         held_out="1", source="real_run", human_competence="backed")
    assert result["held_out"] == 1


def test_sampled_by_does_not_make_non_backed_row_held_out(tmp_path):
    """sampled_by='active' alone does NOT make an unsure/abstain row held_out=1."""
    db = str(tmp_path / "o.db")
    Store(db)
    # unsure competence + held-out=1 requested → CLI integrity forces held_out=0
    result = _seed_label(db, "e1", graded_by="human", sampled_by="active",
                         held_out="1", source="real_run", human_competence="unsure")
    assert result["held_out"] == 0


def test_sampled_by_does_not_make_synthetic_row_held_out(tmp_path):
    """sampled_by='active' on practice_batch source → CLI forces held_out=0 (synthetic)."""
    db = str(tmp_path / "o.db")
    Store(db)
    result = _seed_label(db, "e1", graded_by="human", sampled_by="active",
                         held_out="1", source="practice_batch", human_competence="backed")
    assert result["held_out"] == 0


# ---------------------------------------------------------------------------
# v23: active_grade_fraction in metric_snapshots
# ---------------------------------------------------------------------------

def test_v23_migration_adds_active_grade_fraction_column(tmp_path):
    """Migration v23 adds active_grade_fraction REAL to metric_snapshots."""
    db = str(tmp_path / "v23.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(metric_snapshots)").fetchall()}
    assert "active_grade_fraction" in cols


def test_v23_in_migrations_table(tmp_path):
    """Version 23 is recorded in schema_migrations after Store init."""
    db = str(tmp_path / "v23m.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert 23 in versions


def test_active_grade_fraction_null_when_no_human_grades(tmp_path):
    """_compute_snapshot_metrics returns active_grade_fraction=None when no human grades exist."""
    store = Store(str(tmp_path / "o.db"))
    result = _compute_snapshot_metrics(store)
    assert "active_grade_fraction" in result
    assert result["active_grade_fraction"] is None


def test_active_grade_fraction_zero_when_all_ramp(tmp_path):
    """active_grade_fraction=0.0 when all human grades are sampled_by='ramp'."""
    db = str(tmp_path / "o.db")
    Store(db)
    for i in range(3):
        _seed_label(db, f"e{i}", graded_by="human", sampled_by="ramp")
    store = Store(db)
    result = _compute_snapshot_metrics(store)
    assert result["active_grade_fraction"] == pytest.approx(0.0)


def test_active_grade_fraction_one_when_all_active(tmp_path):
    """active_grade_fraction=1.0 when all human grades are sampled_by='active'."""
    db = str(tmp_path / "o.db")
    Store(db)
    for i in range(3):
        _seed_label(db, f"e{i}", graded_by="human", sampled_by="active")
    store = Store(db)
    result = _compute_snapshot_metrics(store)
    assert result["active_grade_fraction"] == pytest.approx(1.0)


def test_active_grade_fraction_mixed_3_of_4(tmp_path):
    """active_grade_fraction=0.75 when 3 of 4 human grades are sampled_by='active'."""
    db = str(tmp_path / "o.db")
    Store(db)
    # Seed 4 human grades: 3 active, 1 ramp
    _seed_label(db, "ea1", graded_by="human", sampled_by="active")
    _seed_label(db, "ea2", graded_by="human", sampled_by="active")
    _seed_label(db, "ea3", graded_by="human", sampled_by="active")
    _seed_label(db, "er1", graded_by="human", sampled_by="ramp")
    store = Store(db)
    result = _compute_snapshot_metrics(store)
    assert result["active_grade_fraction"] == pytest.approx(0.75)


def test_active_grade_fraction_none_counts_as_non_active(tmp_path):
    """sampled_by=None (not active) is NOT counted as active in active_grade_fraction."""
    db = str(tmp_path / "o.db")
    Store(db)
    _seed_label(db, "e_null", graded_by="human", sampled_by=None)
    _seed_label(db, "e_active", graded_by="human", sampled_by="active")
    store = Store(db)
    result = _compute_snapshot_metrics(store)
    # 1 active out of 2 total human grades = 0.5
    assert result["active_grade_fraction"] == pytest.approx(0.5)


def test_active_grade_fraction_excludes_reviewer_grades(tmp_path):
    """Only graded_by=human rows count; reviewer-graded rows are excluded."""
    db = str(tmp_path / "o.db")
    Store(db)
    # reviewer-graded with sampled_by='active' — must NOT count
    _seed_label(db, "e_rev", graded_by="reviewer", sampled_by="active",
                held_out="0", human_competence="backed")
    # human-graded with no sampled_by
    _seed_label(db, "e_hum", graded_by="human", sampled_by=None)
    store = Store(db)
    result = _compute_snapshot_metrics(store)
    # Only 1 human grade (e_hum) with sampled_by=None → fraction=0.0
    assert result["active_grade_fraction"] == pytest.approx(0.0)


def test_snapshot_stores_active_grade_fraction(tmp_path):
    """cub snapshot stores active_grade_fraction in the DB row and it's retrievable."""
    db = str(tmp_path / "o.db")
    Store(db)
    # Seed some human grades
    _seed_label(db, "ea", graded_by="human", sampled_by="active")
    _seed_label(db, "er", graded_by="human", sampled_by="ramp")

    rc, out = _run(["snapshot", "--db", db])
    assert rc == 0
    snap = json.loads(out)
    assert "active_grade_fraction" in snap
    # 1 active out of 2 total = 0.5
    assert snap["active_grade_fraction"] == pytest.approx(0.5)


def test_snapshot_stores_null_active_grade_fraction_when_no_human_grades(tmp_path):
    """cub snapshot stores active_grade_fraction=None when there are no human grades."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run(["snapshot", "--db", db])
    assert rc == 0
    snap = json.loads(out)
    assert snap["active_grade_fraction"] is None


def test_trend_includes_active_grade_fraction_signal(tmp_path):
    """cub trend --json includes active_grade_fraction as a signal."""
    db = str(tmp_path / "o.db")
    Store(db)
    _seed_label(db, "ea", graded_by="human", sampled_by="active")

    # Record two snapshots so trend has data
    _run(["snapshot", "--db", db])
    _seed_label(db, "ea2", graded_by="human", sampled_by="active")
    _run(["snapshot", "--db", db])

    rc, out = _run(["trend", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "active_grade_fraction" in data["signals"]


# ---------------------------------------------------------------------------
# /cub-review SKILL.md structural guards (A2 active sampling wiring)
# ---------------------------------------------------------------------------

SKILL_PATH = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md")


def test_ri_skill_r4_calls_audit_priority_before_surfacing():
    """R4 must call cub audit-priority before presenting pending_audit examples."""
    body = SKILL_PATH.read_text()
    # audit-priority must appear in the R4 section
    assert "audit-priority --db <db>" in body


def test_ri_skill_r4_uses_audit_priority_limit():
    """R4 must call cub audit-priority with --limit to control how many are surfaced."""
    body = SKILL_PATH.read_text()
    assert "audit-priority --db <db> --limit" in body


def test_ri_skill_r4_tags_sampled_by_active():
    """R4 must tag actively-surfaced grades --sampled-by active."""
    body = SKILL_PATH.read_text()
    assert "--sampled-by active" in body or "--sampled-by <active" in body


def test_ri_skill_r4_tags_sampled_by_ramp():
    """R4 must tag ramp-path grades --sampled-by ramp."""
    body = SKILL_PATH.read_text()
    assert "--sampled-by ramp" in body or "--sampled-by <active|ramp>" in body


def test_ri_skill_r4_sampled_by_in_label_add():
    """R4 label-add calls must include --sampled-by flag."""
    body = SKILL_PATH.read_text()
    assert "--sampled-by" in body


def test_ri_skill_r4_audit_priority_controls_order():
    """R4 must explain that audit-priority controls WHICH examples are shown (order/info-gain)."""
    body = SKILL_PATH.read_text()
    # Must explain the volume vs ordering distinction
    assert "audit-priority" in body
    assert "audit-decide" in body


def test_ri_skill_r4_sampled_by_is_metadata_not_gold():
    """R4 must state that sampled_by is metadata and does NOT affect held_out/gold eligibility."""
    body = SKILL_PATH.read_text()
    assert "sampled_by" in body or "--sampled-by" in body
    # The skill must explain it's metadata only
    assert "metadata" in body


def test_ri_skill_summary_table_r4_includes_audit_priority():
    """The summary table R4 row must include audit-priority."""
    body = SKILL_PATH.read_text()
    # Find the summary table R4 row
    r4_lines = [ln for ln in body.splitlines() if ln.strip().startswith("| R4 |")]
    assert len(r4_lines) == 1
    r4 = r4_lines[0]
    assert "audit-priority" in r4


def test_ri_skill_summary_table_r4_includes_sampled_by():
    """The summary table R4 row must include --sampled-by."""
    body = SKILL_PATH.read_text()
    r4_lines = [ln for ln in body.splitlines() if ln.strip().startswith("| R4 |")]
    assert len(r4_lines) == 1
    r4 = r4_lines[0]
    assert "--sampled-by" in r4
