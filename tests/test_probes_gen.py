# tests/test_probes_gen.py
from overseer.probes import is_clean, PROBE_K, CLEAN_STREAK_TARGET


def test_is_clean():
    assert is_clean("fail", 0.9, "fail") is True
    assert is_clean("fail", 0.5, "fail") is False   # low confidence
    assert is_clean("pass", 0.9, "fail") is False   # disagrees with intended
