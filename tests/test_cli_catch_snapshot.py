"""Tests for A3: catch-rate snapshot, drift, trust-status surfacing, metrics surfacing,
briefing surfacing, and cub-verify-eval skill structure."""
import json
import pathlib
import sqlite3
import time
import uuid

import pytest

from overseer.store import Store
from overseer import cli
from tests.test_cli_core import _run


# ── Migration 31 ───────────────────────────────────────────────────────────────

def test_migration_31_adds_verification_catch_snapshot(tmp_path):
    """Migration 31 creates verification_catch_snapshot table."""
    db = str(tmp_path / "old24.db")
    # Simulate a DB with migrations 1..30 applied but WITHOUT catch snapshot table.
    conn = sqlite3.connect(db)
    # A real v30 DB has dataset_examples (created in migration 3, columns through migration 26).
    conn.execute(
        "CREATE TABLE dataset_examples (id TEXT PRIMARY KEY, task_context TEXT, artifact TEXT,"
        " reviewer_state TEXT, reviewer_confidence REAL, human_label TEXT, quality TEXT,"
        " source TEXT, held_out INTEGER NOT NULL DEFAULT 0, created_at REAL,"
        " est_marginal_gain REAL, graded_by TEXT, audit_status TEXT, human_confidence REAL,"
        " human_competence TEXT, provenance TEXT)")
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
    for v in range(1, 31):
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
    conn.commit()
    conn.close()

    Store(db)  # must apply migration 31

    cols = {r[1] for r in sqlite3.connect(db).execute(
        "PRAGMA table_info(verification_catch_snapshot)")}
    assert {"id", "corpus_id", "true_catch_rate", "false_positive_rate",
            "n_seeded", "n_correct", "created_at"} <= cols, f"cols={cols}"


def test_migration_31_idempotent(tmp_path):
    """Migration 31 is idempotent: opening Store twice doesn't duplicate the row."""
    db = str(tmp_path / "idem31.db")
    Store(db)
    Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 31 in versions
    assert sorted(versions) == sorted(set(versions))


# ── Store: add_catch_snapshot + list_catch_snapshots ──────────────────────────

def test_add_and_list_catch_snapshots(tmp_path):
    """add_catch_snapshot writes; list_catch_snapshots returns ASC order."""
    db = str(tmp_path / "cs.db")
    store = Store(db)

    store.add_catch_snapshot("s1", "c1", 0.80, 0.05, 10, 5)
    time.sleep(0.01)
    store.add_catch_snapshot("s2", "c1", 0.85, 0.03, 12, 6)

    rows = store.list_catch_snapshots()
    assert len(rows) == 2
    assert rows[0]["id"] == "s1"
    assert rows[1]["id"] == "s2"
    assert rows[0]["true_catch_rate"] == pytest.approx(0.80)
    assert rows[1]["n_seeded"] == 12


def test_list_catch_snapshots_limit(tmp_path):
    """list_catch_snapshots(limit=N) returns last N rows."""
    db = str(tmp_path / "cslim.db")
    store = Store(db)

    for i in range(5):
        store.add_catch_snapshot(f"s{i}", None, 0.5 + i * 0.05, 0.1, 10, 5)
        time.sleep(0.001)

    rows = store.list_catch_snapshots(limit=3)
    assert len(rows) == 3
    assert rows[-1]["id"] == "s4"


def test_list_catch_snapshots_corpus_id_filter(tmp_path):
    """list_catch_snapshots(corpus_id=...) filters by corpus."""
    db = str(tmp_path / "csfilter.db")
    store = Store(db)
    store.add_catch_snapshot("a1", "corpus-A", 0.7, 0.05, 5, 3)
    store.add_catch_snapshot("b1", "corpus-B", 0.8, 0.02, 8, 4)

    rows = store.list_catch_snapshots(corpus_id="corpus-A")
    assert len(rows) == 1
    assert rows[0]["id"] == "a1"


# ── Store: weights_source ─────────────────────────────────────────────────────

def test_weights_source_provisional_when_empty(tmp_path):
    """weights_source returns 'provisional' when no method_weights rows exist."""
    db = str(tmp_path / "ws.db")
    store = Store(db)
    assert store.weights_source() == "provisional"


def test_weights_source_provisional_when_no_calibrated(tmp_path):
    """weights_source returns 'provisional' when all rows have calibrated=0."""
    db = str(tmp_path / "ws2.db")
    store = Store(db)
    store.set_method_weight("falsify", 0.3, 0.3, 5, 0)  # calibrated=0
    assert store.weights_source() == "provisional"


def test_weights_source_calibrated_when_any_calibrated(tmp_path):
    """weights_source returns 'calibrated' when any row has calibrated=1."""
    db = str(tmp_path / "ws3.db")
    store = Store(db)
    store.set_method_weight("falsify", 0.4, 0.4, 15, 1)  # calibrated=1
    assert store.weights_source() == "calibrated"


