# tests/test_cli_audit.py
"""Tests for set-agreement, get-agreement, and audit-decide CLI commands (PSG Task 2)."""
import json
import pytest
from overseer.store import Store
from tests.test_cli_core import _run


# ---------------------------------------------------------------------------
# set-agreement / get-agreement round-trip
# ---------------------------------------------------------------------------

def test_set_agreement_prints_ok(tmp_path):
    """set-agreement must print {"ok": true}."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run(["set-agreement", "--db", db, "--value", "0.80", "--n", "20"])
    assert rc == 0
    assert json.loads(out) == {"ok": True}


def test_get_agreement_returns_empty_dict_when_none(tmp_path):
    """get-agreement returns {} when no calibration row exists."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run(["get-agreement", "--db", db])
    assert rc == 0
    assert json.loads(out) == {}


def test_set_and_get_agreement_roundtrip(tmp_path):
    """set-agreement then get-agreement returns the stored values."""
    db = str(tmp_path / "o.db"); Store(db)
    _run(["set-agreement", "--db", db, "--value", "0.75", "--n", "15"])
    rc, out = _run(["get-agreement", "--db", db])
    assert rc == 0
    cal = json.loads(out)
    assert cal["agreement"] == 0.75
    assert cal["n_gold"] == 15
    assert cal["prev_agreement"] is None


def test_set_agreement_second_call_updates_prev(tmp_path):
    """Second set-agreement call carries current → prev_agreement."""
    db = str(tmp_path / "o.db"); Store(db)
    _run(["set-agreement", "--db", db, "--value", "0.70", "--n", "10"])
    _run(["set-agreement", "--db", db, "--value", "0.88", "--n", "25"])
    rc, out = _run(["get-agreement", "--db", db])
    cal = json.loads(out)
    assert cal["agreement"] == 0.88
    assert cal["prev_agreement"] == 0.70


# ---------------------------------------------------------------------------
# audit-decide --rate-only (deterministic ramp checks)
# ---------------------------------------------------------------------------

def test_audit_decide_no_calibration_rate_one_third(tmp_path):
    """No calibration row → rate = 1/3 (bootstrap)."""
    db = str(tmp_path / "o.db"); Store(db)
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    assert rc == 0
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 3)
    assert "reason" in d
    assert "audit" not in d  # --rate-only: no draw


def test_audit_decide_low_n_gold_rate_one_third(tmp_path):
    """n_gold < 5 → rate = 1/3 even if agreement is high."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.90, 4)  # n_gold=4 < 5 → bootstrap
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 3)


def test_audit_decide_agreement_below_070_rate_one_third(tmp_path):
    """agreement < 0.70 → rate = 1/3."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.65, 10)
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 3)


def test_audit_decide_agreement_070_to_085_rate_one_eighth(tmp_path):
    """0.70 <= agreement < 0.85 → rate = 1/8."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.77, 10)
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 8)


def test_audit_decide_agreement_at_070_boundary_is_one_eighth(tmp_path):
    """agreement == 0.70 should be 1/8 (lower bound inclusive)."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.70, 10)
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 8)


def test_audit_decide_agreement_at_085_boundary_is_one_twentieth(tmp_path):
    """agreement == 0.85 → rate = 1/20 (lower bound inclusive)."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.85, 10)
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 20)


def test_audit_decide_agreement_above_085_rate_one_twentieth(tmp_path):
    """agreement >= 0.85 → rate = 1/20."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.92, 20)
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 20)


# ---------------------------------------------------------------------------
# drift bump tests
# ---------------------------------------------------------------------------

def test_audit_decide_drift_bump_from_one_eighth_to_one_third_at_exact_threshold(tmp_path):
    """Drop == 0.1 (exact threshold) from prev: 1/8 tier → bumped to 1/3."""
    db = str(tmp_path / "o.db"); s = Store(db)
    # prev=0.90, current=0.80 → drop=0.10 → bump up one tier
    s.set_agreement(0.90, 20)  # sets agreement=0.90
    s.set_agreement(0.80, 20)  # prev_agreement=0.90, agreement=0.80
    # Without drift: 0.80 → 1/8; prev drop = 0.10 → bump to 1/3
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    # 0.80 is in 1/8 tier, drift bump → 1/3
    assert d["rate"] == pytest.approx(1 / 3)


def test_audit_decide_drift_bump_from_one_eighth_to_one_third(tmp_path):
    """Drop >= 0.1 when base tier is 1/8 → bumped to 1/3."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.90, 20)  # prev will be 0.90
    s.set_agreement(0.75, 20)  # drop = 0.15 >= 0.10; base tier 1/8 → bump 1/3
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 3)


def test_audit_decide_drift_bump_from_one_third_stays_one_third(tmp_path):
    """Drop >= 0.1 when already at 1/3 tier → stays 1/3 (can't go higher)."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.75, 20)  # prev
    s.set_agreement(0.60, 20)  # drop=0.15; base tier 1/3 → stays 1/3
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 3)


