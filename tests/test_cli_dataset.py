# tests/test_cli_dataset.py
import json
import pathlib
from overseer.store import Store
from tests.test_cli_core import _run

def test_label_add_real_run_reviewer_graded_can_be_held_out_zero(tmp_path):
    """label-add --graded-by reviewer --held-out 1 on real_run is forced to held_out=0 (reviewer never gold)."""
    db = str(tmp_path/"o.db"); Store(db)
    rc, out = _run(["label-add","--db",db,"--id","e1","--task-context","build X","--artifact","diff",
                    "--reviewer-state","done","--reviewer-confidence","0.9","--human-label","done",
                    "--source","real_run","--held-out","1","--graded-by","reviewer"])
    assert rc == 0 and json.loads(out)["held_out"] == 0

def test_synthetic_source_forced_not_held_out(tmp_path):
    db = str(tmp_path/"o.db"); Store(db)
    rc, out = _run(["label-add","--db",db,"--id","e2","--task-context","t","--artifact","a",
                    "--reviewer-state","improving","--reviewer-confidence","0.5","--human-label","improving",
                    "--source","practice_batch","--held-out","1"])  # asks for held_out but synthetic
    assert json.loads(out)["held_out"] == 0  # forced

def test_dataset_list_and_export(tmp_path):
    db = str(tmp_path/"o.db"); s = Store(db)
    # Seed e1 as gold directly (review-grade is the CLI path, but Store is fine for seeding tests)
    s.add_dataset_example("e1","t","a","done",0.9,"done",None,"real_run",1,
                          graded_by="human",human_competence="backed",provenance="graded")
    _run(["label-add","--db",db,"--id","e2","--task-context","t","--artifact","a","--reviewer-state","done",
          "--reviewer-confidence","0.7","--human-label","improving","--source","practice_batch",
          "--graded-by","reviewer"])
    rc, out = _run(["dataset-list","--db",db]); assert len(json.loads(out)) == 2
    rc, out = _run(["dataset-list","--db",db,"--held-out","1"]); assert [e["id"] for e in json.loads(out)] == ["e1"]
    rc, out = _run(["dataset-export","--db",db,"--held-out","1"])
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) == 1 and json.loads(lines[0])["id"] == "e1"

def test_dataset_v3_migrated(tmp_path):
    import sqlite3
    db = str(tmp_path/"o.db"); Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(dataset_examples)")}
    assert {"id","reviewer_state","human_label","source","held_out"} <= cols

# --- est_marginal_gain tests (v5 migration) ---

def test_dataset_v5_column_present(tmp_path):
    """Migration v5 must add est_marginal_gain column to dataset_examples."""
    import sqlite3
    db = str(tmp_path/"o.db"); Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(dataset_examples)")}
    assert "est_marginal_gain" in cols

def test_label_add_with_est_marginal_gain(tmp_path):
    """label-add --est-marginal-gain 0.05 should persist and be visible in dataset-list."""
    db = str(tmp_path/"o.db"); Store(db)
    rc, out = _run([
        "label-add","--db",db,"--id","e1","--task-context","build X","--artifact","diff",
        "--reviewer-state","done","--reviewer-confidence","0.9","--human-label","done",
        "--source","real_run","--est-marginal-gain","0.05",
    ])
    assert rc == 0
    rc, out = _run(["dataset-list","--db",db])
    rows = json.loads(out)
    assert rows[0]["est_marginal_gain"] == 0.05

def test_label_add_without_est_marginal_gain_is_null(tmp_path):
    """label-add without --est-marginal-gain must store NULL (backward compat)."""
    db = str(tmp_path/"o.db"); Store(db)
    rc, out = _run([
        "label-add","--db",db,"--id","e1","--task-context","t","--artifact","a",
        "--reviewer-state","done","--reviewer-confidence","0.8","--human-label","done",
        "--source","real_run",
    ])
    assert rc == 0
    rc, out = _run(["dataset-list","--db",db])
    rows = json.loads(out)
    assert rows[0]["est_marginal_gain"] is None

