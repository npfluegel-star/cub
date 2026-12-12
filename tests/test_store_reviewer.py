# tests/test_store_reviewer.py
from overseer.store import Store


def _store(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "build X", "/wt", "br", "sha", 5)
    return s


def test_enriched_iteration_roundtrip(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0",
                    confidence=0.4, needs_review=1, applied_principles=["p1", "p2"], diff="a diff")
    it = s.latest_iteration("j1")
    assert it["confidence"] == 0.4 and it["needs_review"] == 1 and it["diff"] == "a diff"
    assert it["applied_principles"] == '["p1", "p2"]'


def test_iteration_defaults_backward_compatible(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0")  # old-style call
    it = s.latest_iteration("j1")
    assert it["confidence"] == 1.0 and it["needs_review"] == 0 and it["diff"] == ""


def test_principles_crud(tmp_path):
    s = _store(tmp_path)
    s.add_principle("p1", "incomplete error handling is not done", "stop-gate", source_feedback_id="f1")
    s.add_principle("p2", "syn variant", "stop-gate", is_synthetic=1)
    active = s.list_active_principles()
    assert {p["id"] for p in active} == {"p1", "p2"}
    assert next(p for p in active if p["id"] == "p2")["is_synthetic"] == 1
    s.retire_principle("p1")
    assert {p["id"] for p in s.list_active_principles()} == {"p2"}


def test_feedback_and_distilled_flag(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0")
    s.add_feedback("f1", "j1", 0, "pass", note="actually fine", structured_scores={"correctness": 5})
    assert [f["id"] for f in s.list_feedback(only_undistilled=True)] == ["f1"]
    fb = s.list_feedback()[0]
    assert fb["human_verdict"] == "pass" and fb["structured_scores"] == {"correctness": 5}
    s.mark_feedback_distilled("f1")
    assert s.list_feedback(only_undistilled=True) == []


def test_gold_items_crud(tmp_path):
    s = _store(tmp_path)
    s.add_gold_item("g1", "j1", 0, "pass", "f1")
    assert [g["id"] for g in s.list_gold_items()] == ["g1"]


def test_list_reviewable_pins_needs_review_and_excludes_reviewed(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0", confidence=0.9, needs_review=0)
    s.add_iteration("j1", 1, "rep", "fail", "x", "sha1", confidence=0.3, needs_review=1)
    rows = s.list_reviewable()
    assert [r["n"] for r in rows] == [1, 0]  # needs_review pinned first
    s.add_feedback("f1", "j1", 1, "fail")
    assert [r["n"] for r in s.list_reviewable()] == [0]  # reviewed one drops out
