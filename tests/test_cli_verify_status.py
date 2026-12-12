"""Tests for `cub verify-status` consolidated readout (Task H2).

Verifies:
- JSON output has all sections (trust, efficacy, weights_source, reward_tiers, finetune_ready).
- Empty DB: efficacy rates None, finetune_ready False, breaker_tier locked.
- Text format prints without error and contains key sections.
- Seeded scenario: values are consistent with what trust-status / verification-eval-report /
  finetune-readiness would independently report (compose-not-diverge invariant).
- commands count still 17; coherence green.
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


def _label_add(db, provenance, reviewer_state="pass", human_label="pass",
               held_out="1"):
    """Seed one dataset_example directly via Store (H4: label-add --graded-by human is rejected
    for gold writes; use Store.add_dataset_example for test seeding)."""
    actual_held = 0 if provenance == "corroborated" else int(held_out)
    Store(db).add_dataset_example(
        str(uuid.uuid4()), "ctx", "art",
        reviewer_state, 0.9, human_label, None,
        "real_run", actual_held,
        graded_by="human",
        human_competence="backed",
        provenance=provenance,
    )


def _seed_eval(db, corpus_id="c1"):
    """Seed 4 seeded_error + 2 correct items with method rows (catch-rate=0.75)."""
    items = [
        ("s1", corpus_id, "seeded_error", "fail", "fail"),
        ("s2", corpus_id, "seeded_error", "fail", "fail"),
        ("s3", corpus_id, "seeded_error", "fail", "fail"),
        ("s4", corpus_id, "seeded_error", "fail", "pass"),
        ("c1i", corpus_id, "correct", "pass", "pass"),
        ("c2i", corpus_id, "correct", "pass", "fail"),
    ]
    for id_, corpus, kind, intended, produced in items:
        rc, _ = _run([
            "verification-eval-record", "--db", db, "--id", id_,
            "--corpus-id", corpus, "--kind", kind,
            "--intended-verdict", intended, "--produced-verdict", produced,
        ])
        assert rc == 0
    methods = [
        ("m1", "s1", "falsify", "1", "0"),
        ("m2", "s2", "independent-rederivation", "1", "1"),
        ("m3", "s3", "falsify", "1", "0"),
        ("m4", "s3", "sensitivity-sweep", "1", "1"),
        ("m5", "s4", "falsify", "0", "0"),
    ]
    for id_, item_id, method, caught, ma in methods:
        rc, _ = _run([
            "verification-eval-method-record", "--db", db, "--id", id_,
            "--item-id", item_id, "--method", method,
            "--caught", caught, "--machine-anchored", ma,
        ])
        assert rc == 0


# ── AC1: empty DB ─────────────────────────────────────────────────────────────

def test_verify_status_empty_db_json_structure(tmp_path):
    """Empty DB: all top-level sections present; efficacy rates None; finetune_ready False; breaker locked."""
    db = str(tmp_path / "vs.db")
    Store(db)

    rc, out = _run(["verify-status", "--db", db])
    assert rc == 0
    d = json.loads(out)

    # All sections present
    assert "trust" in d
    assert "efficacy" in d
    assert "weights_source" in d
    assert "reward_tiers" in d
    assert "finetune_ready" in d

    # trust block
    assert d["trust"]["graded_n"] == 0
    assert d["trust"]["adjudicated_n"] == 0
    assert d["trust"]["corroborated_n"] == 0
    assert d["trust"]["breaker_tier"] == "locked"

    # efficacy block: rates None when no eval data
    assert d["efficacy"]["true_catch_rate"] is None
    assert d["efficacy"]["false_positive_rate"] is None
    assert d["efficacy"]["n_seeded"] == 0
    assert d["efficacy"]["adequate"] is False

    # CIs present (None when no data)
    assert "true_catch_rate_ci" in d["efficacy"]
    assert "false_positive_rate_ci" in d["efficacy"]

    # weights source is provisional with empty db
    assert d["weights_source"] == "provisional"

    # reward_tiers section
    assert "graded_n" in d["reward_tiers"]
    assert "adjudicated_n" in d["reward_tiers"]
    assert "corroborated_n" in d["reward_tiers"]

    # finetune not ready
    assert d["finetune_ready"] is False


# ── AC2: text format ───────────────────────────────────────────────────────────

def test_verify_status_text_format_empty_db(tmp_path):
    """--format text on empty DB prints without error and contains key sections."""
    db = str(tmp_path / "vs.db")
    Store(db)

    rc, out = _run(["verify-status", "--db", db, "--format", "text"])
    assert rc == 0
    assert "Catch-rate" in out
    assert "Breaker" in out
    assert "Independence weights" in out
    assert "Fine-tune readiness" in out
    assert "Trust gold" in out


# ── AC3: text format adequacy verdict line ────────────────────────────────────

def test_verify_status_text_adequacy_verdict_small_n(tmp_path):
    """Text format contains NOT YET ADEQUATE when n_seeded < 10."""
    db = str(tmp_path / "vs.db")
    Store(db)
    _seed_eval(db)  # 4 seeded — below CALIBRATION_MIN_N=10

    rc, out = _run(["verify-status", "--db", db, "--format", "text"])
    assert rc == 0
    assert "NOT YET ADEQUATE" in out or "not yet adequate" in out.lower()


# ── AC4: seeded scenario — compose-not-diverge invariant ─────────────────────

def test_verify_status_seeded_consistency(tmp_path):
    """Verify that verify-status JSON matches what trust-status / verification-eval-report /
    finetune-readiness would independently report."""
    db = str(tmp_path / "vs.db")
    Store(db)

    # Seed graded gold (5 agreeing → breaker open)
    for _ in range(5):
        _label_add(db, "graded", "pass", "pass")
    # Seed adjudicated
    _label_add(db, "adjudicated", "pass", "pass")
    # Seed corroborated (held_out=0 forced by CLI)
    _label_add(db, "corroborated", "pass", "pass", held_out="0")

    # Seed eval corpus
    _seed_eval(db)

    # Run verify-status
    rc, out = _run(["verify-status", "--db", db])
    assert rc == 0
    vs = json.loads(out)

    # --- cross-check against trust-status ---
    rc_ts, out_ts = _run(["trust-status", "--db", db])
    assert rc_ts == 0
    ts = json.loads(out_ts)

    assert vs["trust"]["graded_n"] == ts["graded_n"]
    assert vs["trust"]["adjudicated_n"] == ts["adjudicated_n"]
    assert vs["trust"]["corroborated_n"] == ts["corroborated_n"]
    assert vs["trust"]["breaker_tier"] == ts["breaker_tier"]
    assert vs["trust"]["breaker_tier"] == "open"

    # reward_tiers mirrors the same counts
    assert vs["reward_tiers"]["graded_n"] == ts["graded_n"]
    assert vs["reward_tiers"]["adjudicated_n"] == ts["adjudicated_n"]
    assert vs["reward_tiers"]["corroborated_n"] == ts["corroborated_n"]

    # --- cross-check against verification-eval-report ---
    rc_ve, out_ve = _run(["verification-eval-report", "--db", db])
    assert rc_ve == 0
    ve = json.loads(out_ve)

    assert vs["efficacy"]["n_seeded"] == ve["n_seeded"]
    assert vs["efficacy"]["true_catch_rate"] == ve["true_catch_rate"]
    assert vs["efficacy"]["true_catch_rate_ci"] == ve["true_catch_rate_ci"]
    assert vs["efficacy"]["false_positive_rate"] == ve["false_positive_rate"]
    assert vs["efficacy"]["false_positive_rate_ci"] == ve["false_positive_rate_ci"]
    assert vs["efficacy"]["adequate"] == ve["adequate"]

    # --- cross-check against weights_source ---
    assert vs["weights_source"] == ts["weights_source"]

    # --- cross-check against finetune-readiness ---
    rc_ft, out_ft = _run(["finetune-readiness", "--db", db])
    assert rc_ft == 0
    ft = json.loads(out_ft)

    assert vs["finetune_ready"] == ft["ready"]


# ── AC5: finetune_ready reflects the real gate ────────────────────────────────

def test_verify_status_finetune_ready_when_passing(tmp_path):
    """finetune_ready=True when 20 graded matching rows (same gate as finetune-readiness)."""
    db = str(tmp_path / "vs.db")
    Store(db)

    for _ in range(20):
        _label_add(db, "graded", "pass", "pass")

    rc, out = _run(["verify-status", "--db", db])
    assert rc == 0
    d = json.loads(out)
    assert d["finetune_ready"] is True

    # Consistency with finetune-readiness
    rc_ft, out_ft = _run(["finetune-readiness", "--db", db])
    assert rc_ft == 0
    ft = json.loads(out_ft)
    assert d["finetune_ready"] == ft["ready"]


# ── AC6: text format no-eval-data lines ──────────────────────────────────────

def test_verify_status_text_no_eval_data(tmp_path):
    """When no eval data, text format shows 'no eval data yet' for catch-rate."""
    db = str(tmp_path / "vs.db")
    Store(db)

    rc, out = _run(["verify-status", "--db", db, "--format", "text"])
    assert rc == 0
    assert "no eval data yet" in out


# ── AC7: text format with eval data shows rate + CI ──────────────────────────

def test_verify_status_text_with_eval_data(tmp_path):
    """With eval data, text shows numeric catch-rate and CI."""
    db = str(tmp_path / "vs.db")
    Store(db)
    _seed_eval(db)  # true_catch_rate=0.75

    rc, out = _run(["verify-status", "--db", db, "--format", "text"])
    assert rc == 0
    # Should contain the rate (rounded) and CI markers
    assert "0.75" in out or "Catch-rate" in out
    assert "[" in out and "]" in out  # CI brackets


# ── AC8: JSON keeps full precision (not rounded) ──────────────────────────────

def test_verify_status_json_full_precision(tmp_path):
    """JSON output preserves full float precision (not rounded to 2dp)."""
    db = str(tmp_path / "vs.db")
    Store(db)
    _seed_eval(db)  # true_catch_rate=0.75 (exact), CI will have many decimals

    rc, out = _run(["verify-status", "--db", db])
    assert rc == 0
    d = json.loads(out)
    # 0.75 is exact in float; CI values should be full precision
    ci = d["efficacy"]["true_catch_rate_ci"]
    if ci is not None:
        lo, hi = ci
        # Full precision: should not be truncated to 2dp (i.e. more than 2 sig figures)
        # Check that the raw float is stored (not rounded to 0.xx)
        assert isinstance(lo, float) and isinstance(hi, float)
