# tests/test_probes_cycle.py
import pytest
from overseer.store import Store
from overseer.probes import grade_probe


def test_grade_probe_unknown_id_raises_clean_error(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    with pytest.raises(ValueError, match="no such probe"):
        grade_probe("nope", "pass", s)


def _store(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.add_principle("p1", "complete error handling is required", "stop-gate")
    return s


def test_grade_probe_makes_gold_and_resets_on_disagreement(tmp_path):
    s = _store(tmp_path)
    s.add_probe("pr1", "p1", "scn", "cand", "fail", 1, "fail", 0.9, "surfaced")
    s.bump_clean_streak("p1")
    gid = grade_probe("pr1", "pass", s)  # human says pass, intended fail -> disagreement
    assert gid in {g["id"] for g in s.list_gold_items()}
    g = next(g for g in s.list_gold_items() if g["id"] == gid)
    assert g["artifact"] == "cand" and g["job_id"] is None
    assert s.get_principle("p1")["clean_streak"] == 0  # reset on disagreement
