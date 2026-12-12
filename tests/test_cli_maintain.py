"""Tests for `cub maintain`, `cub review-db-path`, and related P3 features.

All tests use $CUB_REVIEW_DB → tmp path so the real ~/.cub is NEVER touched.

GUARDRAIL assertions (load-bearing):
- maintain NEVER trains/promotes a reward model
- maintain NEVER writes gold (dataset_examples held_out/gold count unchanged)
- calibrate-confidence stays identity below 10 human-backed pairs
- policy-update touches only policy_value
- maintain marker advances so a second call with no new outcomes → policy_refit:false
"""

import contextlib
import io
import json
import os
import pathlib
import shutil
import sqlite3

import pytest

from overseer.store import Store
from overseer import cli
from overseer.cli import build_briefing


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, env_overrides=None):
    """Run cli.main with args; capture stdout; return (rc, parsed_json_or_text)."""
    buf = io.StringIO()
    old_env = {}
    try:
        if env_overrides:
            for k, v in env_overrides.items():
                old_env[k] = os.environ.get(k)
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        with contextlib.redirect_stdout(buf):
            rc = cli.main(args)
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    text = buf.getvalue().strip()
    return rc, text


def _run_json(args, env_overrides=None):
    rc, text = _run(args, env_overrides)
    return rc, json.loads(text)


def _seed_decisions_with_outcomes(store, n, decision_point="route", action="cub-worker",
                                   reward=1.0, id_prefix=None):
    """Seed n decision_log rows with backfilled outcomes."""
    # Use action in prefix to avoid ID collisions when called multiple times with different actions
    prefix = id_prefix or f"maint-dec-{decision_point}-{action}"
    existing = store.list_decision_log()
    offset = len(existing)
    for i in range(n):
        row_id = f"{prefix}-{offset + i}"
        store.add_decision_log(
            id=row_id,
            job_id=f"job-{offset + i}",
            n=offset + i,
            decision_point=decision_point,
            context={"task_type": "coding"},
            action=action,
        )
        store.set_decision_log_outcome(row_id, "passed", reward)


def _seed_human_backed_gold(store, n, rev_state="pass", human_label="pass"):
    """Seed n held-out human-backed pairs in dataset_examples."""
    for i in range(n):
        store.add_dataset_example(
            id=f"gold-{i}",
            task_context=f"task {i}",
            artifact=f"artifact {i}",
            reviewer_state=rev_state,
            reviewer_confidence=0.8,
            human_label=human_label,
            quality=None,
            source="real_run",
            held_out=1,
            est_marginal_gain=None,
            graded_by="human",
            audit_status="human_confirmed",
            human_confidence=None,
            human_competence="backed",
            sampled_by=None,
            provenance="graded",
            crosscheck_item=None,
        )


# ---------------------------------------------------------------------------
# Migration v42: maintenance_state table
# ---------------------------------------------------------------------------

def test_migration_42_creates_maintenance_state(tmp_path):
    db = str(tmp_path / "m42.db")
    Store(db)
    conn = sqlite3.connect(db)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    assert "maintenance_state" in tables, f"maintenance_state table missing; tables={tables}"
    cols = {r[1] for r in conn.execute("PRAGMA table_info(maintenance_state)").fetchall()}
    expected = {"id", "last_policy_refit_at", "last_outcome_count", "updated_at"}
    assert expected <= cols, f"missing columns: {expected - cols}"


def test_migration_42_in_schema_migrations(tmp_path):
    db = str(tmp_path / "m42v.db")
    Store(db)
    versions = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT version FROM schema_migrations"
    ).fetchall()}
    assert 42 in versions, f"migration 42 not found; versions={versions}"


# ---------------------------------------------------------------------------
# Store: get_maintenance_state / set_maintenance_state / count_decision_outcomes
# ---------------------------------------------------------------------------

def test_get_maintenance_state_defaults(tmp_path):
    store = Store(str(tmp_path / "ms.db"))
    state = store.get_maintenance_state()
    assert state["last_policy_refit_at"] is None
    assert state["last_outcome_count"] == 0