# ── CLI: verification-catch-snapshot ─────────────────────────────────────────

def _seed_seeded_items(db, n_catch, n_miss, corpus_id="c1"):
    """Seed seeded_error eval items. n_catch caught, n_miss missed."""
    store = Store(db)
    for i in range(n_catch):
        store.add_verification_eval_item(
            f"sc{i}", corpus_id, "seeded_error", "fail", "fail")
    for i in range(n_miss):
        store.add_verification_eval_item(
            f"sm{i}", corpus_id, "seeded_error", "fail", "pass")
    return store


def test_verification_catch_snapshot_cli(tmp_path):
    """verification-catch-snapshot writes and returns rates."""
    db = str(tmp_path / "vcs.db")
    _seed_seeded_items(db, n_catch=3, n_miss=1, corpus_id="c1")

    snap_id = str(uuid.uuid4())
    rc, out = _run([
        "verification-catch-snapshot", "--db", db,
        "--id", snap_id, "--corpus-id", "c1",
    ])
    assert rc == 0
    d = json.loads(out)
    assert d["id"] == snap_id
    assert d["true_catch_rate"] == pytest.approx(0.75)  # 3/4
    assert d["n_seeded"] == 4

    # verify row was written
    store = Store(db)
    rows = store.list_catch_snapshots()
    assert len(rows) == 1
    assert rows[0]["true_catch_rate"] == pytest.approx(0.75)


def test_verification_catch_snapshot_cli_no_corpus_id(tmp_path):
    """verification-catch-snapshot works without --corpus-id (global efficacy)."""
    db = str(tmp_path / "vcs2.db")
    _seed_seeded_items(db, n_catch=2, n_miss=2, corpus_id="c1")

    snap_id = str(uuid.uuid4())
    rc, out = _run(["verification-catch-snapshot", "--db", db, "--id", snap_id])
    assert rc == 0
    d = json.loads(out)
    assert d["id"] == snap_id
    assert d["true_catch_rate"] == pytest.approx(0.50)  # 2/4


# ── build_briefing: catch-rate drift ─────────────────────────────────────────

def test_briefing_catch_rate_drift_surfaces_when_declining(tmp_path):
    """A declining catch-rate series triggers verification_catch_drift in needs_you."""
    db = str(tmp_path / "bcd.db")
    store = Store(db)

    # Insert a declining series: 0.90, 0.85, 0.80, 0.75, 0.70
    # drop from max(0.90) to latest(0.70) = 0.20 >= 0.05 → drifting
    for i, rate in enumerate([0.90, 0.85, 0.80, 0.75, 0.70]):
        store.add_catch_snapshot(f"cs{i}", None, rate, 0.05, 10, 5)
        time.sleep(0.001)

    result = cli.build_briefing(store)
    kinds = {item["kind"] for item in result["needs_you"]}
    assert "verification_catch_drift" in kinds, \
        f"Expected verification_catch_drift in needs_you kinds: {kinds}"

    item = next(i for i in result["needs_you"] if i["kind"] == "verification_catch_drift")
    assert "catch-rate regression" in item["summary"].lower() or "catch-rate" in item["summary"].lower()
    assert item["count"] == 1


def test_briefing_catch_rate_drift_no_item_when_stable(tmp_path):
    """A flat/improving series does NOT trigger verification_catch_drift."""
    db = str(tmp_path / "bcs.db")
    store = Store(db)

    # Stable series
    for i, rate in enumerate([0.70, 0.75, 0.78, 0.80, 0.80]):
        store.add_catch_snapshot(f"cs{i}", None, rate, 0.05, 10, 5)
        time.sleep(0.001)

    result = cli.build_briefing(store)
    kinds = {item["kind"] for item in result["needs_you"]}
    assert "verification_catch_drift" not in kinds, \
        f"verification_catch_drift must NOT appear for stable series; kinds={kinds}"


def test_briefing_catch_rate_drift_no_item_with_single_snapshot(tmp_path):
    """Single catch snapshot → not enough data → no drift item."""
    db = str(tmp_path / "bcs1.db")
    store = Store(db)
    store.add_catch_snapshot("cs0", None, 0.80, 0.05, 10, 5)

    result = cli.build_briefing(store)
    kinds = {item["kind"] for item in result["needs_you"]}
    assert "verification_catch_drift" not in kinds


# ── build_briefing: health.verification_catch_rate ───────────────────────────

def test_briefing_health_has_verification_catch_rate(tmp_path):
    """health dict includes verification_catch_rate (None when no eval items)."""
    db = str(tmp_path / "bh.db")
    Store(db)
    result = cli.build_briefing(Store(db))
    assert "verification_catch_rate" in result["health"]
    assert result["health"]["verification_catch_rate"] is None  # no seeded items


