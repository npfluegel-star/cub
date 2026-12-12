"""Tests for `cub finetune-readiness` subcommand (Task 4).

Gate rules:
  - Only graded + adjudicated held-out gold counts (Invariant 2).
  - Corroborated is NEVER held_out=1 and must NEVER count toward readiness.
  - ready=True iff agreement >= 0.85 AND n >= 20.
  - This subcommand only REPORTS — no auto-train or auto-swap.
"""
import io
import json
import contextlib
import uuid
import pytest
from overseer import cli
from overseer.store import Store
from overseer.cli import FINETUNE_AGREEMENT_THRESHOLD, FINETUNE_MIN_GOLD


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _label_add(db, provenance, reviewer_state, human_label, held_out="1"):
    """Seed one dataset_example directly via Store (H4: label-add --graded-by human is rejected;
    use Store.add_dataset_example for test seeding)."""
    # corroborated is never held-out gold (integrity); force held=0 for corroborated
    actual_held = 0 if provenance == "corroborated" else int(held_out)
    Store(db).add_dataset_example(
        str(uuid.uuid4()), "ctx", "art",
        reviewer_state, 0.9, human_label, None,
        "real_run", actual_held,
        graded_by="human",
        human_competence="backed",
        provenance=provenance,
    )


# ── AC1: not ready when no gold (empty DB) ───────────────────────────────────

def test_finetune_not_ready_empty_db(tmp_path):
    """Empty DB → ready=False, reason mentions 'no graded/adjudicated'."""
    db = str(tmp_path / "ft.db")
    Store(db)  # create schema

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    assert data["ready"] is False
    assert data["agreement"] is None
    assert data["n"] == 0
    assert any("no graded/adjudicated" in r for r in data["reasons"])
    assert data["threshold_agreement"] == FINETUNE_AGREEMENT_THRESHOLD
    assert data["threshold_n"] == FINETUNE_MIN_GOLD
    assert "note" in data
    assert "Corroborated" in data["note"]


# ── AC2: not ready when n < 20 even at agreement 1.0 ─────────────────────────

def test_finetune_not_ready_insufficient_gold(tmp_path):
    """5 graded held-out rows with agreement=1.0 → n < 20 → not ready."""
    db = str(tmp_path / "ft.db")
    Store(db)

    for _ in range(5):
        _label_add(db, "graded", "pass", "pass", held_out="1")

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    assert data["ready"] is False
    assert data["n"] == 5
    assert data["agreement"] == 1.0
    assert any("insufficient gold" in r for r in data["reasons"])
    assert f"5 < {FINETUNE_MIN_GOLD}" in data["reasons"][0] or \
        any(f"5 < {FINETUNE_MIN_GOLD}" in r for r in data["reasons"])


# ── AC3: not ready when n >= 20 but agreement < 0.85 ─────────────────────────

def test_finetune_not_ready_low_agreement(tmp_path):
    """20 graded rows with ~0.5 agreement → not ready."""
    db = str(tmp_path / "ft.db")
    Store(db)

    # 10 matching + 10 mismatching = agreement 0.5
    for _ in range(10):
        _label_add(db, "graded", "pass", "pass", held_out="1")
    for _ in range(10):
        _label_add(db, "graded", "pass", "fail", held_out="1")

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    assert data["ready"] is False
    assert data["n"] == 20
    assert data["agreement"] == pytest.approx(0.5)
    assert any("agreement" in r for r in data["reasons"])
    assert any(str(FINETUNE_AGREEMENT_THRESHOLD) in r for r in data["reasons"])


# ── AC4: ready when n >= 20 AND agreement >= 0.85 ────────────────────────────

def test_finetune_ready_passing(tmp_path):
    """20 graded matching rows → ready=True, reasons=[]."""
    db = str(tmp_path / "ft.db")
    Store(db)

    for _ in range(20):
        _label_add(db, "graded", "pass", "pass", held_out="1")

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    assert data["ready"] is True
    assert data["n"] == 20
    assert data["agreement"] == pytest.approx(1.0)
    assert data["reasons"] == []


# ── AC5: corroborated NEVER counts ───────────────────────────────────────────

def test_finetune_corroborated_excluded_when_passing(tmp_path):
    """20 graded+adjudicated matching rows → ready=True even with corroborated rows added;
    n counts ONLY the 20 graded/adjudicated."""
    db = str(tmp_path / "ft.db")
    Store(db)

    for _ in range(20):
        _label_add(db, "graded", "pass", "pass", held_out="1")

    # Corroborated rows (CLI forces held_out=0, provenance filter excludes them)
    for _ in range(5):
        _label_add(db, "corroborated", "pass", "pass", held_out="0")

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    # n must be exactly 20 (corroborated excluded)
    assert data["n"] == 20, f"expected n=20 (corroborated excluded), got {data['n']}"
    assert data["ready"] is True


def test_finetune_corroborated_only_not_ready(tmp_path):
    """Only corroborated rows → ready=False (corroborated never counts)."""
    db = str(tmp_path / "ft.db")
    Store(db)

    for _ in range(30):
        _label_add(db, "corroborated", "pass", "pass", held_out="0")

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    assert data["ready"] is False
    assert data["n"] == 0
    assert data["agreement"] is None
    assert any("no graded/adjudicated" in r for r in data["reasons"])


# ── AC6: graded + adjudicated both contribute ────────────────────────────────

def test_finetune_graded_and_adjudicated_combine(tmp_path):
    """10 graded + 10 adjudicated matching rows → n=20, ready=True."""
    db = str(tmp_path / "ft.db")
    Store(db)

    for _ in range(10):
        _label_add(db, "graded", "pass", "pass", held_out="1")
    for _ in range(10):
        _label_add(db, "adjudicated", "pass", "pass", held_out="1")

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    assert data["n"] == 20
    assert data["agreement"] == pytest.approx(1.0)
    assert data["ready"] is True


# ── AC7: corroborated excluded in borderline scenario ────────────────────────

def test_finetune_corroborated_does_not_tip_n_to_20(tmp_path):
    """15 graded + 10 corroborated → n=15 (not 25), still not ready."""
    db = str(tmp_path / "ft.db")
    Store(db)

    for _ in range(15):
        _label_add(db, "graded", "pass", "pass", held_out="1")
    for _ in range(10):
        _label_add(db, "corroborated", "pass", "pass", held_out="0")

    rc, out = _run(["finetune-readiness", "--db", db])
    assert rc == 0
    data = json.loads(out)

    assert data["n"] == 15, f"expected n=15 (corroborated excluded), got {data['n']}"
    assert data["ready"] is False
    assert any("insufficient gold" in r for r in data["reasons"])
