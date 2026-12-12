# tests/test_cli_crosscheck.py
import json
import sqlite3
import pathlib
from overseer.store import Store
from tests.test_cli_core import _run


def test_v8_crosscheck_table_columns_present(tmp_path):
    """Migration v8 must create the crosscheck table with all required columns."""
    db = str(tmp_path / "o.db")
    Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(crosscheck)")}
    assert {"id", "task_context", "artifact", "reviewer_verdict", "critic_verdict",
            "agree", "divergence_note", "created_at"} <= cols


def test_crosscheck_record_matching_verdicts_agree_true(tmp_path):
    """crosscheck-record with same reviewer and critic verdict → agree=1."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "crosscheck-record", "--db", db,
        "--id", "cc1",
        "--task-context", "build X",
        "--artifact", "diff here",
        "--reviewer-verdict", "done",
        "--critic-verdict", "done",
    ])
    assert rc == 0
    result = json.loads(out)
    assert result["id"] == "cc1"
    assert result["agree"] is True  # JSON bool

    # Verify in DB
    row = sqlite3.connect(db).execute("SELECT agree FROM crosscheck WHERE id='cc1'").fetchone()
    assert row[0] == 1


def test_crosscheck_record_differing_verdicts_agree_false(tmp_path):
    """crosscheck-record with different reviewer and critic verdicts → agree=0."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "crosscheck-record", "--db", db,
        "--id", "cc2",
        "--task-context", "build Y",
        "--artifact", "some diff",
        "--reviewer-verdict", "done",
        "--critic-verdict", "improving",
        "--divergence-note", "reviewer sees done, critic sees room to improve",
    ])
    assert rc == 0
    result = json.loads(out)
    assert result["id"] == "cc2"
    assert result["agree"] is False  # JSON bool

    row = sqlite3.connect(db).execute("SELECT agree FROM crosscheck WHERE id='cc2'").fetchone()
    assert row[0] == 0


def test_crosscheck_list_returns_rows(tmp_path):
    """crosscheck-list returns all recorded rows."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "a1", "--task-context", "t1",
          "--artifact", "art1", "--reviewer-verdict", "done", "--critic-verdict", "done"])
    _run(["crosscheck-record", "--db", db, "--id", "a2", "--task-context", "t2",
          "--artifact", "art2", "--reviewer-verdict", "done", "--critic-verdict", "improving"])

    rc, out = _run(["crosscheck-list", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 2
    ids = {r["id"] for r in rows}
    assert ids == {"a1", "a2"}


def test_crosscheck_list_disagreements_only(tmp_path):
    """crosscheck-list --disagreements returns only rows where agree=0."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "b1", "--task-context", "t1",
          "--artifact", "art1", "--reviewer-verdict", "done", "--critic-verdict", "done"])
    _run(["crosscheck-record", "--db", db, "--id", "b2", "--task-context", "t2",
          "--artifact", "art2", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-record", "--db", db, "--id", "b3", "--task-context", "t3",
          "--artifact", "art3", "--reviewer-verdict", "improving", "--critic-verdict", "improving"])

    rc, out = _run(["crosscheck-list", "--db", db, "--disagreements"])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1
    assert rows[0]["id"] == "b2"
    assert rows[0]["agree"] == 0


# ── T1 adjudication tests ────────────────────────────────────────────────────

def test_v9_outcome_lesson_columns_present(tmp_path):
    """Migration v9 must add outcome and lesson columns to crosscheck."""
    db = str(tmp_path / "o.db")
    Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(crosscheck)")}
    assert "outcome" in cols
    assert "lesson" in cols


def test_crosscheck_adjudicate_sets_outcome_and_lesson(tmp_path):
    """crosscheck-adjudicate updates outcome and lesson; crosscheck-list reflects them."""
    db = str(tmp_path / "o.db")
    Store(db)
    # Insert a disagreement row
    _run(["crosscheck-record", "--db", db, "--id", "adj1", "--task-context", "t1",
          "--artifact", "art1", "--reviewer-verdict", "done", "--critic-verdict", "improving",
          "--divergence-note", "they differ"])

    rc, out = _run([
        "crosscheck-adjudicate", "--db", db,
        "--id", "adj1",
        "--outcome", "critic_right",
        "--lesson", "trust the critic more here",
    ])
    assert rc == 0
    result = json.loads(out)
    assert result["id"] == "adj1"
    assert result["outcome"] == "critic_right"

    # Verify via list
    rc2, out2 = _run(["crosscheck-list", "--db", db])
    assert rc2 == 0
    rows = json.loads(out2)
    row = next(r for r in rows if r["id"] == "adj1")
    assert row["outcome"] == "critic_right"
    assert row["lesson"] == "trust the critic more here"