def test_set_maintenance_state_round_trip(tmp_path):
    import time
    store = Store(str(tmp_path / "ms2.db"))
    ts = time.time()
    store.set_maintenance_state(last_policy_refit_at=ts, last_outcome_count=7)
    state = store.get_maintenance_state()
    assert state["last_outcome_count"] == 7
    assert abs(state["last_policy_refit_at"] - ts) < 1.0


def test_count_decision_outcomes_empty(tmp_path):
    store = Store(str(tmp_path / "co.db"))
    assert store.count_decision_outcomes() == 0


def test_count_decision_outcomes_only_backfilled(tmp_path):
    store = Store(str(tmp_path / "co2.db"))
    # 3 with outcomes, 2 without
    for i in range(3):
        store.add_decision_log(f"d{i}", "j1", i, "route", {}, "cub-worker")
        store.set_decision_log_outcome(f"d{i}", "passed", 1.0)
    for i in range(3, 5):
        store.add_decision_log(f"d{i}", "j1", i, "route", {}, "cub-worker")
    assert store.count_decision_outcomes() == 3


# ---------------------------------------------------------------------------
# maintain: policy_refit gate (< K → false; >= K → true)
# ---------------------------------------------------------------------------

def test_maintain_fewer_than_k_outcomes_no_refit(tmp_path):
    """With fewer than K new outcomes, policy_refit should be false."""
    db = str(tmp_path / "r.db")
    store = Store(db)
    # Seed 4 outcomes (K=5 default)
    _seed_decisions_with_outcomes(store, 4)

    rc, data = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc == 0
    assert data["policy_refit"] is False
    assert data["new_outcomes"] == 4


def test_maintain_gte_k_outcomes_triggers_refit(tmp_path):
    """With >= K new outcomes, policy_refit should be true and policy_value recomputed."""
    db = str(tmp_path / "r2.db")
    store = Store(db)
    # Seed 5 outcomes with reward=1.0 for cub-worker
    _seed_decisions_with_outcomes(store, 5, action="cub-worker")
    # Seed 3 outcomes with reward=0.2 for cub-research-analyst
    _seed_decisions_with_outcomes(store, 3, action="cub-research-analyst", reward=0.2)

    rc, data = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc == 0
    assert data["policy_refit"] is True
    assert data["new_outcomes"] == 8

    # Verify policy_value was recomputed (reads only backfilled outcomes → only writes policy_value)
    pv = store.list_policy_values(decision_point="route")
    by_action = {r["action"]: r for r in pv}
    assert "cub-worker" in by_action
    assert "cub-research-analyst" in by_action
    assert by_action["cub-worker"]["mean_reward"] == pytest.approx(1.0, abs=1e-6)
    assert by_action["cub-research-analyst"]["mean_reward"] == pytest.approx(0.2, abs=1e-6)


def test_maintain_policy_refit_reads_only_backfilled_outcomes(tmp_path):
    """policy-update must include only rows with non-null reward (backfilled)."""
    db = str(tmp_path / "rbf.db")
    store = Store(db)
    # 5 rows with outcome + reward
    _seed_decisions_with_outcomes(store, 5, action="A")
    # 3 rows without outcome (no reward)
    for i in range(5, 8):
        store.add_decision_log(f"no-reward-{i}", "j1", i, "route", {}, "B")

    rc, data = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc == 0
    assert data["policy_refit"] is True

    pv = store.list_policy_values(decision_point="route")
    actions = {r["action"] for r in pv}
    assert "A" in actions
    # B has no reward → must not appear in policy_value
    assert "B" not in actions, "rows without reward must not be included in policy_value"


# ---------------------------------------------------------------------------
# maintain: calibrator gate (<10 → identity; >=10 → fitted)
# ---------------------------------------------------------------------------

def test_maintain_fewer_than_10_pairs_calibrator_identity(tmp_path):
    """With < 10 human-backed held-out pairs, calibrator stays identity."""
    db = str(tmp_path / "cal.db")
    store = Store(db)
    _seed_human_backed_gold(store, 9)  # 9 < 10

    rc, data = _run_json(["maintain", "--db", db])
    assert rc == 0
    assert data["calibrator"] == "identity"
    assert data["calibrator_active"] is False
    assert data["gold_n"] == 9

    # GUARDRAIL: confidence_calibration must NOT have been written
    cal = store.get_confidence_calibration()
    assert cal is None, "confidence_calibration must not be written when < 10 pairs"


