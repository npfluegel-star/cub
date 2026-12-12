# tests/test_wilson_ci.py
"""Focused tests for the Wilson score interval helper (statistical honesty H1)."""
from overseer.store import _wilson_ci


def test_wilson_small_sample_known_fixture():
    # k=3, n=4 -> approximately [0.301, 0.954] (Wilson score interval, z=1.96).
    ci = _wilson_ci(3, 4)
    assert ci is not None
    lo, hi = ci
    assert abs(lo - 0.301) < 0.005
    assert abs(hi - 0.954) < 0.005


def test_wilson_zero_n_returns_none():
    assert _wilson_ci(0, 0) is None


def test_wilson_all_successes_clamps_high():
    # k=10, n=10 -> upper bound clamps to 1.0, lower strictly below 1.0.
    ci = _wilson_ci(10, 10)
    assert ci is not None
    lo, hi = ci
    assert hi == 1.0
    assert lo < 1.0


def test_wilson_zero_successes_clamps_low():
    # k=0, n=10 -> lower bound clamps to 0.0.
    ci = _wilson_ci(0, 10)
    assert ci is not None
    lo, hi = ci
    assert lo == 0.0
    assert hi > 0.0


def test_wilson_always_clamped_within_unit_interval():
    for k, n in [(0, 1), (1, 1), (1, 2), (3, 4), (0, 10), (10, 10), (7, 13)]:
        ci = _wilson_ci(k, n)
        assert ci is not None
        lo, hi = ci
        assert 0.0 <= lo <= hi <= 1.0
