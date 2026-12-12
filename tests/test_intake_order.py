import pytest
from overseer.intake import order_tasks, TaskSpec

def T(i, deps): return TaskSpec(i, i, "g", [], deps)

def test_linear_order():
    out = order_tasks([T("b", ["a"]), T("a", []), T("c", ["b"])])
    assert [t.id for t in out] == ["a", "b", "c"]

def test_diamond_valid_order():
    out = [t.id for t in order_tasks([T("a", []), T("b", ["a"]), T("c", ["a"]), T("d", ["b", "c"])])]
    assert out.index("a") < out.index("b") < out.index("d")
    assert out.index("c") < out.index("d")

def test_cycle_raises():
    with pytest.raises(ValueError):
        order_tasks([T("a", ["b"]), T("b", ["a"])])

def test_unknown_dep_raises():
    with pytest.raises(ValueError):
        order_tasks([T("a", ["nope"])])
