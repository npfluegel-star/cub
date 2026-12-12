"""Tests for Phase C reward-data export (migration 32).

Invariants:
  - corroborated rows export with certified=false and a SEPARATE tier; graded/adjudicated
    export with certified=true.
  - NO line may carry a `tier_weight` or any composite/normalized scalar — only raw measured
    signals (independent_n, weighted_convergence, machine_anchored_rounds) + provenance tier +
    weight_source label.
  - label-add --crosscheck-item persists; omitted → null (back-compat).
  - finetune-readiness gains an additive `reward_export` tier-count block; existing keys
    unchanged; corroborated still excluded from the readiness gate.
"""
import io
import json
import contextlib
import sqlite3
import uuid
import pytest
from overseer import cli
from overseer.store import Store


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _label_add(db, provenance, reviewer_state="pass", human_label="pass",
               held_out="1", source="real_run", crosscheck_item=None, id=None):
    """Seed one dataset_example directly via Store (H4: label-add --graded-by human is rejected;
    use Store.add_dataset_example for test seeding)."""
    from overseer.store import Store as _Store
    ex_id = id or str(uuid.uuid4())
    actual_held = 0 if provenance == "corroborated" else int(held_out)
    _Store(db).add_dataset_example(
        ex_id, "ctx", "art",
        reviewer_state, 0.9, human_label, None,
        source, actual_held,
        graded_by="human",
        human_competence="backed",
        provenance=provenance,
        crosscheck_item=crosscheck_item,
    )
    return {"id": ex_id, "held_out": actual_held, "crosscheck_item": crosscheck_item, "provenance": provenance}


def _record_round(db, item, round_n, method, machine_anchored, grounding_path=None):
    args = [
        "crosscheck-round-record", "--db", db,
        "--id", str(uuid.uuid4()),
        "--item", item,
        "--round-n", str(round_n),
        "--method", method,
        "--verdict", "pass",
        "--confidence", "0.9",
        "--machine-anchored", machine_anchored,
    ]
    if grounding_path is not None:
        args += ["--grounding-path", grounding_path]
    rc, out = _run(args)
    assert rc == 0, f"round-record failed rc={rc}: {out}"


# ── migration 32 ─────────────────────────────────────────────────────────────

def test_migration_32_adds_crosscheck_item_column(tmp_path):
    db = str(tmp_path / "old31.db")
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
    # Seed the dataset_examples table as it stood at migration 31 (has provenance, no crosscheck_item).
    conn.execute(
        "CREATE TABLE dataset_examples (id TEXT PRIMARY KEY, task_context TEXT, artifact TEXT, "
        "reviewer_state TEXT, reviewer_confidence REAL, human_label TEXT, quality TEXT, "
        "source TEXT, held_out INTEGER NOT NULL DEFAULT 0, created_at REAL, est_marginal_gain REAL, "
        "graded_by TEXT, audit_status TEXT, human_confidence REAL, human_competence TEXT, "
        "sampled_by TEXT, provenance TEXT)")
    conn.execute(
        "INSERT INTO dataset_examples (id, task_context, artifact, held_out, created_at, provenance) "
        "VALUES ('legacy', 'c', 'a', 1, 0, 'graded')")
    for v in range(1, 32):
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
    conn.commit(); conn.close()

    Store(db)  # must apply migration 32

    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(dataset_examples)")}
    assert "crosscheck_item" in cols, f"cols={cols}"
    # legacy row reads crosscheck_item NULL
    row = sqlite3.connect(db).execute(
        "SELECT crosscheck_item FROM dataset_examples WHERE id='legacy'").fetchone()
    assert row[0] is None


def test_migration_32_idempotent(tmp_path):
    db = str(tmp_path / "idem32.db")
    Store(db); Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 32 in versions
    assert sorted(versions) == sorted(set(versions))


# ── label-add --crosscheck-item ──────────────────────────────────────────────

def test_label_add_crosscheck_item_persists(tmp_path):
    db = str(tmp_path / "ds.db")
    Store(db)
    out = _label_add(db, "corroborated", held_out="0", source="corroboration",
                     crosscheck_item="itemX", id="row1")
    assert out["crosscheck_item"] == "itemX"
    row = sqlite3.connect(db).execute(
        "SELECT crosscheck_item FROM dataset_examples WHERE id='row1'").fetchone()
    assert row[0] == "itemX"


