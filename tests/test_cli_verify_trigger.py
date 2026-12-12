# tests/test_cli_verify_trigger.py
"""Tests for the verify-trigger subcommand (deterministic gate, no Claude/network)."""
import io
import json
import contextlib
import sqlite3

import pytest
from overseer import cli
from overseer.store import Store


def _run(args):
    """Run cli.main and return (rc, parsed_output)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    raw = buf.getvalue().strip()
    return rc, json.loads(raw) if raw else {}


def _brief(tmp_path):
    p = tmp_path / "b.yaml"
    p.write_text(
        "goal: G\ncheck_command: 'true'\ntarget_dir: %s\nmax_iterations: 3\n"
        % _repo(tmp_path)
    )
    return str(p)


def _repo(tmp_path):
    import subprocess
    r = tmp_path / "repo"
    r.mkdir(exist_ok=True)
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t.t")
    g("config", "user.name", "t")
    (r / "s.txt").write_text("s")
    g("add", "-A")
    g("commit", "-q", "-m", "seed")
    return str(r)


# ─── fires on high_stakes alone ───────────────────────────────────────────────

def test_fires_on_high_stakes(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item1", "--high-stakes",
    ])
    assert rc == 0
    assert out["fires"] is True
    assert "high_stakes" in out["reasons"]
    assert out["round_budget"] == 4
    assert len(out["method_sequence"]) > 0


# ─── fires on graded_abstain alone ────────────────────────────────────────────

def test_fires_on_graded_abstain(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item2", "--graded-verdict", "abstain",
    ])
    assert rc == 0
    assert out["fires"] is True
    assert "graded_abstain" in out["reasons"]
    assert out["round_budget"] == 4


# ─── fires on low_reviewer_confidence alone ───────────────────────────────────

def test_fires_on_low_reviewer_confidence(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item3",
        "--reviewer-confidence", "0.5",
    ])
    assert rc == 0
    assert out["fires"] is True
    assert "low_reviewer_confidence" in out["reasons"]
    assert out["round_budget"] == 4


# ─── does NOT fire when no conditions ─────────────────────────────────────────

def test_no_fire_when_no_conditions(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item4",
        "--reviewer-confidence", "0.9",
    ])
    assert rc == 0
    assert out["fires"] is False
    assert out["reasons"] == []
    assert out["round_budget"] == 0
    assert out["method_sequence"] == []


# ─── confidence at boundary: 0.7 does NOT fire (not strictly less) ────────────

def test_no_fire_at_confidence_exactly_07(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item5",
        "--reviewer-confidence", "0.7",
    ])
    assert rc == 0
    assert out["fires"] is False


# ─── high_stakes read from job row ────────────────────────────────────────────

def test_high_stakes_from_job_row(tmp_path):
    db = str(tmp_path / "o.db")
    brief = _brief(tmp_path)
    # Create job with --high-stakes
    rc, created = _run([
        "job-create", "--db", db, "--job-id", "hs-job", "--brief", brief,
        "--high-stakes",
    ])
    assert rc == 0, f"job-create failed: {created}"

    # verify-trigger via --job-id should pick up high_stakes from the job row
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item-hs",
        "--job-id", "hs-job",
    ])
    assert rc == 0
    assert out["fires"] is True
    assert "high_stakes" in out["reasons"]


# ─── high_stakes NOT in job row (above_paygrade only) → no fire ──────────────

def test_no_high_stakes_no_fire_from_job_row(tmp_path):
    db = str(tmp_path / "o.db")
    brief = _brief(tmp_path)
    rc, created = _run([
        "job-create", "--db", db, "--job-id", "normal-job", "--brief", brief,
    ])
    assert rc == 0

    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item-n",
        "--job-id", "normal-job",
    ])
    assert rc == 0
    assert out["fires"] is False


# ─── breaker: no graded rows → locked ─────────────────────────────────────────

def test_breaker_locked_no_graded_rows(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item6", "--high-stakes",
    ])
    assert rc == 0
    assert out["breaker_tier"] == "locked"


# ─── breaker: 4 graded held_out=1 rows (agreement 1.0) → still locked (n<5) ──

def _seed_graded_rows(store, n, agree=True, db=None):
    """Seed n graded held_out=1 rows. agree=True → reviewer_state == human_label."""
    for i in range(n):
        label = "pass"
        state = "pass" if agree else "fail"
        store.add_dataset_example(
            f"ex{i}", "ctx", "art", state, 0.9, label,
            "good", "real_run", held_out=1,
            graded_by="human", human_competence="backed",
            provenance="graded",
        )


def test_breaker_locked_n_less_than_5(tmp_path):
    db = str(tmp_path / "o.db")
    store = Store(db)
    _seed_graded_rows(store, 4, agree=True)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item7", "--high-stakes",
    ])
    assert rc == 0
    assert out["breaker_tier"] == "locked"  # n=4 < 5


# ─── breaker: 5 graded rows, agreement >= 0.70 → open ────────────────────────

def test_breaker_open_5_rows_high_agreement(tmp_path):
    db = str(tmp_path / "o.db")
    store = Store(db)
    _seed_graded_rows(store, 5, agree=True)  # agreement = 1.0
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item8", "--high-stakes",
    ])
    assert rc == 0
    assert out["breaker_tier"] == "open"


# ─── breaker: 5 graded rows, agreement < 0.70 → locked ───────────────────────

def test_breaker_locked_low_agreement(tmp_path):
    db = str(tmp_path / "o.db")
    store = Store(db)
    # 5 rows, 0 agreements (all mismatch) → agreement = 0.0
    _seed_graded_rows(store, 5, agree=False)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item9", "--high-stakes",
    ])
    assert rc == 0
    assert out["breaker_tier"] == "locked"


# ─── daily cap: 20 pending_audit rows → at_cap True, may_surface False ────────

def test_daily_cap_at_cap(tmp_path):
    db = str(tmp_path / "o.db")
    store = Store(db)
    for i in range(20):
        store.add_dataset_example(
            f"pa{i}", "ctx", "art", "pass", 0.9, "pass",
            "good", "real_run", held_out=0,
            graded_by="human", audit_status="pending_audit",
        )
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item10", "--high-stakes",
    ])
    assert rc == 0
    assert out["fires"] is True
    assert out["at_cap"] is True
    assert out["may_surface"] is False
    assert out["surfaced_ungraded"] == 20


# ─── daily cap: 19 pending_audit rows → at_cap False, may_surface True ────────

def test_daily_cap_not_at_cap(tmp_path):
    db = str(tmp_path / "o.db")
    store = Store(db)
    for i in range(19):
        store.add_dataset_example(
            f"pa{i}", "ctx", "art", "pass", 0.9, "pass",
            "good", "real_run", held_out=0,
            graded_by="human", audit_status="pending_audit",
        )
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item11", "--high-stakes",
    ])
    assert rc == 0
    assert out["fires"] is True
    assert out["at_cap"] is False
    assert out["may_surface"] is True
    assert out["surfaced_ungraded"] == 19


# ─── round_budget == 4 when fires ─────────────────────────────────────────────

def test_round_budget_is_4_when_fires(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item12", "--high-stakes",
    ])
    assert rc == 0
    assert out["round_budget"] == 4


# ─── may_surface False when not fires ────────────────────────────────────────

def test_may_surface_false_when_no_fire(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item13",
        "--reviewer-confidence", "0.9",
    ])
    assert rc == 0
    assert out["fires"] is False
    assert out["may_surface"] is False


# ─── output keys present ──────────────────────────────────────────────────────

def test_output_has_all_keys(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "item14", "--high-stakes",
    ])
    assert rc == 0
    expected_keys = {
        "fires", "reasons", "method_sequence", "round_budget",
        "breaker_tier", "surfaced_ungraded", "at_cap", "may_surface",
    }
    assert expected_keys <= set(out.keys())


# ─── T1b: calibrated confidence in verify-trigger ────────────────────────────


def _seed_overconfident_calibrator(db):
    """Fit a calibrator on overconfident data so raw 0.8 → calibrated ~0.5."""
    from overseer import cli
    import io, contextlib, json as _json

    # Seed 30 examples: conf=0.9, only half correct
    # (H4: label-add --graded-by human --held-out 1 is rejected; use Store directly)
    from overseer.store import Store as _Store
    _s = _Store(db)
    for i in range(30):
        human_label = "pass" if i < 15 else "fail"
        _s.add_dataset_example(
            f"cal{i}", "ctx", "art",
            "pass", 0.9, human_label, None,
            "real_run", 1,
            graded_by="human",
            human_competence="backed",
        )

    # Fit calibrator
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(["calibrate-confidence", "--db", db])
    assert rc == 0
    result = _json.loads(buf.getvalue())
    return result


def test_calibrated_confidence_fires_overconfident_reviewer(tmp_path):
    """T1b: raw 0.8 reviewer (normally would not fire) → calibrated ~0.5 (FIRES < 0.7)."""
    db = str(tmp_path / "cal_trig.db")
    Store(db)
    result = _seed_overconfident_calibrator(db)
    # The calibrator must have been fitted
    assert result["method"] in ("platt", "isotonic"), f"no calibrator fitted: {result}"

    # With calibrator fitted, raw=0.8 should fire (calibrated < 0.7)
    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "cal_item",
        "--reviewer-confidence", "0.8",
    ])
    assert rc == 0
    assert out["fires"] is True, (
        f"Expected fires=True with calibrated confidence, got fires={out['fires']}; out={out}"
    )
    assert "low_reviewer_confidence" in out["reasons"]
    assert out["confidence_calibrated"] is True
    # calibrated value must be less than raw
    assert out["reviewer_confidence_calibrated"] < out["reviewer_confidence_raw"]
    assert out["reviewer_confidence_calibrated"] < 0.7


def test_backward_compat_no_calibrator_raw_08_no_fire(tmp_path):
    """T1b backward-compat: no calibrator fitted → raw 0.8 unchanged → does NOT fire (0.8 >= 0.7)."""
    db = str(tmp_path / "no_cal.db")
    Store(db)
    # No calibrator seeded

    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "no_cal_item",
        "--reviewer-confidence", "0.8",
    ])
    assert rc == 0
    assert out["fires"] is False
    assert out["confidence_calibrated"] is False
    # calibrated value equals raw (identity)
    assert out["reviewer_confidence_calibrated"] == out["reviewer_confidence_raw"]


def test_calibrated_confidence_output_fields_present(tmp_path):
    """T1b: output must include reviewer_confidence_raw, reviewer_confidence_calibrated, confidence_calibrated."""
    db = str(tmp_path / "cal_fields.db")
    Store(db)

    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "fields_item",
        "--reviewer-confidence", "0.9",
    ])
    assert rc == 0
    assert "reviewer_confidence_raw" in out
    assert "reviewer_confidence_calibrated" in out
    assert "confidence_calibrated" in out


def test_calibrated_confidence_none_reviewer_confidence(tmp_path):
    """T1b: no --reviewer-confidence → calibrated fields are None/False, no crash."""
    db = str(tmp_path / "cal_none.db")
    Store(db)

    rc, out = _run([
        "verify-trigger", "--db", db, "--item", "none_item",
    ])
    assert rc == 0
    assert out["reviewer_confidence_raw"] is None
    assert out["reviewer_confidence_calibrated"] is None
    assert out["confidence_calibrated"] is False