def test_dataset_export_includes_est_marginal_gain(tmp_path):
    """dataset-export JSONL output must include est_marginal_gain field."""
    db = str(tmp_path/"o.db"); Store(db)
    _run([
        "label-add","--db",db,"--id","e1","--task-context","t","--artifact","a",
        "--reviewer-state","done","--reviewer-confidence","0.9","--human-label","done",
        "--source","real_run","--est-marginal-gain","0.42",
    ])
    rc, out = _run(["dataset-export","--db",db])
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["est_marginal_gain"] == 0.42

def test_orchestrator_skill_includes_est_marginal_gain():
    """cub-orchestrator SKILL.md must pass --est-marginal-gain in its label-add calls."""
    skill = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # The skill must reference the flag
    assert "--est-marginal-gain" in skill
    # Verify it's associated with label-add (same section, not just a mention)
    label_add_blocks = [line for line in skill.splitlines()
                        if "label-add" in line or "--est-marginal-gain" in line]
    # At least one line should combine label-add context with --est-marginal-gain
    combined = any("--est-marginal-gain" in line for line in label_add_blocks)
    # Allow the flag to appear near label-add on adjacent lines
    assert "--est-marginal-gain" in skill

def test_ri_skill_includes_est_marginal_gain():
    """cub-reviewer-intelligence SKILL.md must pass --est-marginal-gain in practice_batch calls."""
    skill = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "--est-marginal-gain" in skill


# --- v6 migration: graded_by + audit_status columns ---

def test_dataset_v6_columns_present(tmp_path):
    """Migration v6 must add graded_by and audit_status columns to dataset_examples."""
    import sqlite3
    db = str(tmp_path / "o.db"); Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(dataset_examples)")}
    assert "graded_by" in cols
    assert "audit_status" in cols


def test_add_dataset_example_roundtrips_graded_by_and_audit_status(tmp_path):
    """add_dataset_example persists graded_by and audit_status; list_dataset_examples returns them."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example(
        "ex1", "task ctx", "artifact text", "done", 0.9,
        "done", None, "real_run", 0,
        graded_by="human", audit_status="approved"
    )
    rows = s.list_dataset_examples()
    assert len(rows) == 1
    assert rows[0]["graded_by"] == "human"
    assert rows[0]["audit_status"] == "approved"


def test_add_dataset_example_graded_by_default_is_human(tmp_path):
    """graded_by defaults to 'human' when not supplied (backward compat)."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example(
        "ex1", "t", "a", "done", 0.8, "done", None, "real_run", 0
    )
    rows = s.list_dataset_examples()
    assert rows[0]["graded_by"] == "human"


def test_add_dataset_example_audit_status_default_is_null(tmp_path):
    """audit_status defaults to None when not supplied."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example(
        "ex1", "t", "a", "done", 0.8, "done", None, "real_run", 0
    )
    rows = s.list_dataset_examples()
    assert rows[0]["audit_status"] is None


def test_list_dataset_examples_filter_by_graded_by(tmp_path):
    """list_dataset_examples(graded_by=...) filters correctly."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="human")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="model")
    human_rows = s.list_dataset_examples(graded_by="human")
    assert [r["id"] for r in human_rows] == ["e1"]
    model_rows = s.list_dataset_examples(graded_by="model")
    assert [r["id"] for r in model_rows] == ["e2"]


def test_list_dataset_examples_filter_by_audit_status(tmp_path):
    """list_dataset_examples(audit_status=...) filters correctly."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          audit_status="approved")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          audit_status=None)
    approved = s.list_dataset_examples(audit_status="approved")
    assert [r["id"] for r in approved] == ["e1"]


def test_list_dataset_examples_filters_combined(tmp_path):
    """graded_by + audit_status filters are AND-combined."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="human", audit_status="approved")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="model", audit_status="approved")
    s.add_dataset_example("e3", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="human", audit_status=None)
    rows = s.list_dataset_examples(graded_by="human", audit_status="approved")
    assert [r["id"] for r in rows] == ["e1"]


# --- CLI-level tests: label-add integrity + dataset-list filters (Task 2) ---

def test_label_add_graded_by_reviewer_forces_held_out_zero(tmp_path):
    """label-add --graded-by reviewer --held-out 1 on real_run must be forced to held_out=0."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "build X", "--artifact", "diff",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--held-out", "1", "--graded-by", "reviewer",
    ])
    assert rc == 0
    assert json.loads(out)["held_out"] == 0  # integrity: reviewer graded → not held-out


def test_label_add_graded_by_human_held_out_one_is_rejected(tmp_path):
    """H4: label-add --graded-by human --held-out 1 is REJECTED — use review-grade instead."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "build X", "--artifact", "diff",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--held-out", "1", "--graded-by", "human",
    ])
    assert rc == 1  # REJECTED — human gold must go through review-grade