def test_label_add_crosscheck_item_omitted_is_null(tmp_path):
    db = str(tmp_path / "ds.db")
    Store(db)
    out = _label_add(db, "graded", id="row2")
    assert out["crosscheck_item"] is None
    # existing keys still present
    assert out["id"] == "row2" and "held_out" in out and "provenance" in out
    row = sqlite3.connect(db).execute(
        "SELECT crosscheck_item FROM dataset_examples WHERE id='row2'").fetchone()
    assert row[0] is None


# ── reward-export ─────────────────────────────────────────────────────────────

def _seed_export_db(tmp_path):
    db = str(tmp_path / "rew.db")
    Store(db)
    # graded held-out gold
    _label_add(db, "graded", id="g1", held_out="1", source="real_run")
    # adjudicated held-out gold
    _label_add(db, "adjudicated", id="a1", held_out="1", source="human")
    # corroborated row linked to itemX with real independence evidence
    g = tmp_path / "grounding.json"
    g.write_text(json.dumps({"value": 42}))
    _record_round(db, "itemX", 1, "falsify", "0")
    _record_round(db, "itemX", 2, "sensitivity-sweep", "1", grounding_path=str(g))
    _label_add(db, "corroborated", id="c1", held_out="0", source="corroboration",
               crosscheck_item="itemX")
    return db


def test_reward_export_ndjson_tiers_and_signals(tmp_path):
    db = _seed_export_db(tmp_path)
    rc, out = _run(["reward-export", "--db", db])
    assert rc == 0
    lines = [json.loads(l) for l in out.splitlines() if l.strip()]
    assert len(lines) == 3
    by_id = {l["id"]: l for l in lines}

    # No line may carry a composite scalar.
    for l in lines:
        assert "tier_weight" not in l, f"forbidden tier_weight in {l}"
        assert "reward" not in l, f"forbidden composite reward in {l}"
        assert "weight_source" in l  # carried on every line

    g1 = by_id["g1"]
    assert g1["certified"] is True
    assert g1["provenance"] == "graded"
    assert g1["independent_n"] is None
    assert g1["weighted_convergence"] is None
    assert g1["machine_anchored_rounds"] is None
    assert g1["label"] == "pass"
    assert g1["verdict"] == "pass"

    a1 = by_id["a1"]
    assert a1["certified"] is True
    assert a1["provenance"] == "adjudicated"
    assert a1["independent_n"] is None

    c1 = by_id["c1"]
    assert c1["certified"] is False
    assert c1["provenance"] == "corroborated"
    assert c1["independent_n"] == 2
    assert c1["machine_anchored_rounds"] >= 1
    assert c1["weighted_convergence"] is not None


def test_reward_export_source_filter(tmp_path):
    db = _seed_export_db(tmp_path)
    rc, out = _run(["reward-export", "--db", db, "--source", "corroboration"])
    assert rc == 0
    lines = [json.loads(l) for l in out.splitlines() if l.strip()]
    assert len(lines) == 1
    assert lines[0]["id"] == "c1" and lines[0]["certified"] is False


def test_reward_export_out_file(tmp_path):
    db = _seed_export_db(tmp_path)
    out_path = tmp_path / "reward.ndjson"
    rc, out = _run(["reward-export", "--db", db, "--out", str(out_path)])
    assert rc == 0
    summary = json.loads(out)
    assert summary["written"] == 3
    assert summary["out"] == str(out_path)
    file_lines = [json.loads(l) for l in out_path.read_text().splitlines() if l.strip()]
    assert len(file_lines) == 3
    for l in file_lines:
        assert "tier_weight" not in l


# ── finetune-readiness reward_export block ────────────────────────────────────

def test_finetune_readiness_reward_export_block(tmp_path):
    db = _seed_export_db(tmp_path)
    # add more graded so counts are interesting
    _label_add(db, "graded", id="g2", held_out="1", source="real_run")
    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)
    # existing keys unchanged
    for k in ("ready", "agreement", "n", "reasons", "note"):
        assert k in data, f"missing existing key {k}"
    block = data["reward_export"]
    assert block["graded_n"] == 2
    assert block["adjudicated_n"] == 1
    assert block["corroborated_n"] == 1
    assert isinstance(block["weights_calibrated"], bool)
    # corroborated never enters the readiness gate
    assert data["n"] == 3  # 2 graded + 1 adjudicated held-out gold