def test_maintain_gte_10_pairs_calibrator_fitted(tmp_path):
    """With >= 10 human-backed held-out pairs, calibrator should be fitted and lower ECE."""
    db = str(tmp_path / "cal2.db")
    store = Store(db)
    # Seed 10 pairs with alternating correct/incorrect to create a non-trivial calibration signal
    for i in range(5):
        store.add_dataset_example(
            id=f"gold-pass-{i}",
            task_context=f"task pass {i}",
            artifact=f"artifact {i}",
            reviewer_state="pass",
            reviewer_confidence=0.9,
            human_label="pass",
            quality=None,
            source="real_run",
            held_out=1,
            est_marginal_gain=None,
            graded_by="human",
            audit_status="human_confirmed",
            human_confidence=None,
            human_competence="backed",
            sampled_by=None,
            provenance="graded",
            crosscheck_item=None,
        )
    for i in range(5):
        store.add_dataset_example(
            id=f"gold-fail-{i}",
            task_context=f"task fail {i}",
            artifact=f"artifact fail {i}",
            reviewer_state="fail",
            reviewer_confidence=0.1,
            human_label="fail",
            quality=None,
            source="real_run",
            held_out=1,
            est_marginal_gain=None,
            graded_by="human",
            audit_status="human_confirmed",
            human_confidence=None,
            human_competence="backed",
            sampled_by=None,
            provenance="graded",
            crosscheck_item=None,
        )

    rc, data = _run_json(["maintain", "--db", db])
    assert rc == 0
    assert data["calibrator"] in ("platt", "isotonic"), (
        f"Expected fitted calibrator; got {data['calibrator']}"
    )
    assert data["calibrator_active"] is True
    assert data["gold_n"] == 10

    # Verify calibration was written to store
    cal = store.get_confidence_calibration()
    assert cal is not None, "confidence_calibration must be written when >= 10 pairs"
    assert cal["n"] == 10


# ---------------------------------------------------------------------------
# GUARDRAIL: maintain NEVER trains/promotes a reward model + NEVER writes gold
# ---------------------------------------------------------------------------

def test_maintain_never_trains_reward_model(tmp_path):
    """maintain must never create a reward_model row or call train-reward."""
    db = str(tmp_path / "guard.db")
    store = Store(db)
    _seed_decisions_with_outcomes(store, 10)
    _seed_human_backed_gold(store, 15)  # enough to trigger calibrator

    rc, data = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc == 0
    assert data["policy_refit"] is True

    # GUARDRAIL: no reward_model rows created
    conn = sqlite3.connect(db)
    try:
        reward_models = conn.execute("SELECT COUNT(*) FROM reward_models").fetchone()
        assert reward_models[0] == 0, (
            f"maintain must NEVER create reward_model rows; found {reward_models[0]}"
        )
    except sqlite3.OperationalError:
        pass  # reward_models table may not exist — that's fine
    finally:
        conn.close()


def test_maintain_never_writes_gold(tmp_path):
    """maintain must never change the count or content of gold (held_out=1) rows."""
    db = str(tmp_path / "guard2.db")
    store = Store(db)
    _seed_human_backed_gold(store, 5)  # below calibrator gate — identity
    _seed_decisions_with_outcomes(store, 8)  # enough decisions for refit

    # Count gold before
    gold_before = store.list_dataset_examples(held_out=1)
    n_gold_before = len(gold_before)

    rc, data = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc == 0

    # Count gold after — must be unchanged
    gold_after = store.list_dataset_examples(held_out=1)
    n_gold_after = len(gold_after)
    assert n_gold_after == n_gold_before, (
        f"maintain must NEVER write gold; gold count changed from {n_gold_before} to {n_gold_after}"
    )


