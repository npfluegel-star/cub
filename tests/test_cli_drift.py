# tests/test_cli_drift.py
import json
from overseer.store import Store
from tests.test_cli_core import _run


def _job_with_confs(tmp_path, confs):
    """Create a job with iterations having the given confidence values."""
    db = str(tmp_path / "o.db")
    s = Store(db)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 10)
    for i, c in enumerate(confs):
        s.add_iteration("j1", i, "rep", "fail", "x", f"sha{i}", confidence=c, diff="+a")
    return db


def test_declining_drifting(tmp_path):
    """[0.9, 0.7, 0.5] → max=0.9, latest=0.5, drop=0.4 >= 0.15 → drifting=true (regression)."""
    db = _job_with_confs(tmp_path, [0.9, 0.7, 0.5])
    rc, out = _run(["drift-check", "--db", db, "--job-id", "j1"])
    d = json.loads(out)
    assert d["drifting"] is True
    assert "regress" in d["reason"]


def test_rising_not_drifting(tmp_path):
    """[0.5, 0.7, 0.9] → max=0.9, latest=0.9, drop=0 < 0.15, not strictly decreasing → false."""
    db = _job_with_confs(tmp_path, [0.5, 0.7, 0.9])
    rc, out = _run(["drift-check", "--db", db, "--job-id", "j1"])
    d = json.loads(out)
    assert d["drifting"] is False
    assert d["reason"] == ""


def test_flat_not_drifting(tmp_path):
    """[0.8, 0.8, 0.8] → max=0.8, latest=0.8, drop=0 < 0.15, not strictly decreasing → false."""
    db = _job_with_confs(tmp_path, [0.8, 0.8, 0.8])
    rc, out = _run(["drift-check", "--db", db, "--job-id", "j1"])
    d = json.loads(out)
    assert d["drifting"] is False
    assert d["reason"] == ""


def test_single_not_drifting(tmp_path):
    """[0.8] → fewer than 2 valid → false."""
    db = _job_with_confs(tmp_path, [0.8])
    rc, out = _run(["drift-check", "--db", db, "--job-id", "j1"])
    d = json.loads(out)
    assert d["drifting"] is False
    assert d["reason"] == ""


def test_dip_not_strict_within_tol(tmp_path):
    """[0.9, 0.95, 0.85]: max=0.95, latest=0.85, drop=0.10 < 0.15; not strictly decreasing → false."""
    db = _job_with_confs(tmp_path, [0.9, 0.95, 0.85])
    rc, out = _run(["drift-check", "--db", db, "--job-id", "j1"])
    d = json.loads(out)
    assert d["drifting"] is False
    assert d["reason"] == ""


def test_strictly_decreasing_small_drop(tmp_path):
    """[0.90, 0.86, 0.83]: max=0.90, latest=0.83, drop=0.07 < 0.15; BUT strictly decreasing → true."""
    db = _job_with_confs(tmp_path, [0.90, 0.86, 0.83])
    rc, out = _run(["drift-check", "--db", db, "--job-id", "j1"])
    d = json.loads(out)
    assert d["drifting"] is True
    assert "strictly declining" in d["reason"]


def test_custom_min_drop(tmp_path):
    """[0.9, 0.82]: max=0.9, latest=0.82, drop=0.08 >= 0.05 → true with --min-drop 0.05."""
    db = _job_with_confs(tmp_path, [0.9, 0.82])
    rc, out = _run(["drift-check", "--db", db, "--job-id", "j1", "--min-drop", "0.05"])
    d = json.loads(out)
    assert d["drifting"] is True
    assert "regress" in d["reason"]