def test_crosscheck_adjudicate_invalid_outcome_returns_rc1(tmp_path):
    """crosscheck-adjudicate with invalid --outcome value exits rc=1."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "inv1", "--task-context", "t",
          "--artifact", "a", "--reviewer-verdict", "done", "--critic-verdict", "done"])

    rc, out = _run([
        "crosscheck-adjudicate", "--db", db,
        "--id", "inv1",
        "--outcome", "bogus",
    ])
    assert rc == 1


def test_crosscheck_list_unadjudicated_only(tmp_path):
    """crosscheck-list --unadjudicated returns only rows where outcome IS NULL."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "u1", "--task-context", "t1",
          "--artifact", "a1", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-record", "--db", db, "--id", "u2", "--task-context", "t2",
          "--artifact", "a2", "--reviewer-verdict", "done", "--critic-verdict", "done"])
    # Adjudicate u2
    _run(["crosscheck-adjudicate", "--db", db, "--id", "u2", "--outcome", "original_right"])

    rc, out = _run(["crosscheck-list", "--db", db, "--unadjudicated"])
    assert rc == 0
    rows = json.loads(out)
    ids = {r["id"] for r in rows}
    assert "u1" in ids
    assert "u2" not in ids


def test_crosscheck_list_outcome_filter(tmp_path):
    """crosscheck-list --outcome critic_right returns only rows with that outcome."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "o1", "--task-context", "t1",
          "--artifact", "a1", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-record", "--db", db, "--id", "o2", "--task-context", "t2",
          "--artifact", "a2", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-record", "--db", db, "--id", "o3", "--task-context", "t3",
          "--artifact", "a3", "--reviewer-verdict", "done", "--critic-verdict", "done"])
    _run(["crosscheck-adjudicate", "--db", db, "--id", "o1", "--outcome", "critic_right"])
    _run(["crosscheck-adjudicate", "--db", db, "--id", "o2", "--outcome", "original_right"])
    _run(["crosscheck-adjudicate", "--db", db, "--id", "o3", "--outcome", "productive"])

    rc, out = _run(["crosscheck-list", "--db", db, "--outcome", "critic_right"])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1
    assert rows[0]["id"] == "o1"


# ── Fix 1: adjudication queue shows only diverged+unadjudicated ─────────────

def test_crosscheck_list_disagreements_and_unadjudicated_excludes_agreeing(tmp_path):
    """crosscheck-list --disagreements --unadjudicated must exclude agreeing rows even if unadjudicated."""
    db = str(tmp_path / "o.db")
    Store(db)
    # agreeing row — outcome NULL forever, agree=1
    _run(["crosscheck-record", "--db", db, "--id", "ag1", "--task-context", "t1",
          "--artifact", "a1", "--reviewer-verdict", "done", "--critic-verdict", "done"])
    # diverging row — agree=0, unadjudicated
    _run(["crosscheck-record", "--db", db, "--id", "dv1", "--task-context", "t2",
          "--artifact", "a2", "--reviewer-verdict", "done", "--critic-verdict", "improving",
          "--divergence-note", "they differ"])

    rc, out = _run(["crosscheck-list", "--db", db, "--disagreements", "--unadjudicated"])
    assert rc == 0
    rows = json.loads(out)
    ids = {r["id"] for r in rows}
    # agreeing row must not appear
    assert "ag1" not in ids
    # diverging unadjudicated row must appear
    assert "dv1" in ids


def test_crosscheck_list_disagreements_and_unadjudicated_excludes_adjudicated(tmp_path):
    """crosscheck-list --disagreements --unadjudicated must exclude already-adjudicated divergences."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "dv2", "--task-context", "t1",
          "--artifact", "a1", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-adjudicate", "--db", db, "--id", "dv2", "--outcome", "original_right"])

    rc, out = _run(["crosscheck-list", "--db", db, "--disagreements", "--unadjudicated"])
    assert rc == 0
    rows = json.loads(out)
    assert not any(r["id"] == "dv2" for r in rows)


# ── Fix 2: adjudicate_crosscheck not-found → rc=1 ────────────────────────────