# ---------------------------------------------------------------------------
# Marker advancement: second call with no new outcomes → policy_refit:false
# ---------------------------------------------------------------------------

def test_maintain_marker_advances_so_second_call_no_refit(tmp_path):
    """After a refit, the marker advances so the next call with no new outcomes returns policy_refit:false."""
    db = str(tmp_path / "marker.db")
    store = Store(db)
    _seed_decisions_with_outcomes(store, 5)  # K=5

    # First call → triggers refit
    rc1, data1 = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc1 == 0
    assert data1["policy_refit"] is True

    # Second call with no new outcomes → no refit
    rc2, data2 = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc2 == 0
    assert data2["policy_refit"] is False
    assert data2["new_outcomes"] == 0


def test_maintain_trickle_accumulates_across_calls(tmp_path):
    """Trickle arrivals below K each call must accumulate until total crosses K.

    Scenario (K=5):
      - Seed 3 backfilled outcomes → maintain → policy_refit:false, baseline NOT advanced.
      - Seed 2 more (total=5 since last refit) → maintain → policy_refit:true, baseline advances.
      - Call again with no new → policy_refit:false, new_outcomes:0.

    This is the core regression targeted by the cadence bug fix: without the fix,
    outcomes seeded at call 1 (3) and call 2 (2) are measured independently,
    never reaching K=5 together, and refit never fires.
    """
    db = str(tmp_path / "trickle.db")
    store = Store(db)

    # Phase 1: seed 3 outcomes (below K=5)
    _seed_decisions_with_outcomes(store, 3)

    rc1, data1 = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc1 == 0
    assert data1["policy_refit"] is False, (
        f"Expected no refit with 3 < 5 outcomes; got policy_refit={data1['policy_refit']}"
    )
    assert data1["new_outcomes"] == 3

    # Baseline must NOT have advanced — verify by reading maintenance_state directly
    mstate_after_call1 = store.get_maintenance_state()
    assert mstate_after_call1["last_outcome_count"] == 0, (
        f"Baseline must NOT advance when no refit occurs; "
        f"got last_outcome_count={mstate_after_call1['last_outcome_count']}"
    )

    # Phase 2: seed 2 more (total 5 since last refit=0)
    _seed_decisions_with_outcomes(store, 2, id_prefix="trickle-phase2")

    rc2, data2 = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc2 == 0
    assert data2["policy_refit"] is True, (
        f"Expected refit when accumulated 5 outcomes (3+2) >= K=5; "
        f"got policy_refit={data2['policy_refit']}"
    )
    assert data2["new_outcomes"] == 5, (
        f"new_outcomes must count since last refit (5), not since last call (2); "
        f"got new_outcomes={data2['new_outcomes']}"
    )

    # Baseline must advance after refit
    mstate_after_call2 = store.get_maintenance_state()
    assert mstate_after_call2["last_outcome_count"] == 5, (
        f"Baseline must advance to current count after refit; "
        f"got last_outcome_count={mstate_after_call2['last_outcome_count']}"
    )

    # Phase 3: subsequent call with no new outcomes → no refit
    rc3, data3 = _run_json(["maintain", "--db", db, "--min-new", "5"])
    assert rc3 == 0
    assert data3["policy_refit"] is False, (
        "No new outcomes after refit; expected policy_refit:false"
    )
    assert data3["new_outcomes"] == 0


# ---------------------------------------------------------------------------
# review-db-path
# ---------------------------------------------------------------------------

def test_review_db_path_prints_path(tmp_path):
    """review-db-path must print the resolved review DB path."""
    db_path = str(tmp_path / "test-review.db")
    rc, text = _run(["review-db-path"], env_overrides={"CUB_REVIEW_DB": db_path})
    assert rc == 0
    assert text.strip() == db_path


def test_review_db_path_env_var(tmp_path):
    """review-db-path respects $CUB_REVIEW_DB."""
    db = str(tmp_path / "custom.db")
    rc, text = _run(["review-db-path"], env_overrides={"CUB_REVIEW_DB": db})
    assert rc == 0
    assert text.strip() == db


# ---------------------------------------------------------------------------
# Stop hook fail-safe: no cub → exit 0, no output
# ---------------------------------------------------------------------------

