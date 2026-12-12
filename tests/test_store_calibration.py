# tests/test_store_calibration.py
"""Tests for calibration table: set_agreement / get_agreement methods."""
import sqlite3
import time
from overseer.store import Store


def test_get_agreement_returns_none_when_absent(tmp_path):
    """get_agreement must return None if no calibration row exists yet."""
    s = Store(str(tmp_path / "o.db"))
    assert s.get_agreement() is None


def test_set_agreement_stores_and_get_returns_dict(tmp_path):
    """set_agreement stores the row; get_agreement returns a dict with expected keys."""
    s = Store(str(tmp_path / "o.db"))
    s.set_agreement(0.85, 20)
    row = s.get_agreement()
    assert row is not None
    assert row["agreement"] == 0.85
    assert row["n_gold"] == 20
    assert row["prev_agreement"] is None
    assert row["updated_at"] is not None


def test_set_agreement_carries_prev_on_update(tmp_path):
    """On second call, existing agreement carries into prev_agreement."""
    s = Store(str(tmp_path / "o.db"))
    s.set_agreement(0.75, 10)
    s.set_agreement(0.90, 25)
    row = s.get_agreement()
    assert row["agreement"] == 0.90
    assert row["n_gold"] == 25
    assert row["prev_agreement"] == 0.75


def test_set_agreement_multiple_updates_carry_prev_correctly(tmp_path):
    """Each update: prev_agreement = the PREVIOUS agreement (not earlier ones)."""
    s = Store(str(tmp_path / "o.db"))
    s.set_agreement(0.60, 5)
    s.set_agreement(0.70, 10)
    s.set_agreement(0.80, 15)
    row = s.get_agreement()
    assert row["agreement"] == 0.80
    assert row["prev_agreement"] == 0.70  # NOT 0.60


def test_set_agreement_updates_updated_at(tmp_path):
    """updated_at should be refreshed on each call."""
    s = Store(str(tmp_path / "o.db"))
    before = time.time()
    s.set_agreement(0.80, 10)
    row = s.get_agreement()
    assert row["updated_at"] >= before


def test_calibration_table_exists_after_migration(tmp_path):
    """Migration v6 must create the calibration table."""
    db = str(tmp_path / "o.db")
    Store(db)
    tables = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    assert "calibration" in tables


def test_calibration_singleton_constraint(tmp_path):
    """Only one row (id=1) should exist in the calibration table."""
    s = Store(str(tmp_path / "o.db"))
    s.set_agreement(0.80, 10)
    s.set_agreement(0.90, 20)
    db = str(tmp_path / "o.db")
    count = sqlite3.connect(db).execute("SELECT COUNT(*) FROM calibration").fetchone()[0]
    assert count == 1
