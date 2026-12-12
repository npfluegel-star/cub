import time
from overseer.store import Store


def _store(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.add_principle("p1", "complete error handling is required", "stop-gate")
    return s


def test_principle_calibration_columns_and_helpers(tmp_path):
    s = _store(tmp_path)
    p = s.get_principle("p1")
    assert p["clean_streak"] == 0 and p["calibrated"] == 0
    assert s.bump_clean_streak("p1") == 1
    assert s.bump_clean_streak("p1") == 2
    s.set_calibrated("p1", 1)
    assert s.get_principle("p1")["calibrated"] == 1
    s.reset_clean_streak("p1")
    p = s.get_principle("p1")
    assert p["clean_streak"] == 0 and p["calibrated"] == 0


def test_probe_crud_and_grade(tmp_path):
    s = _store(tmp_path)
    s.add_probe("pr1", "p1", "scenario text", "candidate code", "fail", 1, "fail", 0.9, "clean")
    s.add_probe("pr2", "p1", "scn2", "cand2", "pass", 1, "fail", 0.5, "surfaced")
    assert {p["id"] for p in s.list_probes()} == {"pr1", "pr2"}
    assert [p["id"] for p in s.list_probes(status="surfaced")] == ["pr2"]
    s.set_probe_grade("pr2", "pass")
    pr2 = s.get_probe("pr2")
    assert pr2["human_verdict"] == "pass" and pr2["status"] == "human_graded"


def test_count_surfaced_today(tmp_path):
    s = _store(tmp_path)
    s.add_probe("pr1", "p1", "a", "b", "fail", 1, "pass", 0.4, "surfaced")
    s.add_probe("pr2", "p1", "a", "b", "fail", 1, "fail", 0.9, "clean")
    assert s.count_surfaced_today() == 1


def test_gold_artifact_columns_backward_compatible(tmp_path):
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    s.add_gold_item("g1", "j1", 0, "pass", "f1")  # v1-style
    s.add_gold_item("g2", None, None, "fail", None, context="scn", artifact="cand")  # probe-style
    items = {g["id"]: g for g in s.list_gold_items()}
    assert items["g1"]["context"] is None and items["g1"]["job_id"] == "j1"
    assert items["g2"]["artifact"] == "cand" and items["g2"]["job_id"] is None


# ── v25: probe source column tests ────────────────────────────────────────────

def test_v25_migration_adds_source_column(tmp_path):
    """Migration v25 adds source TEXT column to probes table."""
    import sqlite3
    db = str(tmp_path / "v25.db")
    Store(db)
    conn = sqlite3.connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(probes)").fetchall()}
    assert "source" in cols, "migration v25 must add source column to probes"


def test_v25_in_migrations_table(tmp_path):
    """Version 25 is recorded in schema_migrations after Store init."""
    import sqlite3
    db = str(tmp_path / "v25_mig.db")
    Store(db)
    conn = sqlite3.connect(db)
    versions = {r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    assert 25 in versions, "migration v25 must be recorded in schema_migrations"


def test_add_probe_source_round_trip(tmp_path):
    """add_probe with source='selfplay' persists it; get_probe returns it."""
    s = _store(tmp_path)
    s.add_probe("pr_sp", "p1", "scenario", "answer", "fail", 0, "pass", 0.9, "surfaced",
                source="selfplay")
    p = s.get_probe("pr_sp")
    assert p["source"] == "selfplay", "source must be persisted and returned by get_probe"


def test_add_probe_source_default_none(tmp_path):
    """add_probe without source defaults to None (backward-compat)."""
    s = _store(tmp_path)
    s.add_probe("pr_null", "p1", "scenario", "answer", "fail", 0, None, 0.0, "pending")
    p = s.get_probe("pr_null")
    assert p["source"] is None, "source must default to None when not specified"


def test_list_probes_source_filter(tmp_path):
    """list_probes(source='selfplay') returns only self-play probes."""
    s = _store(tmp_path)
    s.add_probe("sp1", "p1", "scn1", "ans1", "fail", 0, "pass", 0.8, "surfaced",
                source="selfplay")
    s.add_probe("sp2", "p1", "scn2", "ans2", "fail", 0, "pass", 0.7, "surfaced",
                source="selfplay")
    s.add_probe("ll1", "p1", "scn3", "ans3", "fail", 1, "pass", 0.6, "surfaced")  # learn-loop, no source
    s.add_probe("pend1", "p1", "scn4", "ans4", "pass", 0, None, 0.0, "pending",
                source="selfplay")

    selfplay_probes = s.list_probes(source="selfplay")
    assert {p["id"] for p in selfplay_probes} == {"sp1", "sp2", "pend1"}, \
        "list_probes(source='selfplay') must return only source='selfplay' probes"


def test_list_probes_status_and_source_combined(tmp_path):
    """list_probes(status='surfaced', source='selfplay') filters on both dimensions."""
    s = _store(tmp_path)
    s.add_probe("sp_surf", "p1", "scn1", "ans1", "fail", 0, "pass", 0.8, "surfaced",
                source="selfplay")
    s.add_probe("sp_pend", "p1", "scn2", "ans2", "fail", 0, None, 0.0, "pending",
                source="selfplay")
    s.add_probe("ll_surf", "p1", "scn3", "ans3", "fail", 1, "pass", 0.6, "surfaced")  # learn-loop

    result = s.list_probes(status="surfaced", source="selfplay")
    assert [p["id"] for p in result] == ["sp_surf"], \
        "list_probes(status='surfaced', source='selfplay') must return only the one matching probe"