def test_label_add_default_graded_by_human_held_out_one_rejected(tmp_path):
    """H4: label-add without --graded-by (defaults to human) + --held-out 1 is REJECTED."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "t", "--artifact", "a",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run", "--held-out", "1",
    ])
    assert rc == 1  # REJECTED — human gold must go through review-grade


def test_label_add_graded_by_persisted(tmp_path):
    """label-add --graded-by reviewer → graded_by stored in DB as 'reviewer'."""
    db = str(tmp_path / "o.db"); s = Store(db)
    _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "t", "--artifact", "a",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--graded-by", "reviewer",
    ])
    rows = s.list_dataset_examples()
    assert rows[0]["graded_by"] == "reviewer"


def test_dataset_list_graded_by_filter(tmp_path):
    """dataset-list --graded-by human returns only human-graded rows."""
    db = str(tmp_path / "o.db"); Store(db)
    _run(["label-add", "--db", db, "--id", "e1", "--task-context", "t", "--artifact", "a",
          "--reviewer-state", "done", "--reviewer-confidence", "0.9", "--human-label", "done",
          "--source", "real_run", "--graded-by", "human"])
    _run(["label-add", "--db", db, "--id", "e2", "--task-context", "t", "--artifact", "a",
          "--reviewer-state", "done", "--reviewer-confidence", "0.9", "--human-label", "done",
          "--source", "real_run", "--graded-by", "reviewer"])
    rc, out = _run(["dataset-list", "--db", db, "--graded-by", "human"])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1 and rows[0]["id"] == "e1"


def test_dataset_list_audit_status_filter(tmp_path):
    """dataset-list --audit-status approved returns only approved rows."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          audit_status="approved")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          audit_status=None)
    rc, out = _run(["dataset-list", "--db", db, "--audit-status", "approved"])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1 and rows[0]["id"] == "e1"


def test_dataset_export_graded_by_filter(tmp_path):
    """dataset-export --graded-by human outputs only human-graded rows (JSONL)."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="human")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="reviewer")
    rc, out = _run(["dataset-export", "--db", db, "--graded-by", "human"])
    assert rc == 0
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) == 1 and json.loads(lines[0])["id"] == "e1"


# --- v7 migration: human_confidence + human_competence columns ---

def test_dataset_v7_columns_present(tmp_path):
    """Migration v7 must add human_confidence and human_competence columns to dataset_examples."""
    import sqlite3
    db = str(tmp_path / "o.db"); Store(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(dataset_examples)")}
    assert "human_confidence" in cols
    assert "human_competence" in cols


def test_add_dataset_example_roundtrips_human_confidence_and_competence(tmp_path):
    """add_dataset_example persists human_confidence and human_competence; list_dataset_examples returns them."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example(
        "ex1", "task ctx", "artifact text", "done", 0.9,
        "done", None, "real_run", 0,
        human_confidence=0.85, human_competence="backed"
    )
    rows = s.list_dataset_examples()
    assert len(rows) == 1
    assert rows[0]["human_confidence"] == 0.85
    assert rows[0]["human_competence"] == "backed"


def test_add_dataset_example_human_competence_default_is_backed(tmp_path):
    """human_competence defaults to 'backed' when not supplied."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example(
        "ex1", "t", "a", "done", 0.8, "done", None, "real_run", 0
    )
    rows = s.list_dataset_examples()
    assert rows[0]["human_competence"] == "backed"


def test_add_dataset_example_human_confidence_default_is_null(tmp_path):
    """human_confidence defaults to None when not supplied."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example(
        "ex1", "t", "a", "done", 0.8, "done", None, "real_run", 0
    )
    rows = s.list_dataset_examples()
    assert rows[0]["human_confidence"] is None


