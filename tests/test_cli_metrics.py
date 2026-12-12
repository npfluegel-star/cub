"""Tests for `cub metrics` subcommand."""
import io
import json
import contextlib
import pathlib
import pytest
from overseer import cli
from overseer.cli import _audit_rate
from overseer.store import Store


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _seed_store(db_path):
    """Seed DB with known data matching the brief spec."""
    store = Store(str(db_path))

    # Job j1: passed, 2 iterations with confidences 0.7 and 0.9
    store.create_job("j1", "/fake/brief.yaml", "goal j1", "/wt/j1", "cub/j1", "abc", 5)
    store.update_job_status("j1", "passed")
    store.add_iteration("j1", 1, "", "pass", "ok", "sha1a", confidence=0.7)
    store.add_iteration("j1", 2, "", "pass", "ok", "sha1b", confidence=0.9)

    # Job j2: passed, 4 iterations with confidences 0.5, 0.6, 0.7, 0.8
    store.create_job("j2", "/fake/brief.yaml", "goal j2", "/wt/j2", "cub/j2", "abc", 5)
    store.update_job_status("j2", "passed")
    store.add_iteration("j2", 1, "", "pass", "ok", "sha2a", confidence=0.5)
    store.add_iteration("j2", 2, "", "pass", "ok", "sha2b", confidence=0.6)
    store.add_iteration("j2", 3, "", "pass", "ok", "sha2c", confidence=0.7)
    store.add_iteration("j2", 4, "", "pass", "ok", "sha2d", confidence=0.8)

    # Job j3: escalated, no iterations
    store.create_job("j3", "/fake/brief.yaml", "goal j3", "/wt/j3", "cub/j3", "abc", 5)
    store.update_job_status("j3", "escalated")

    # Dataset examples:
    # 1 real_run held_out=1 with est_marginal_gain=0.2, reviewer_state="done"
    store.add_dataset_example(
        "ex1", "ctx1", "art1", "done", 0.9, "good", None,
        "real_run", 1, est_marginal_gain=0.2
    )
    # 1 real_run held_out=0 with est_marginal_gain=0.1, reviewer_state="improving"
    store.add_dataset_example(
        "ex2", "ctx2", "art2", "improving", 0.7, "ok", None,
        "real_run", 0, est_marginal_gain=0.1
    )
    # 1 practice_batch held_out=0 (synthetic)
    store.add_dataset_example(
        "ex3", "ctx3", "art3", "done", 0.8, "good", None,
        "practice_batch", 0
    )

    return store


def test_metrics_full(tmp_path):
    db = str(tmp_path / "m.db")
    _seed_store(tmp_path / "m.db")

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    # Jobs
    assert data["jobs"]["total"] == 3
    assert data["jobs"]["by_status"]["passed"] == 2
    assert data["jobs"]["by_status"]["escalated"] == 1
    assert data["jobs"]["distinct_batch_ids"] == 0

    # Iterations to done: j1=2 iters, j2=4 iters → median=3.0, mean=3.0, max=4, n=2
    assert data["iterations_to_done"]["median"] == 3.0
    assert data["iterations_to_done"]["mean"] == 3.0
    assert data["iterations_to_done"]["max"] == 4
    assert data["iterations_to_done"]["n"] == 2

    # Final confidence: j1 last=0.9, j2 last=0.8 → mean=0.85
    assert data["final_confidence"]["mean"] == pytest.approx(0.85)

    # Dataset
    assert data["dataset"]["total"] == 3
    assert data["dataset"]["held_out_gold"] == 1
    assert data["dataset"]["synthetic"] == 1  # practice_batch

    # real_run stats: mean of 0.2 and 0.1 = 0.15
    assert data["dataset"]["real_run"]["mean_est_marginal_gain"] == pytest.approx(0.15)
    assert data["dataset"]["real_run"]["reviewer_state_counts"]["done"] == 1
    assert data["dataset"]["real_run"]["reviewer_state_counts"]["improving"] == 1

    # recent is a list of dicts with the right keys
    assert isinstance(data["recent"], list)
    assert len(data["recent"]) > 0
    for item in data["recent"]:
        assert set(item.keys()) >= {"job_id", "status", "iters", "conf"}


def test_metrics_no_jobs(tmp_path):
    db = str(tmp_path / "empty.db")
    Store(db)  # create schema only

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["jobs"]["total"] == 0


