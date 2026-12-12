# tests/test_metrics_helpers.py
"""Tests for _brier and _ece pure calibration metric helpers in cli.py."""
import pytest
from overseer.cli import _brier, _ece


# ---------------------------------------------------------------------------
# _brier
# ---------------------------------------------------------------------------

def test_brier_empty_returns_zero():
    assert _brier([]) == 0.0


def test_brier_perfect_correct():
    """p=1, actual=1 → (1-1)^2 = 0.0"""
    assert _brier([(1.0, 1)]) == pytest.approx(0.0)


def test_brier_perfect_wrong():
    """p=1, actual=0 → (1-0)^2 = 1.0"""
    assert _brier([(1.0, 0)]) == pytest.approx(1.0)


def test_brier_known_mid_value():
    """Known set: (0.9,1),(0.4,0),(0.7,1) → mean of (0.1^2, 0.4^2, 0.3^2)."""
    pairs = [(0.9, 1), (0.4, 0), (0.7, 1)]
    expected = (0.1**2 + 0.4**2 + 0.3**2) / 3
    assert _brier(pairs) == pytest.approx(expected)


def test_brier_uniform_high_confidence_all_correct():
    """All predictions at p=0.8 and all correct → mean((0.8-1)^2)=0.04."""
    pairs = [(0.8, 1)] * 10
    assert _brier(pairs) == pytest.approx(0.04)


def test_brier_fifty_fifty():
    """p=0.5, actual=0 and p=0.5, actual=1 → mean(0.25, 0.25)=0.25."""
    pairs = [(0.5, 0), (0.5, 1)]
    assert _brier(pairs) == pytest.approx(0.25)


# ---------------------------------------------------------------------------
# _ece
# ---------------------------------------------------------------------------

def test_ece_empty_returns_zero():
    assert _ece([]) == 0.0


def test_ece_perfectly_calibrated():
    """10 examples at conf=0.7, 7 correct → accuracy=0.7, |conf-acc|=0 → ECE=0."""
    pairs = [(0.7, 1)] * 7 + [(0.7, 0)] * 3
    # All fall in the same bin; avg_conf=0.7, accuracy=0.7 → ECE=0
    assert _ece(pairs) == pytest.approx(0.0, abs=1e-10)


def test_ece_overconfident_set():
    """conf=0.9 for all, 50% accurate → ECE ≈ |0.9 - 0.5| = 0.4."""
    pairs = [(0.9, 1), (0.9, 0), (0.9, 1), (0.9, 0),
             (0.9, 1), (0.9, 0), (0.9, 1), (0.9, 0)]
    # All in the same bin (bin 8 of 10): avg_conf=0.9, accuracy=0.5
    ece = _ece(pairs)
    assert ece == pytest.approx(0.4, abs=1e-10)


def test_ece_confidence_one_all_correct():
    """conf=1.0 and all correct → ECE=0 (perfectly calibrated)."""
    pairs = [(1.0, 1)] * 5
    assert _ece(pairs) == pytest.approx(0.0)


def test_ece_confidence_zero_all_wrong():
    """conf=0.0 and all incorrect → ECE=0 (predicting 0 and being wrong is like predicting 0 correctly)."""
    pairs = [(0.0, 0)] * 5
    assert _ece(pairs) == pytest.approx(0.0)


def test_ece_bins_parameter():
    """_ece accepts custom bin count; still returns 0 for perfectly calibrated data."""
    pairs = [(0.5, 1)] * 5 + [(0.5, 0)] * 5
    ece5 = _ece(pairs, bins=5)
    assert ece5 == pytest.approx(0.0)


def test_ece_two_distinct_bins():
    """Two groups in separate bins, each perfectly calibrated → ECE ≈ 0."""
    # Group A: conf=0.2, 2/10 correct → accuracy=0.2 → |0.2-0.2|=0
    # Group B: conf=0.8, 8/10 correct → accuracy=0.8 → |0.8-0.8|=0
    pairs = ([(0.2, 1)] * 2 + [(0.2, 0)] * 8 +
             [(0.8, 1)] * 8 + [(0.8, 0)] * 2)
    assert _ece(pairs) == pytest.approx(0.0, abs=1e-10)