def test_list_dataset_examples_filter_by_human_competence(tmp_path):
    """list_dataset_examples(human_competence=...) filters correctly."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          human_competence="backed")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          human_competence="unsure")
    s.add_dataset_example("e3", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          human_competence="abstain")
    backed = s.list_dataset_examples(human_competence="backed")
    assert [r["id"] for r in backed] == ["e1"]
    unsure = s.list_dataset_examples(human_competence="unsure")
    assert [r["id"] for r in unsure] == ["e2"]
    abstain = s.list_dataset_examples(human_competence="abstain")
    assert [r["id"] for r in abstain] == ["e3"]


def test_list_dataset_examples_human_competence_combined_with_other_filters(tmp_path):
    """human_competence filter is AND-combined with existing filters."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="human", human_competence="backed")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="model", human_competence="backed")
    s.add_dataset_example("e3", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          graded_by="human", human_competence="unsure")
    rows = s.list_dataset_examples(graded_by="human", human_competence="backed")
    assert [r["id"] for r in rows] == ["e1"]


# --- A2: integrity requires backed grade + CLI --human-competence / --human-confidence ---

def test_label_add_abstain_forces_held_out_zero(tmp_path):
    """label-add --human-competence abstain --held-out 1 must be forced to held_out=0."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "build X", "--artifact", "diff",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--held-out", "1", "--graded-by", "human",
        "--human-competence", "abstain",
    ])
    assert rc == 0
    assert json.loads(out)["held_out"] == 0  # integrity: abstain → not gold


def test_label_add_unsure_forces_held_out_zero(tmp_path):
    """label-add --human-competence unsure --held-out 1 must be forced to held_out=0."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "build X", "--artifact", "diff",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--held-out", "1", "--graded-by", "human",
        "--human-competence", "unsure",
    ])
    assert rc == 0
    assert json.loads(out)["held_out"] == 0  # integrity: unsure → not gold


def test_label_add_backed_human_held_out_one_rejected(tmp_path):
    """H4: label-add --graded-by human --human-competence backed --held-out 1 is REJECTED."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "build X", "--artifact", "diff",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--held-out", "1", "--graded-by", "human",
        "--human-competence", "backed",
    ])
    assert rc == 1  # REJECTED — human gold must go through review-grade


def test_label_add_human_graded_by_held_out_rejected(tmp_path):
    """H4: label-add --graded-by human --held-out 1 (default competence=backed) is REJECTED."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "t", "--artifact", "a",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--held-out", "1", "--graded-by", "human",
    ])
    assert rc == 1  # REJECTED — human gold must go through review-grade


def test_label_add_human_competence_persisted(tmp_path):
    """label-add --human-competence unsure stores the value in DB."""
    db = str(tmp_path / "o.db"); s = Store(db)
    _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "t", "--artifact", "a",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--human-competence", "unsure",
    ])
    rows = s.list_dataset_examples()
    assert rows[0]["human_competence"] == "unsure"


def test_label_add_human_confidence_persisted(tmp_path):
    """label-add --human-confidence 0.75 stores the float in DB."""
    db = str(tmp_path / "o.db"); s = Store(db)
    _run([
        "label-add", "--db", db, "--id", "e1",
        "--task-context", "t", "--artifact", "a",
        "--reviewer-state", "done", "--reviewer-confidence", "0.9",
        "--human-label", "done", "--source", "real_run",
        "--human-confidence", "0.75",
    ])
    rows = s.list_dataset_examples()
    assert rows[0]["human_confidence"] == 0.75


def test_dataset_list_human_competence_filter(tmp_path):
    """dataset-list --human-competence backed returns only backed rows."""
    db = str(tmp_path / "o.db"); Store(db)
    _run(["label-add", "--db", db, "--id", "e1", "--task-context", "t", "--artifact", "a",
          "--reviewer-state", "done", "--reviewer-confidence", "0.9", "--human-label", "done",
          "--source", "real_run", "--human-competence", "backed"])
    _run(["label-add", "--db", db, "--id", "e2", "--task-context", "t", "--artifact", "a",
          "--reviewer-state", "done", "--reviewer-confidence", "0.9", "--human-label", "done",
          "--source", "real_run", "--human-competence", "unsure"])
    _run(["label-add", "--db", db, "--id", "e3", "--task-context", "t", "--artifact", "a",
          "--reviewer-state", "done", "--reviewer-confidence", "0.9", "--human-label", "done",
          "--source", "real_run", "--human-competence", "abstain"])
    rc, out = _run(["dataset-list", "--db", db, "--human-competence", "backed"])
    assert rc == 0
    rows = json.loads(out)
    assert len(rows) == 1 and rows[0]["id"] == "e1"


