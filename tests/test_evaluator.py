# tests/test_evaluator.py
from overseer.evaluator import _run_check, CONFIDENCE_THRESHOLD


def test_run_check_exit_zero(tmp_path):
    passed, output = _run_check(str(tmp_path), "true")
    assert passed is True
    assert "exit=0" in output


def test_run_check_exit_nonzero(tmp_path):
    passed, output = _run_check(str(tmp_path), "false")
    assert passed is False
    assert "exit=1" in output


def test_confidence_threshold_value():
    assert CONFIDENCE_THRESHOLD == 0.6