def test_stop_hook_no_cub_exits_0(tmp_path):
    """activity-log.sh must exit 0 with no stdout when cub is not on PATH."""
    import subprocess
    hook = str(pathlib.Path("cub/hooks/activity-log.sh").resolve())
    e = dict(os.environ)
    cub_path = shutil.which("cub") or ""
    cub_dir = os.path.dirname(cub_path) if cub_path else ""
    safe_dirs = [d for d in ["/bin", "/usr/bin", "/usr/local/bin"] if d != cub_dir]
    e["PATH"] = os.pathsep.join(safe_dirs)
    e["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    e["CUB_REVIEW_DB"] = str(tmp_path / "review.db")

    r = subprocess.run(["bash", hook], env=e, capture_output=True, text=True)
    assert r.returncode == 0, f"hook must exit 0 when cub not on PATH; stderr={r.stderr}"
    assert r.stdout == "", f"hook must produce no stdout; got: {r.stdout!r}"


def test_stop_hook_calls_maintain(tmp_path):
    """activity-log.sh must contain a `cub maintain` call."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    assert "cub maintain" in body, "activity-log.sh must call cub maintain"


def test_stop_hook_maintain_is_failsafe(tmp_path):
    """activity-log.sh must call cub maintain with fail-safe pattern (redirect to /dev/null, || true)."""
    body = pathlib.Path("cub/hooks/activity-log.sh").read_text()
    # Must redirect output to /dev/null and not crash on failure
    maintain_line = next(
        (line for line in body.splitlines() if "cub maintain" in line), None
    )
    assert maintain_line is not None
    # Either the line itself redirects or the next line has || true
    assert ">/dev/null" in body, "maintain call must redirect output to /dev/null"
    assert "|| true" in body or "|| exit 0" in body, (
        "maintain call must be fail-safe (|| true or || exit 0)"
    )


# ---------------------------------------------------------------------------
# build_briefing: learning_readiness block
# ---------------------------------------------------------------------------

def test_build_briefing_learning_readiness_present_when_review_store_given(tmp_path):
    """build_briefing includes learning_readiness block when review_store is provided."""
    project_db = str(tmp_path / "project.db")
    review_db = str(tmp_path / "review.db")
    store = Store(project_db)
    review_store = Store(review_db)

    result = build_briefing(store, review_store=review_store)
    assert "learning_readiness" in result
    lr = result["learning_readiness"]
    assert "gold_n" in lr
    assert "calibrator_active" in lr
    assert "reward_ready" in lr
    assert "policy_value_n" in lr


def test_build_briefing_learning_readiness_empty_when_no_review_store(tmp_path):
    """build_briefing returns empty learning_readiness when review_store=None (backward-compat)."""
    db = str(tmp_path / "project.db")
    store = Store(db)
    result = build_briefing(store, review_store=None)
    assert "learning_readiness" in result
    # When review_store is None, learning_readiness should be empty
    assert result["learning_readiness"] == {}


def test_build_briefing_learning_readiness_correct_values(tmp_path):
    """build_briefing learning_readiness block reports correct values from review_store."""
    project_db = str(tmp_path / "project.db")
    review_db = str(tmp_path / "review.db")
    store = Store(project_db)
    review_store = Store(review_db)

    # Seed 7 gold rows → gold_n=7, reward_ready=False (< FINETUNE_MIN_GOLD=20), calibrator_active=False
    _seed_human_backed_gold(review_store, 7)
    # Seed some policy_value rows
    review_store.upsert_policy_value("route", "cub-worker", 0.8, 5)
    review_store.upsert_policy_value("route", "cub-researcher", 0.5, 3)

    result = build_briefing(store, review_store=review_store)
    lr = result["learning_readiness"]
    assert lr["gold_n"] == 7
    assert lr["calibrator_active"] is False  # no fitted calibrator yet
    assert lr["reward_ready"] is False  # 7 < 20
    assert lr["policy_value_n"] == 2


def test_build_briefing_learning_readiness_reward_ready_when_enough_gold(tmp_path):
    """learning_readiness.reward_ready is True when gold_n >= FINETUNE_MIN_GOLD."""
    from overseer.cli import FINETUNE_MIN_GOLD
    project_db = str(tmp_path / "project.db")
    review_db = str(tmp_path / "review.db")
    store = Store(project_db)
    review_store = Store(review_db)

    _seed_human_backed_gold(review_store, FINETUNE_MIN_GOLD)

    result = build_briefing(store, review_store=review_store)
    lr = result["learning_readiness"]
    assert lr["gold_n"] == FINETUNE_MIN_GOLD
    assert lr["reward_ready"] is True


def test_build_briefing_calibrator_active_after_maintain_fit(tmp_path):
    """learning_readiness.calibrator_active is True after maintain fits a calibrator."""
    project_db = str(tmp_path / "project.db")
    review_db = str(tmp_path / "review.db")
    store = Store(project_db)
    review_store = Store(review_db)

    # Seed 10 pairs → calibrator will be fitted by maintain
    _seed_human_backed_gold(review_store, 10)

    # Run maintain against the review db
    rc, data = _run_json(["maintain", "--db", review_db])
    assert rc == 0
    assert data["calibrator_active"] is True

    # Now build_briefing should reflect calibrator_active=True
    result = build_briefing(store, review_store=review_store)
    lr = result["learning_readiness"]
    assert lr["calibrator_active"] is True


# ---------------------------------------------------------------------------
# Coherence guard: orchestrator SKILL.md uses review-db-path for bandit calls
# ---------------------------------------------------------------------------

def test_orchestrator_uses_review_db_path_for_decision_log_add():
    """cub-orchestrator SKILL.md must use $(cub review-db-path) for decision-log-add."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "review-db-path" in body, (
        "cub-orchestrator SKILL.md must reference cub review-db-path for global bandit db"
    )
    # The decision-log-add call must use review-db-path
    lines = body.splitlines()
    dla_lines = [l for l in lines if "decision-log-add" in l]
    assert dla_lines, "SKILL.md must have a decision-log-add call"
    for line in dla_lines:
        assert "review-db-path" in line, (
            f"decision-log-add must use review-db-path; got: {line}"
        )