def test_briefing_health_verification_catch_rate_populated(tmp_path):
    """health.verification_catch_rate reflects the current true_catch_rate."""
    db = str(tmp_path / "bhp.db")
    store = Store(db)
    # 3 caught, 1 missed → 0.75
    _seed_seeded_items(db, n_catch=3, n_miss=1)

    result = cli.build_briefing(store)
    assert result["health"]["verification_catch_rate"] == pytest.approx(0.75)


# ── trust-status: verification + weights_source ───────────────────────────────

def test_trust_status_has_verification_and_weights_source(tmp_path):
    """trust-status now includes 'verification' and 'weights_source' keys."""
    db = str(tmp_path / "ts.db")
    Store(db)
    rc, out = _run(["trust-status", "--db", db])
    assert rc == 0
    d = json.loads(out)
    # Existing keys still present
    assert "graded_n" in d
    assert "adjudicated_n" in d
    assert "corroborated_n" in d
    assert "independent_n_distribution" in d
    assert "breaker_tier" in d
    # New keys
    assert "verification" in d, f"'verification' key missing from trust-status: {list(d.keys())}"
    assert "weights_source" in d, f"'weights_source' key missing from trust-status: {list(d.keys())}"
    # verification is a dict with expected fields
    v = d["verification"]
    assert "n_seeded" in v
    assert "true_catch_rate" in v
    assert "false_positive_rate" in v
    # weights_source is either 'calibrated' or 'provisional'
    assert d["weights_source"] in ("calibrated", "provisional")


def test_trust_status_weights_source_provisional_empty_db(tmp_path):
    """weights_source is 'provisional' on fresh DB."""
    db = str(tmp_path / "tsp.db")
    Store(db)
    rc, out = _run(["trust-status", "--db", db])
    assert rc == 0
    d = json.loads(out)
    assert d["weights_source"] == "provisional"


# ── metrics: autonomy verification fields + no blended agreement ──────────────

def test_metrics_autonomy_has_verification_catch_fields(tmp_path):
    """metrics autonomy dict has verification_catch_rate and verification_false_positive_rate."""
    db = str(tmp_path / "ma.db")
    Store(db)
    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    a = json.loads(out)["autonomy"]
    assert "verification_catch_rate" in a, \
        f"'verification_catch_rate' missing from autonomy: {list(a.keys())}"
    assert "verification_false_positive_rate" in a, \
        f"'verification_false_positive_rate' missing from autonomy: {list(a.keys())}"
    # Existing split keys still present
    assert "agreement_on_graded" in a
    assert "agreement_on_adjudicated" in a
    assert "corroboration" in a


def test_metrics_autonomy_no_blended_agreement(tmp_path):
    """autonomy must NOT have a blended 'agreement' key — split numbers remain."""
    db = str(tmp_path / "manb.db")
    Store(db)
    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    a = json.loads(out)["autonomy"]
    assert "agreement" not in a, \
        f"Blended 'agreement' key must NOT appear in autonomy; keys={list(a.keys())}"


def test_metrics_autonomy_verification_rates_with_data(tmp_path):
    """verification_catch_rate reflects seeded items in the DB."""
    db = str(tmp_path / "mavd.db")
    _seed_seeded_items(db, n_catch=2, n_miss=2)

    rc, out = _run(["metrics", "--db", db, "--json"])
    assert rc == 0
    a = json.loads(out)["autonomy"]
    assert a["verification_catch_rate"] == pytest.approx(0.50)


# ── skill structure ────────────────────────────────────────────────────────────

def test_cub_verify_eval_skill_exists():
    """cub/skills/cub-verify-eval/SKILL.md exists."""
    p = pathlib.Path("cub/skills/cub-verify-eval/SKILL.md")
    assert p.exists(), f"cub-verify-eval SKILL.md not found at {p}"


def test_cub_verify_eval_skill_references_required_commands():
    """SKILL.md references verification-eval-record and independence-weights."""
    body = pathlib.Path("cub/skills/cub-verify-eval/SKILL.md").read_text()
    assert "verification-eval-record" in body, \
        "cub-verify-eval SKILL.md must reference verification-eval-record"
    assert "independence-weights" in body, \
        "cub-verify-eval SKILL.md must reference independence-weights"


def test_cub_verify_eval_skill_states_offline():
    """SKILL.md must state that the deterministic core is OFFLINE."""
    body = pathlib.Path("cub/skills/cub-verify-eval/SKILL.md").read_text()
    assert "OFFLINE" in body or "offline" in body.lower(), \
        "cub-verify-eval SKILL.md must state the deterministic core is offline"


def test_commands_count_still_22_after_a3():
    """A3 must not add a plugin command — count must still be 22 (now 23 with cub-goal)."""
    import json as _json
    m = _json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, \
        f"A3 must not add a plugin command: expected 23, got {len(m['commands'])}"
