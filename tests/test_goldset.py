# tests/test_goldset.py
from overseer.store import Store
from overseer.goldset import gold_from_feedback


def _seed(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "build X", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0", diff="some diff")
    s.add_feedback("f1", "j1", 0, "pass", note="actually fine")
    return s


def test_gold_from_feedback_is_human_only(tmp_path):
    s = _seed(tmp_path)
    gid = gold_from_feedback(s.list_feedback()[0], s)
    items = s.list_gold_items()
    assert len(items) == 1 and items[0]["id"] == gid and items[0]["human_verdict"] == "pass"