def test_orchestrator_uses_review_db_path_for_decision_outcome():
    """cub-orchestrator SKILL.md must use $(cub review-db-path) for decision-outcome calls."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    lines = body.splitlines()
    do_lines = [l for l in lines if "decision-outcome" in l and "--db" in l]
    assert do_lines, "SKILL.md must have decision-outcome --db calls"
    for line in do_lines:
        assert "review-db-path" in line, (
            f"decision-outcome must use review-db-path; got: {line}"
        )


def test_orchestrator_uses_review_db_path_for_policy_recommend():
    """cub-orchestrator SKILL.md must use $(cub review-db-path) for policy-recommend."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    lines = body.splitlines()
    pr_lines = [l for l in lines if "policy-recommend" in l and "--db" in l]
    assert pr_lines, "SKILL.md must have a policy-recommend --db call"
    for line in pr_lines:
        assert "review-db-path" in line, (
            f"policy-recommend must use review-db-path; got: {line}"
        )


# ---------------------------------------------------------------------------
# maintain JSON schema completeness
# ---------------------------------------------------------------------------

def test_maintain_output_has_required_keys(tmp_path):
    """maintain output must contain all required JSON keys."""
    db = str(tmp_path / "schema.db")
    Store(db)  # empty db
    rc, data = _run_json(["maintain", "--db", db])
    assert rc == 0
    required_keys = {"policy_refit", "new_outcomes", "calibrator", "gold_n",
                     "calibrator_active", "policy_value_n"}
    missing = required_keys - set(data.keys())
    assert not missing, f"maintain output missing keys: {missing}"


def test_maintain_calibrator_identity_string_when_below_gate(tmp_path):
    """When calibrator stays identity, the 'calibrator' field must be the string 'identity'."""
    db = str(tmp_path / "identity.db")
    Store(db)
    rc, data = _run_json(["maintain", "--db", db])
    assert rc == 0
    assert data["calibrator"] == "identity"
