# tests/test_cli_eval.py
"""
Tests for the versioned eval-set feature (migration v20).

Key integrity rule: only human+backed+non-synthetic gold enters eval_items.
"""
import json
import sqlite3

import pytest

from overseer.store import Store
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _seed_gold_row(store, id, source="real_run", graded_by="human",
                   human_competence="backed", held_out=1,
                   task_context="ctx", artifact="art", human_label="done"):
    """Insert a dataset_examples row directly via the store method."""
    store.add_dataset_example(
        id, task_context, artifact,
        "done", 0.9,
        human_label, None, source,
        held_out,
        graded_by=graded_by,
        human_competence=human_competence,
    )


# ---------------------------------------------------------------------------
# 1. Migration v20: tables present
# ---------------------------------------------------------------------------

def test_v20_tables_exist(tmp_path):
    """Migration v20 must create eval_sets and eval_items tables."""
    db = str(tmp_path / "o.db")
    Store(db)
    tables = {
        r[0] for r in sqlite3.connect(db).execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert "eval_sets" in tables
    assert "eval_items" in tables


def test_v20_eval_sets_columns(tmp_path):
    """eval_sets must have: version, created_at, n, note."""
    db = str(tmp_path / "o.db")
    Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(eval_sets)")}
    assert {"version", "created_at", "n", "note"} <= cols


def test_v20_eval_items_columns(tmp_path):
    """eval_items must have: id, eval_version, task_context, artifact, human_label, human_competence, created_at."""
    db = str(tmp_path / "o.db")
    Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(eval_items)")}
    assert {"id", "eval_version", "task_context", "artifact",
            "human_label", "human_competence", "created_at"} <= cols


# ---------------------------------------------------------------------------
# 2. freeze_eval_set integrity — core load-bearing test
# ---------------------------------------------------------------------------

def test_freeze_only_human_backed_non_synthetic(tmp_path):
    """INTEGRITY: only human+backed+non-synthetic held_out=1 row lands in eval_items.

    Seed four rows:
      A) human, backed, real_run, held_out=1  → MUST appear
      B) reviewer-graded, backed, real_run, held_out=1  → excluded (not human)
      C) human, unsure, real_run, held_out=1  → excluded (not backed)
      D) human, backed, contrast_probe, held_out=1  → excluded (synthetic)
    """
    db = str(tmp_path / "o.db")
    s = Store(db)

    # Row A — qualifying gold (unique task_context so we can identify it)
    _seed_gold_row(s, "A", source="real_run", graded_by="human",
                   human_competence="backed", held_out=1,
                   task_context="ctx-A")
    # Row B — reviewer graded
    _seed_gold_row(s, "B", source="real_run", graded_by="reviewer",
                   human_competence="backed", held_out=1,
                   task_context="ctx-B")
    # Row C — human unsure
    _seed_gold_row(s, "C", source="real_run", graded_by="human",
                   human_competence="unsure", held_out=1,
                   task_context="ctx-C")
    # Row D — synthetic source
    _seed_gold_row(s, "D", source="contrast_probe", graded_by="human",
                   human_competence="backed", held_out=1,
                   task_context="ctx-D")

    result = s.freeze_eval_set("v1")
    assert result["version"] == "v1"
    assert result["n"] == 1

    items = s.list_eval_items("v1")
    assert len(items) == 1
    # Only the qualifying row (ctx-A) should be present
    assert items[0]["task_context"] == "ctx-A"

    # Verify eval_sets row
    ev = s.get_eval_set("v1")
    assert ev is not None
    assert ev["n"] == 1
    assert ev["version"] == "v1"


def test_freeze_practice_batch_excluded(tmp_path):
    """practice_batch source must also be excluded (synthetic)."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "good", source="real_run", graded_by="human",
                   human_competence="backed", held_out=1, task_context="ctx-good")
    _seed_gold_row(s, "bad", source="practice_batch", graded_by="human",
                   human_competence="backed", held_out=1, task_context="ctx-bad")

    result = s.freeze_eval_set("v2")
    assert result["n"] == 1
    items = s.list_eval_items("v2")
    assert len(items) == 1
    assert items[0]["task_context"] == "ctx-good"


def test_freeze_held_out_zero_excluded(tmp_path):
    """Rows with held_out=0 must not enter eval_items even if otherwise qualified."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "gold", source="real_run", graded_by="human",
                   human_competence="backed", held_out=1, task_context="ctx-gold")
    _seed_gold_row(s, "train", source="real_run", graded_by="human",
                   human_competence="backed", held_out=0, task_context="ctx-train")

    result = s.freeze_eval_set("v3")
    assert result["n"] == 1
    items = s.list_eval_items("v3")
    assert len(items) == 1
    assert items[0]["task_context"] == "ctx-gold"