def test_cub_metrics_command_exists():
    p = pathlib.Path("cub/commands/cub-metrics.md")
    assert p.exists()
    content = p.read_text()
    assert "description" in content
    assert "cub metrics" in content


def test_manifest_lists_12_commands():
    """plugin.json must list exactly 23 commands."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23


# ── Task 6: autonomy/calibration panel ────────────────────────────────────────

def _seed_autonomy(db_path, agreement, n_gold, prev_agreement=None,
                   audit_statuses=None):
    """Seed calibration + dataset examples with given audit statuses."""
    store = Store(str(db_path))
    # Set calibration. If we want a prev_agreement, we do two sets.
    if prev_agreement is not None:
        store.set_agreement(prev_agreement, n_gold)
    store.set_agreement(agreement, n_gold)
    # Add dataset examples with various audit_status values
    for i, status in enumerate(audit_statuses or []):
        store.add_dataset_example(
            f"auto-ex{i}", f"ctx{i}", f"art{i}", "done", 0.9, "good", None,
            "real_run", 0, audit_status=status,
        )
    return store


def test_metrics_autonomy_json_with_calibration(tmp_path):
    """autonomy block present in --json output when calibration is set."""
    db = str(tmp_path / "cal.db")
    _seed_autonomy(
        tmp_path / "cal.db",
        agreement=0.88,
        n_gold=10,
        audit_statuses=["self_accepted", "pending_audit", "human_confirmed",
                        "self_accepted", "pending_audit"],
    )

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    assert "autonomy" in data
    a = data["autonomy"]

    # Invariant 3: no blended agreement key; split keys present instead.
    assert "agreement" not in a
    assert "agreement_on_graded" in a
    assert "agreement_on_adjudicated" in a
    assert "corroboration" in a
    assert a["corroboration"]["certified"] is False
    assert a["n_gold"] == 10

    # audit_rate matches _audit_rate helper
    cal = {"agreement": 0.88, "n_gold": 10, "prev_agreement": None}
    expected_rate, _ = _audit_rate(cal)
    assert a["audit_rate"] == pytest.approx(expected_rate)

    # audit_status_counts reflect what was seeded
    counts = a["audit_status_counts"]
    assert counts["self_accepted"] == 2
    assert counts["pending_audit"] == 2
    assert counts["human_confirmed"] == 1

    # No drift (no prev_agreement was stored before the single set)
    assert a["drift"] is False


def test_metrics_autonomy_drift_true(tmp_path):
    """drift=True when agreement dropped >= 0.1 vs prev_agreement."""
    db = str(tmp_path / "drift.db")
    # prev=0.90, now=0.79 → drop=0.11 >= 0.10 → drift=True
    _seed_autonomy(
        tmp_path / "drift.db",
        agreement=0.79,
        n_gold=12,
        prev_agreement=0.90,
    )

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["autonomy"]["drift"] is True


def test_metrics_autonomy_drift_false_small_drop(tmp_path):
    """drift=False when agreement drop is < 0.1."""
    db = str(tmp_path / "nodrift.db")
    # prev=0.90, now=0.85 → drop=0.05 < 0.10 → drift=False
    _seed_autonomy(
        tmp_path / "nodrift.db",
        agreement=0.85,
        n_gold=12,
        prev_agreement=0.90,
    )

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert data["autonomy"]["drift"] is False


def test_metrics_autonomy_no_calibration(tmp_path):
    """When no calibration is set: agreement/n_gold null, audit_rate≈1/3, drift=False."""
    db = str(tmp_path / "nocal.db")
    Store(db)  # schema only, no calibration

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    assert "autonomy" in data
    a = data["autonomy"]
    assert "agreement" not in a
    assert a["agreement_on_graded"] == {"agreement": None, "n": 0}
    assert a["agreement_on_adjudicated"] == {"agreement": None, "n": 0}
    assert a["n_gold"] is None
    assert a["audit_rate"] == pytest.approx(1 / 3)
    assert a["drift"] is False


def test_metrics_split_agreement_computed_independently(tmp_path):
    """graded and adjudicated agreement are computed separately, never blended."""
    db = str(tmp_path / "split.db")
    store = Store(db)
    # graded: 2/2 match → 1.0
    store.add_dataset_example("g1", "tc", "art", "pass", 0.9, "pass", "good", "real_run", 1,
                              provenance="graded")
    store.add_dataset_example("g2", "tc", "art", "fail", 0.9, "fail", "good", "real_run", 1,
                              provenance="graded")
    # adjudicated: 1/2 match → 0.5
    store.add_dataset_example("a1", "tc", "art", "pass", 0.9, "pass", "good", "real_run", 1,
                              provenance="adjudicated")
    store.add_dataset_example("a2", "tc", "art", "pass", 0.9, "fail", "good", "real_run", 1,
                              provenance="adjudicated")
    # corroborated: not held_out, separate tier
    store.add_dataset_example("c1", "tc", "art", "pass", 0.9, None, "good", "real_run", 0,
                              provenance="corroborated")

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    a = json.loads(out)["autonomy"]
    assert "agreement" not in a
    assert a["agreement_on_graded"] == {"agreement": 1.0, "n": 2}
    assert a["agreement_on_adjudicated"] == {"agreement": 0.5, "n": 2}
    assert a["agreement_on_graded"]["agreement"] != a["agreement_on_adjudicated"]["agreement"]
    assert a["corroboration"] == {"n": 1, "certified": False}
    assert a["agreement_note"] == "graded and adjudicated reported separately; never blended"


def test_metrics_autonomy_text_report(tmp_path):
    """Text report includes Autonomy/calibration block."""
    db = str(tmp_path / "text.db")
    _seed_autonomy(
        tmp_path / "text.db",
        agreement=0.88,
        n_gold=10,
    )

    rc, out = _run(["metrics", "--db", db])
    assert rc == 0
    assert "autonomy/calibration" in out.lower()
    assert "0.88" in out or "88" in out


# ── A2: competence_counts in autonomy panel ───────────────────────────────────

def _seed_competence(db_path, competences):
    """Seed dataset examples with given human_competence values."""
    store = Store(str(db_path))
    for i, comp in enumerate(competences):
        store.add_dataset_example(
            f"comp-ex{i}", f"ctx{i}", f"art{i}", "done", 0.9, "good", None,
            "real_run", 0, human_competence=comp,
        )
    return store


def test_metrics_competence_counts_json(tmp_path):
    """autonomy.competence_counts present in --json output with backed/unsure/abstain keys."""
    db = str(tmp_path / "comp.db")
    _seed_competence(
        tmp_path / "comp.db",
        ["backed", "backed", "unsure", "abstain"],
    )
    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    assert "autonomy" in data
    cc = data["autonomy"].get("competence_counts")
    assert cc is not None, "competence_counts missing from autonomy"
    assert cc["backed"] == 2
    assert cc["unsure"] == 1
    assert cc["abstain"] == 1


def test_metrics_competence_counts_all_zero_when_no_examples(tmp_path):
    """autonomy.competence_counts has all zeros when DB has no dataset examples."""
    db = str(tmp_path / "empty.db")
    Store(db)  # schema only
    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    cc = data["autonomy"]["competence_counts"]
    assert cc == {"backed": 0, "unsure": 0, "abstain": 0}


def test_metrics_agreement_label_backed_gold_in_text(tmp_path):
    """Text report mentions 'backed gold only' near agreement."""
    db = str(tmp_path / "bgtext.db")
    _seed_autonomy(tmp_path / "bgtext.db", agreement=0.88, n_gold=10)
    rc, out = _run(["metrics", "--db", db])
    assert rc == 0
    assert "backed gold only" in out.lower()


def test_metrics_competence_counts_text_report(tmp_path):
    """Text report includes competence_counts values."""
    db = str(tmp_path / "comptext.db")
    _seed_competence(tmp_path / "comptext.db", ["backed", "unsure", "abstain"])
    rc, out = _run(["metrics", "--db", db])
    assert rc == 0
    # Should show the competence breakdown under "competence:" label
    assert "competence:" in out.lower()


# ── T5: critic calibration panel ─────────────────────────────────────────────

def _seed_crosscheck(db_path):
    """Seed crosscheck rows for critic calibration tests.

    agree=1 rows: 2 (should not count towards diverged)
    diverged + adjudicated: 3
      - critic_right x2
      - original_right x1
    diverged + pending (null outcome): 1
    Total crosscheck rows: 6
    """
    store = Store(str(db_path))

    # agree=1 rows
    store.add_crosscheck("cc-agree-1", "ctx", "art", "pass", "pass", agree=1)
    store.add_crosscheck("cc-agree-2", "ctx", "art", "pass", "pass", agree=1)

    # diverged, adjudicated: critic_right
    store.add_crosscheck("cc-div-cr1", "ctx", "art", "pass", "fail", agree=0)
    store.adjudicate_crosscheck("cc-div-cr1", "critic_right")
    store.add_crosscheck("cc-div-cr2", "ctx", "art", "pass", "fail", agree=0)
    store.adjudicate_crosscheck("cc-div-cr2", "critic_right")

    # diverged, adjudicated: original_right
    store.add_crosscheck("cc-div-or", "ctx", "art", "pass", "fail", agree=0)
    store.adjudicate_crosscheck("cc-div-or", "original_right")

    # diverged, pending (no adjudication)
    store.add_crosscheck("cc-div-pend", "ctx", "art", "pass", "fail", agree=0)

    return store


def test_metrics_critic_json_full(tmp_path):
    """critic block present in --json with correct computed fields."""
    db = str(tmp_path / "critic.db")
    _seed_crosscheck(tmp_path / "critic.db")

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    assert "critic" in data
    c = data["critic"]

    # total = 6 crosscheck rows
    assert c["total"] == 6
    # diverged = 4 (agree==0)
    assert c["diverged"] == 4
    # adjudicated = 3 (diverged with non-null outcome)
    assert c["adjudicated"] == 3
    # pending = 1 (diverged with null outcome)
    assert c["pending"] == 1

    # outcome_counts
    oc = c["outcome_counts"]
    assert oc["critic_right"] == 2
    assert oc["original_right"] == 1
    assert oc["productive"] == 0

    # precision = critic_right / adjudicated = 2/3
    assert c["precision"] == pytest.approx(2 / 3)
    # value_rate = (critic_right + productive) / adjudicated = 2/3
    assert c["value_rate"] == pytest.approx(2 / 3)


def test_metrics_critic_json_no_crosscheck(tmp_path):
    """Empty DB: critic block has zeros and null precision/value_rate, no crash."""
    db = str(tmp_path / "empty-critic.db")
    Store(db)  # schema only

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)

    assert "critic" in data
    c = data["critic"]
    assert c["total"] == 0
    assert c["diverged"] == 0
    assert c["adjudicated"] == 0
    assert c["pending"] == 0
    assert c["precision"] is None
    assert c["value_rate"] is None


def test_metrics_critic_json_no_adjudication(tmp_path):
    """Diverged rows exist but none adjudicated: precision/value_rate null."""
    db = str(tmp_path / "noadj.db")
    store = Store(str(db))
    store.add_crosscheck("x1", "ctx", "art", "pass", "fail", agree=0)
    store.add_crosscheck("x2", "ctx", "art", "pass", "fail", agree=0)

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    c = data["critic"]
    assert c["total"] == 2
    assert c["diverged"] == 2
    assert c["adjudicated"] == 0
    assert c["pending"] == 2
    assert c["precision"] is None
    assert c["value_rate"] is None


def test_metrics_critic_text_report(tmp_path):
    """Text report includes a 'critic' or 'Critic calibration' block."""
    db = str(tmp_path / "critic-text.db")
    _seed_crosscheck(tmp_path / "critic-text.db")

    rc, out = _run(["metrics", "--db", db])
    assert rc == 0
    assert "critic" in out.lower()


def test_metrics_critic_productive(tmp_path):
    """value_rate includes productive outcomes."""
    db = str(tmp_path / "productive.db")
    store = Store(str(db))
    store.add_crosscheck("p1", "ctx", "art", "pass", "fail", agree=0)
    store.adjudicate_crosscheck("p1", "critic_right")
    store.add_crosscheck("p2", "ctx", "art", "pass", "fail", agree=0)
    store.adjudicate_crosscheck("p2", "productive")
    store.add_crosscheck("p3", "ctx", "art", "pass", "fail", agree=0)
    store.adjudicate_crosscheck("p3", "original_right")

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    data = json.loads(out)
    c = data["critic"]
    assert c["adjudicated"] == 3
    assert c["outcome_counts"]["productive"] == 1
    # precision = 1/3, value_rate = 2/3
    assert c["precision"] == pytest.approx(1 / 3)
    assert c["value_rate"] == pytest.approx(2 / 3)