def test_audit_decide_no_bump_when_drop_below_threshold(tmp_path):
    """Drop < 0.1 should NOT trigger a bump."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.90, 20)  # prev
    s.set_agreement(0.82, 20)  # drop=0.08 < 0.10 → no bump; 0.82 → 1/8
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 8)


def test_audit_decide_drift_bump_from_one_twentieth_when_drop_0_1(tmp_path):
    """Exact drop of 0.1 from prev at 1/20 tier → bumped to 1/8."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.95, 20)  # prev
    s.set_agreement(0.85, 20)  # drop=0.10; base tier 1/20 → bump to 1/8
    rc, out = _run(["audit-decide", "--db", db, "--rate-only"])
    d = json.loads(out)
    assert d["rate"] == pytest.approx(1 / 8)


# ---------------------------------------------------------------------------
# audit-decide Bernoulli draw (no --rate-only)
# ---------------------------------------------------------------------------

def test_audit_decide_with_draw_returns_audit_field(tmp_path):
    """Without --rate-only, audit-decide must include 'audit' boolean in output."""
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.90, 20)
    rc, out = _run(["audit-decide", "--db", db])
    assert rc == 0
    d = json.loads(out)
    assert "audit" in d
    assert isinstance(d["audit"], bool)
    assert "rate" in d
    assert "reason" in d


def test_audit_decide_draw_true_when_random_below_rate(tmp_path, monkeypatch):
    """monkeypatch random.random → 0.0 (<= any p) → audit=True."""
    import random
    monkeypatch.setattr(random, "random", lambda: 0.0)
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.90, 20)  # rate=1/20
    rc, out = _run(["audit-decide", "--db", db])
    d = json.loads(out)
    assert d["audit"] is True


def test_audit_decide_draw_false_when_random_above_rate(tmp_path, monkeypatch):
    """monkeypatch random.random → 1.0 (> any p) → audit=False."""
    import random
    monkeypatch.setattr(random, "random", lambda: 1.0)
    db = str(tmp_path / "o.db"); s = Store(db)
    s.set_agreement(0.90, 20)  # rate=1/20
    rc, out = _run(["audit-decide", "--db", db])
    d = json.loads(out)
    assert d["audit"] is False


# ---------------------------------------------------------------------------
# _audit_rate helper is importable at module level
# ---------------------------------------------------------------------------

def test_audit_rate_is_module_level():
    """_audit_rate must be importable from overseer.cli at module level (not nested)."""
    from overseer.cli import _audit_rate
    assert callable(_audit_rate)


def test_audit_rate_none_cal_returns_one_third():
    """_audit_rate(None) → (1/3, reason)."""
    from overseer.cli import _audit_rate
    rate, reason = _audit_rate(None)
    assert rate == pytest.approx(1 / 3)
    assert isinstance(reason, str)


def test_audit_rate_all_tiers_via_helper():
    """_audit_rate helper returns correct rates for each tier (no DB needed)."""
    from overseer.cli import _audit_rate

    # bootstrap: n_gold < 5
    rate, _ = _audit_rate({"agreement": 0.90, "n_gold": 4, "prev_agreement": None})
    assert rate == pytest.approx(1 / 3)

    # low agreement
    rate, _ = _audit_rate({"agreement": 0.65, "n_gold": 10, "prev_agreement": None})
    assert rate == pytest.approx(1 / 3)

    # mid tier
    rate, _ = _audit_rate({"agreement": 0.77, "n_gold": 10, "prev_agreement": None})
    assert rate == pytest.approx(1 / 8)

    # high tier
    rate, _ = _audit_rate({"agreement": 0.90, "n_gold": 10, "prev_agreement": None})
    assert rate == pytest.approx(1 / 20)


def test_audit_rate_drift_bump_via_helper():
    """_audit_rate applies drift bump when prev_agreement drops by >= 0.1."""
    from overseer.cli import _audit_rate

    # 1/20 base + drop=0.10 → 1/8
    rate, reason = _audit_rate({"agreement": 0.85, "n_gold": 20, "prev_agreement": 0.95})
    assert rate == pytest.approx(1 / 8)
    assert "drift" in reason.lower() or "bump" in reason.lower()

    # 1/8 base + drop=0.15 → 1/3
    rate, _ = _audit_rate({"agreement": 0.75, "n_gold": 20, "prev_agreement": 0.90})
    assert rate == pytest.approx(1 / 3)

    # 1/3 base + drop → stays 1/3
    rate, _ = _audit_rate({"agreement": 0.60, "n_gold": 20, "prev_agreement": 0.75})
    assert rate == pytest.approx(1 / 3)