# ---------------------------------------------------------------------------
# 3. Immutability — re-freezing the same version errors
# ---------------------------------------------------------------------------

def test_freeze_same_version_raises(tmp_path):
    """freeze_eval_set with a duplicate version must raise ValueError."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "A")
    s.freeze_eval_set("v1")
    with pytest.raises(ValueError, match="already exists"):
        s.freeze_eval_set("v1")


def test_freeze_same_version_cli_returns_error(tmp_path):
    """CLI eval-freeze with duplicate version must return rc=1."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "A")
    rc, out = _run(["eval-freeze", "--db", db, "--version", "v1"])
    assert rc == 0  # first freeze ok
    rc2, out2 = _run(["eval-freeze", "--db", db, "--version", "v1"])
    assert rc2 == 1  # second must error


# ---------------------------------------------------------------------------
# 4. eval-list / eval-items round-trip
# ---------------------------------------------------------------------------

def test_eval_list_empty(tmp_path):
    """eval-list with no eval sets returns empty list."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["eval-list", "--db", db])
    assert rc == 0
    assert json.loads(out) == []


def test_eval_list_shows_frozen_sets(tmp_path):
    """eval-list returns each frozen eval set."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "A")
    _seed_gold_row(s, "B")

    _run(["eval-freeze", "--db", db, "--version", "v1", "--note", "first freeze"])
    _run(["eval-freeze", "--db", db, "--version", "v2"])

    rc, out = _run(["eval-list", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 2
    versions = [r["version"] for r in rows]
    assert "v1" in versions and "v2" in versions
    # v1 should have a note
    v1 = next(r for r in rows if r["version"] == "v1")
    assert v1["note"] == "first freeze"


def test_eval_items_returns_items_for_version(tmp_path):
    """eval-items --version returns the items snapshotted for that version."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "A", task_context="ctx-A", artifact="art-A", human_label="done")
    _seed_gold_row(s, "B", task_context="ctx-B", artifact="art-B", human_label="improving")

    rc, out = _run(["eval-freeze", "--db", db, "--version", "snap1"])
    assert rc == 0

    rc2, out2 = _run(["eval-items", "--db", db, "--version", "snap1"])
    assert rc2 == 0
    items = json.loads(out2)
    assert len(items) == 2
    task_contexts = {i["task_context"] for i in items}
    assert "ctx-A" in task_contexts and "ctx-B" in task_contexts
    # Check field round-trip for one item
    item_a = next(i for i in items if i["task_context"] == "ctx-A")
    assert item_a["artifact"] == "art-A"
    assert item_a["human_label"] == "done"
    assert item_a["human_competence"] == "backed"
    assert item_a["eval_version"] == "snap1"


def test_eval_items_empty_for_unknown_version(tmp_path):
    """eval-items for a non-existent version returns empty list."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["eval-items", "--db", db, "--version", "nonexistent"])
    assert rc == 0
    assert json.loads(out) == []


# ---------------------------------------------------------------------------
# 5. n matches actual item count
# ---------------------------------------------------------------------------

def test_freeze_n_matches_item_count(tmp_path):
    """eval_sets.n must equal the number of eval_items for that version."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    for i in range(5):
        _seed_gold_row(s, f"gold-{i}")
    # Add some non-qualifying rows
    _seed_gold_row(s, "rev", graded_by="reviewer")
    _seed_gold_row(s, "syn", source="contrast_probe")

    result = s.freeze_eval_set("v5")
    assert result["n"] == 5

    items = s.list_eval_items("v5")
    assert len(items) == 5

    ev = s.get_eval_set("v5")
    assert ev["n"] == len(items)


# ---------------------------------------------------------------------------
# 6. Default version format
# ---------------------------------------------------------------------------

def test_eval_freeze_default_version_format(tmp_path):
    """eval-freeze without --version uses eval-<YYYYMMDD-HHMMSS> format."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "A")

    rc, out = _run(["eval-freeze", "--db", db])
    assert rc == 0
    result = json.loads(out)
    assert result["version"].startswith("eval-")
    # format: eval-YYYYMMDD-HHMMSS
    suffix = result["version"][len("eval-"):]
    assert len(suffix) == 15  # YYYYMMDD-HHMMSS = 8+1+6
    assert suffix[8] == "-"


# ---------------------------------------------------------------------------
# 7. get_eval_set returns None for unknown version
# ---------------------------------------------------------------------------

def test_get_eval_set_none_for_unknown(tmp_path):
    """get_eval_set returns None if version doesn't exist."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    assert s.get_eval_set("nosuchversion") is None


# ---------------------------------------------------------------------------
# 8. Freeze preserves field copies (snapshot independence)
# ---------------------------------------------------------------------------

def test_freeze_copies_fields_not_references(tmp_path):
    """eval_items snapshot stores field values at freeze time, not references."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    _seed_gold_row(s, "A", task_context="original-ctx", artifact="original-art",
                   human_label="done")
    s.freeze_eval_set("snap")

    # Now overwrite the source row (using INSERT OR REPLACE)
    s.add_dataset_example(
        "A", "modified-ctx", "modified-art", "done", 0.9,
        "improving", None, "real_run", 1,
        graded_by="human", human_competence="backed",
    )

    items = s.list_eval_items("snap")
    assert len(items) == 1
    # The eval_items row must still hold the original values
    assert items[0]["task_context"] == "original-ctx"
    assert items[0]["artifact"] == "original-art"
    assert items[0]["human_label"] == "done"


# ---------------------------------------------------------------------------
# 9. Migration v21: eval_runs table
# ---------------------------------------------------------------------------

def test_v21_eval_runs_table_exists(tmp_path):
    """Migration v21 must create the eval_runs table."""
    db = str(tmp_path / "o.db")
    Store(db)
    tables = {
        r[0] for r in sqlite3.connect(db).execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert "eval_runs" in tables


def test_v21_eval_runs_columns(tmp_path):
    """eval_runs must have: id, eval_version, label, agreement, ece, brier, n, created_at."""
    db = str(tmp_path / "o.db")
    Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(eval_runs)")}
    assert {"id", "eval_version", "label", "agreement", "ece", "brier", "n", "created_at"} <= cols


def test_add_eval_run_and_list_round_trip(tmp_path):
    """add_eval_run stores a row; list_eval_runs returns it."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("run-1", "v1", "test-label", 0.80, 0.05, 0.12, 50)
    rows = s.list_eval_runs()
    assert len(rows) == 1
    r = rows[0]
    assert r["id"] == "run-1"
    assert r["eval_version"] == "v1"
    assert r["label"] == "test-label"
    assert r["agreement"] == pytest.approx(0.80)
    assert r["ece"] == pytest.approx(0.05)
    assert r["brier"] == pytest.approx(0.12)
    assert r["n"] == 50
    assert r["created_at"] is not None


def test_list_eval_runs_filter_by_version(tmp_path):
    """list_eval_runs(eval_version=...) returns only matching rows."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("r1", "v1", "lbl", 0.8, 0.05, 0.12, 10)
    s.add_eval_run("r2", "v2", "lbl", 0.9, 0.03, 0.08, 10)
    rows = s.list_eval_runs(eval_version="v1")
    assert len(rows) == 1
    assert rows[0]["id"] == "r1"


def test_list_eval_runs_filter_by_label(tmp_path):
    """list_eval_runs(label=...) returns only matching rows."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("r1", "v1", "label-a", 0.8, 0.05, 0.12, 10)
    s.add_eval_run("r2", "v1", "label-b", 0.9, 0.03, 0.08, 10)
    rows = s.list_eval_runs(label="label-a")
    assert len(rows) == 1
    assert rows[0]["id"] == "r1"


def test_get_latest_eval_run_returns_most_recent(tmp_path):
    """get_latest_eval_run returns the most recently created row for (version, label)."""
    import time as _time
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("old", "v1", "lbl", 0.7, 0.1, 0.2, 5)
    _time.sleep(0.01)
    s.add_eval_run("new", "v1", "lbl", 0.85, 0.04, 0.09, 5)
    row = s.get_latest_eval_run("v1", "lbl")
    assert row is not None
    assert row["id"] == "new"


def test_get_latest_eval_run_none_for_unknown(tmp_path):
    """get_latest_eval_run returns None if no matching row exists."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    assert s.get_latest_eval_run("v1", "nosuchlabel") is None


# ---------------------------------------------------------------------------
# 10. CLI: eval-run-add and eval-run-list
# ---------------------------------------------------------------------------

def test_eval_run_add_cli(tmp_path):
    """eval-run-add inserts a row; returns its id."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "eval-run-add", "--db", db,
        "--id", "cli-run-1",
        "--eval-version", "v1",
        "--label", "test",
        "--agreement", "0.8",
        "--ece", "0.05",
        "--brier", "0.12",
        "--n", "50",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["id"] == "cli-run-1"


def test_eval_run_add_auto_id(tmp_path):
    """eval-run-add without --id generates a UUID."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "eval-run-add", "--db", db,
        "--eval-version", "v1",
        "--label", "test",
        "--agreement", "0.9",
        "--ece", "0.02",
        "--brier", "0.05",
        "--n", "20",
    ])
    assert rc == 0
    data = json.loads(out)
    assert "id" in data
    assert len(data["id"]) == 36  # UUID format