def test_crosscheck_adjudicate_nonexistent_id_returns_rc1(tmp_path):
    """crosscheck-adjudicate with an unknown --id exits rc=1 (silent no-op bug fixed)."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run([
        "crosscheck-adjudicate", "--db", db,
        "--id", "nonexistent-id-xyz",
        "--outcome", "critic_right",
    ])
    assert rc == 1


# ── v11 distilled_at / crosscheck-mark-distilled tests ───────────────────────

def test_v11_distilled_at_column_present(tmp_path):
    """Migration v11 must add distilled_at column to crosscheck."""
    db = str(tmp_path / "o.db")
    Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(crosscheck)")}
    assert "distilled_at" in cols


def test_crosscheck_mark_distilled_sets_distilled_at(tmp_path):
    """crosscheck-mark-distilled sets distilled_at on the row; returned JSON includes it."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "d1", "--task-context", "t1",
          "--artifact", "a1", "--reviewer-verdict", "done", "--critic-verdict", "improving"])

    # distilled_at should be NULL before marking
    row = sqlite3.connect(db).execute("SELECT distilled_at FROM crosscheck WHERE id='d1'").fetchone()
    assert row[0] is None

    rc, out = _run(["crosscheck-mark-distilled", "--db", db, "--id", "d1"])
    assert rc == 0
    result = json.loads(out)
    assert result["id"] == "d1"
    assert result["distilled_at"] is not None

    # Verify DB was updated
    row = sqlite3.connect(db).execute("SELECT distilled_at FROM crosscheck WHERE id='d1'").fetchone()
    assert row[0] is not None


def test_crosscheck_mark_distilled_unknown_id_returns_rc1(tmp_path):
    """crosscheck-mark-distilled with unknown --id exits rc=1."""
    db = str(tmp_path / "o.db")
    Store(db)

    rc, out = _run(["crosscheck-mark-distilled", "--db", db, "--id", "nonexistent-xyz"])
    assert rc == 1


def test_crosscheck_list_not_distilled_excludes_distilled_rows(tmp_path):
    """crosscheck-list --outcome critic_right --not-distilled excludes rows with distilled_at set."""
    db = str(tmp_path / "o.db")
    Store(db)
    # Two critic_right rows
    _run(["crosscheck-record", "--db", db, "--id", "cr1", "--task-context", "t1",
          "--artifact", "a1", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-record", "--db", db, "--id", "cr2", "--task-context", "t2",
          "--artifact", "a2", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-adjudicate", "--db", db, "--id", "cr1", "--outcome", "critic_right"])
    _run(["crosscheck-adjudicate", "--db", db, "--id", "cr2", "--outcome", "critic_right"])

    # Mark cr1 as distilled
    rc, _ = _run(["crosscheck-mark-distilled", "--db", db, "--id", "cr1"])
    assert rc == 0

    # --not-distilled should exclude cr1 (distilled) and return only cr2
    rc, out = _run(["crosscheck-list", "--db", db, "--outcome", "critic_right", "--not-distilled"])
    assert rc == 0
    rows = json.loads(out)
    ids = {r["id"] for r in rows}
    assert "cr1" not in ids
    assert "cr2" in ids


def test_crosscheck_list_not_distilled_empty_after_all_marked(tmp_path):
    """After marking all critic_right rows distilled, re-pull returns []."""
    db = str(tmp_path / "o.db")
    Store(db)
    _run(["crosscheck-record", "--db", db, "--id", "e1", "--task-context", "t1",
          "--artifact", "a1", "--reviewer-verdict", "done", "--critic-verdict", "improving"])
    _run(["crosscheck-adjudicate", "--db", db, "--id", "e1", "--outcome", "critic_right"])
    _run(["crosscheck-mark-distilled", "--db", db, "--id", "e1"])

    rc, out = _run(["crosscheck-list", "--db", db, "--outcome", "critic_right", "--not-distilled"])
    assert rc == 0
    rows = json.loads(out)
    assert rows == []


def test_skill_l0_uses_not_distilled_and_mark_distilled():
    """Structural: SKILL.md L0 must use --not-distilled flag and crosscheck-mark-distilled."""
    skill_path = (
        pathlib.Path(__file__).parent.parent
        / "cub" / "skills" / "cub-reviewer-intelligence" / "SKILL.md"
    )
    text = skill_path.read_text()
    # L0 pull must use --not-distilled
    assert "--not-distilled" in text
    # L0 must call crosscheck-mark-distilled
    assert "crosscheck-mark-distilled" in text