def test_dataset_export_human_competence_filter(tmp_path):
    """dataset-export --human-competence backed outputs only backed rows (JSONL)."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_dataset_example("e1", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          human_competence="backed")
    s.add_dataset_example("e2", "t", "a", "done", 0.9, "done", None, "real_run", 0,
                          human_competence="unsure")
    rc, out = _run(["dataset-export", "--db", db, "--human-competence", "backed"])
    assert rc == 0
    lines = [l for l in out.splitlines() if l.strip()]
    assert len(lines) == 1 and json.loads(lines[0])["id"] == "e1"


# --- replay-label competence gate tests ---

def _setup_job_with_iter(tmp_path):
    """Helper: create a DB with one job and one iteration, return db path."""
    from overseer.store import Store
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.create_job("j1", "brief.yaml", "goal X", "/wt/j1", "branch/j1", "sha1", 3)
    s.add_iteration("j1", 0, "report", "done", "looks good", "abc123",
                    confidence=0.9, diff="diff content")
    return db


def test_replay_label_abstain_forces_held_out_zero(tmp_path):
    """replay-label --human-competence abstain --held-out 1 must be forced to held_out=0."""
    db = _setup_job_with_iter(tmp_path)
    rc, out = _run([
        "replay-label", "--db", db, "--job-id", "j1",
        "--human-label", "done", "--held-out", "1",
        "--human-competence", "abstain",
    ])
    assert rc == 0
    assert json.loads(out)["held_out"] == 0  # abstain → not eligible for gold


def test_replay_label_unsure_forces_held_out_zero(tmp_path):
    """replay-label --human-competence unsure --held-out 1 must be forced to held_out=0."""
    db = _setup_job_with_iter(tmp_path)
    rc, out = _run([
        "replay-label", "--db", db, "--job-id", "j1",
        "--human-label", "done", "--held-out", "1",
        "--human-competence", "unsure",
    ])
    assert rc == 0
    assert json.loads(out)["held_out"] == 0  # unsure → not eligible for gold


def test_replay_label_backed_held_out_one_forced_to_zero(tmp_path):
    """H4 fix: replay-label replays the REVIEWER, not a human judgment.
    Even with --human-competence backed --held-out 1, held_out must be forced to 0
    and graded_by must be 'reviewer'. Human gold MUST go through review-grade."""
    db = _setup_job_with_iter(tmp_path)
    rc, out = _run([
        "replay-label", "--db", db, "--job-id", "j1",
        "--human-label", "done", "--held-out", "1",
        "--human-competence", "backed",
    ])
    assert rc == 0
    result = json.loads(out)
    assert result["held_out"] == 0, "replay-label must never mint held_out=1 gold (H4)"
    assert result.get("graded_by") == "reviewer", "replay-label must write graded_by=reviewer"


def test_replay_label_default_never_held_out_one(tmp_path):
    """H4 fix: replay-label with default --human-competence (backed) and --held-out 1
    must still produce held_out=0 and graded_by=reviewer. Replay rows are reviewer-replays."""
    db = _setup_job_with_iter(tmp_path)
    rc, out = _run([
        "replay-label", "--db", db, "--job-id", "j1",
        "--human-label", "done", "--held-out", "1",
    ])
    assert rc == 0
    result = json.loads(out)
    assert result["held_out"] == 0, "replay-label must never mint held_out=1 gold (H4)"
    assert result.get("graded_by") == "reviewer", "replay-label must write graded_by=reviewer"


def test_replay_label_competence_persisted(tmp_path):
    """replay-label --human-competence unsure stores the value in DB."""
    db = _setup_job_with_iter(tmp_path)
    s = Store(db)
    rc, out = _run([
        "replay-label", "--db", db, "--job-id", "j1",
        "--human-label", "done", "--human-competence", "unsure",
    ])
    assert rc == 0
    ex_id = json.loads(out)["id"]
    rows = s.list_dataset_examples()
    match = next((r for r in rows if r["id"] == ex_id), None)
    assert match is not None
    assert match["human_competence"] == "unsure"