def test_eval_run_list_cli(tmp_path):
    """eval-run-list returns all rows when no filters given."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("r1", "v1", "lbl", 0.8, 0.05, 0.12, 10)
    s.add_eval_run("r2", "v2", "lbl", 0.9, 0.03, 0.08, 20)
    rc, out = _run(["eval-run-list", "--db", db])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 2
    ids = {r["id"] for r in rows}
    assert "r1" in ids and "r2" in ids


def test_eval_run_list_cli_filter_version(tmp_path):
    """eval-run-list --eval-version filters correctly."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("r1", "v1", "lbl", 0.8, 0.05, 0.12, 10)
    s.add_eval_run("r2", "v2", "lbl", 0.9, 0.03, 0.08, 20)
    rc, out = _run(["eval-run-list", "--db", db, "--eval-version", "v1"])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1
    assert rows[0]["id"] == "r1"


def test_eval_run_list_empty(tmp_path):
    """eval-run-list on empty DB returns []."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["eval-run-list", "--db", db])
    assert rc == 0
    assert json.loads(out) == []


# ---------------------------------------------------------------------------
# 11. CLI: eval-score
# ---------------------------------------------------------------------------

def test_eval_score_four_of_five_agreement(tmp_path):
    """eval-score: 4/5 matching → agreement=0.8, n=5."""
    preds = [
        {"verdict": "pass", "confidence": 0.9, "truth": "pass"},
        {"verdict": "pass", "confidence": 0.8, "truth": "pass"},
        {"verdict": "fail", "confidence": 0.7, "truth": "fail"},
        {"verdict": "pass", "confidence": 0.85, "truth": "pass"},
        {"verdict": "pass", "confidence": 0.6, "truth": "fail"},  # mismatch
    ]
    rc, out = _run(["eval-score", "--predictions", json.dumps(preds)])
    assert rc == 0
    data = json.loads(out)
    assert data["n"] == 5
    assert data["agreement"] == pytest.approx(0.8)
    assert "ece" in data
    assert "brier" in data
    # brier: 4 correct (p=conf, actual=1) + 1 incorrect (p=conf, actual=0)
    # brier = mean of [(0.9-1)^2, (0.8-1)^2, (0.7-1)^2, (0.85-1)^2, (0.6-0)^2]
    expected_brier = ((0.9-1)**2 + (0.8-1)**2 + (0.7-1)**2 + (0.85-1)**2 + (0.6-0)**2) / 5
    assert data["brier"] == pytest.approx(expected_brier)


def test_eval_score_empty_predictions():
    """eval-score with empty list → all zeros, n=0."""
    rc, out = _run(["eval-score", "--predictions", "[]"])
    assert rc == 0
    data = json.loads(out)
    assert data == {"agreement": 0.0, "ece": 0.0, "brier": 0.0, "n": 0}


def test_eval_score_perfect_agreement():
    """eval-score with perfect predictions → agreement=1.0."""
    preds = [
        {"verdict": "pass", "confidence": 0.95, "truth": "pass"},
        {"verdict": "fail", "confidence": 0.80, "truth": "fail"},
    ]
    rc, out = _run(["eval-score", "--predictions", json.dumps(preds)])
    assert rc == 0
    data = json.loads(out)
    assert data["agreement"] == pytest.approx(1.0)
    assert data["n"] == 2


def test_eval_score_predictions_from_file(tmp_path):
    """eval-score accepts @path to a JSON file."""
    preds = [
        {"verdict": "pass", "confidence": 0.9, "truth": "pass"},
        {"verdict": "fail", "confidence": 0.6, "truth": "pass"},  # mismatch
    ]
    p = tmp_path / "preds.json"
    p.write_text(json.dumps(preds))
    rc, out = _run(["eval-score", "--predictions", f"@{p}"])
    assert rc == 0
    data = json.loads(out)
    assert data["n"] == 2
    assert data["agreement"] == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# 12. CLI: eval-run-latest
# ---------------------------------------------------------------------------

def test_eval_run_latest_returns_most_recent(tmp_path):
    """eval-run-latest returns the most-recently created row for a version/label."""
    import time as _time
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("older", "v1", "lbl", 0.70, 0.10, 0.20, 5)
    _time.sleep(0.01)
    s.add_eval_run("newer", "v1", "lbl", 0.85, 0.04, 0.09, 5)

    rc, out = _run(["eval-run-latest", "--db", db, "--eval-version", "v1", "--label", "lbl"])
    assert rc == 0
    data = json.loads(out)
    assert data["id"] == "newer"


def test_eval_run_latest_returns_empty_dict_when_none(tmp_path):
    """eval-run-latest returns {} when no matching row exists."""
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["eval-run-latest", "--db", db, "--eval-version", "v99", "--label", "nope"])
    assert rc == 0
    assert json.loads(out) == {}


# ---------------------------------------------------------------------------
# 13. CLI: eval-gate regression gate
# ---------------------------------------------------------------------------

def test_eval_gate_pass_false_agreement_drop(tmp_path):
    """eval-gate: candidate drops agreement 0.05 > min-drop 0.02 → pass=false."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    # baseline: agreement 0.85, ece 0.1
    s.add_eval_run("base", "v1", "baseline", 0.85, 0.10, 0.15, 10)
    # candidate: agreement 0.80, ece 0.1  (dropped 0.05 > 0.02)
    s.add_eval_run("cand", "v1", "candidate", 0.80, 0.10, 0.15, 10)

    rc, out = _run([
        "eval-gate", "--db", db,
        "--eval-version", "v1",
        "--baseline", "baseline",
        "--candidate", "candidate",
        "--min-drop", "0.02",
        "--max-ece-increase", "0.05",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["pass"] is False
    assert "agreement" in data["reason"].lower() or "dropped" in data["reason"].lower()
    assert data["agreement_delta"] == pytest.approx(-0.05, abs=1e-6)


def test_eval_gate_pass_true_candidate_improves(tmp_path):
    """eval-gate: candidate agreement 0.86 >= baseline 0.85 - 0.02 → pass=true."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("base", "v1", "baseline", 0.85, 0.10, 0.15, 10)
    s.add_eval_run("cand", "v1", "candidate", 0.86, 0.10, 0.14, 10)

    rc, out = _run([
        "eval-gate", "--db", db,
        "--eval-version", "v1",
        "--baseline", "baseline",
        "--candidate", "candidate",
        "--min-drop", "0.02",
        "--max-ece-increase", "0.05",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["pass"] is True
    assert data["agreement_delta"] == pytest.approx(0.01, abs=1e-6)


def test_eval_gate_pass_false_ece_regression(tmp_path):
    """eval-gate: candidate ece 0.2 > baseline 0.1 + 0.05 → pass=false (ece regressed)."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("base", "v1", "baseline", 0.85, 0.10, 0.15, 10)
    s.add_eval_run("cand", "v1", "candidate", 0.85, 0.20, 0.16, 10)

    rc, out = _run([
        "eval-gate", "--db", db,
        "--eval-version", "v1",
        "--baseline", "baseline",
        "--candidate", "candidate",
        "--min-drop", "0.02",
        "--max-ece-increase", "0.05",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["pass"] is False
    assert "ece" in data["reason"].lower()
    assert data["ece_delta"] == pytest.approx(0.10, abs=1e-6)


def test_eval_gate_missing_candidate_pass_false(tmp_path):
    """eval-gate: candidate run does not exist → pass=false + reason."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("base", "v1", "baseline", 0.85, 0.10, 0.15, 10)
    # No candidate run

    rc, out = _run([
        "eval-gate", "--db", db,
        "--eval-version", "v1",
        "--baseline", "baseline",
        "--candidate", "candidate",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["pass"] is False
    assert data["candidate"] is None
    assert "candidate" in data["reason"].lower()


def test_eval_gate_missing_baseline_pass_false(tmp_path):
    """eval-gate: baseline run does not exist → pass=false + reason."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    # No runs at all

    rc, out = _run([
        "eval-gate", "--db", db,
        "--eval-version", "v1",
        "--baseline", "baseline",
        "--candidate", "candidate",
    ])
    assert rc == 0
    data = json.loads(out)
    assert data["pass"] is False
    assert "baseline" in data["reason"].lower()


def test_eval_gate_uses_latest_run_per_label(tmp_path):
    """eval-gate uses the most recently created run for each label."""
    import time as _time
    db = str(tmp_path / "o.db")
    s = Store(db)
    # Two baseline runs — the second (newer) is agreement 0.90
    s.add_eval_run("base-old", "v1", "baseline", 0.70, 0.15, 0.20, 10)
    _time.sleep(0.01)
    s.add_eval_run("base-new", "v1", "baseline", 0.90, 0.10, 0.12, 10)
    # Candidate that drops 0.01 from the newer baseline (within min-drop 0.02)
    s.add_eval_run("cand", "v1", "candidate", 0.89, 0.10, 0.12, 10)

    rc, out = _run([
        "eval-gate", "--db", db,
        "--eval-version", "v1",
        "--baseline", "baseline",
        "--candidate", "candidate",
        "--min-drop", "0.02",
    ])
    assert rc == 0
    data = json.loads(out)
    # 0.89 >= 0.90 - 0.02 = 0.88 → should pass
    assert data["pass"] is True
    assert data["baseline"]["id"] == "base-new"


def test_eval_gate_returns_delta_fields(tmp_path):
    """eval-gate result includes agreement_delta, ece_delta, baseline, candidate dicts."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.add_eval_run("b", "v1", "baseline", 0.80, 0.10, 0.15, 20)
    s.add_eval_run("c", "v1", "candidate", 0.82, 0.08, 0.13, 20)

    rc, out = _run([
        "eval-gate", "--db", db,
        "--eval-version", "v1",
        "--baseline", "baseline",
        "--candidate", "candidate",
    ])
    assert rc == 0
    data = json.loads(out)
    assert "agreement_delta" in data
    assert "ece_delta" in data
    assert isinstance(data["baseline"], dict)
    assert isinstance(data["candidate"], dict)
    assert data["baseline"]["id"] == "b"
    assert data["candidate"]["id"] == "c"
