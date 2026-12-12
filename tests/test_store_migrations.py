import sqlite3
from overseer.store import Store

# dataset_examples as it stands through migration 26 (provenance added, no crosscheck_item).
# A real DB at migration >=26 always has this table; tests that simulate such a DB must
# create it so later dataset_examples migrations (e.g. 32) can ALTER it.
_DATASET_EXAMPLES_V20 = (
    "CREATE TABLE dataset_examples (id TEXT PRIMARY KEY, task_context TEXT, artifact TEXT,"
    " reviewer_state TEXT, reviewer_confidence REAL, human_label TEXT, quality TEXT,"
    " source TEXT, held_out INTEGER NOT NULL DEFAULT 0, created_at REAL,"
    " est_marginal_gain REAL, graded_by TEXT, audit_status TEXT, human_confidence REAL,"
    " human_competence TEXT, provenance TEXT)")


def test_migrates_old_db_adds_columns(tmp_path):
    db = str(tmp_path / "o.db")
    # Simulate an OLD db: a jobs table without the durability columns.
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, brief_path TEXT, goal TEXT, status TEXT,"
        " worktree_path TEXT, branch TEXT, base_sha TEXT, max_iterations INTEGER,"
        " created_at REAL, updated_at REAL);"
    )
    conn.commit(); conn.close()
    Store(db)  # opening with the new Store must migrate
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
    assert {"pid", "heartbeat_at", "max_wall_seconds", "max_wall_seconds_total",
            "max_turns_per_iteration", "turn_count"} <= cols
    icols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(iterations)")}
    assert {"checkpoint_sha", "checkpoint_at"} <= icols


def test_migrations_idempotent(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db); Store(db)  # second open must not error or double-apply
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    assert sorted(v[0] for v in rows) == sorted(set(v[0] for v in rows))  # no duplicate versions


def test_new_columns_have_defaults(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    job = s.get_job("j1")
    assert job["turn_count"] == 0 and job["heartbeat_at"] is None and job["pid"] is None


def test_migration_26_adds_provenance_and_crosscheck_round(tmp_path):
    db = str(tmp_path / "old.db")
    # Simulate an OLD db: dataset_examples WITHOUT provenance, with a held_out=1 row.
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE dataset_examples (id TEXT PRIMARY KEY, task_context TEXT, artifact TEXT,"
        " reviewer_state TEXT, reviewer_confidence REAL, human_label TEXT, quality TEXT,"
        " source TEXT, held_out INTEGER NOT NULL DEFAULT 0, created_at REAL,"
        " est_marginal_gain REAL, graded_by TEXT, audit_status TEXT,"
        " human_confidence REAL, human_competence TEXT);"
    )
    conn.execute(
        "INSERT INTO dataset_examples (id, task_context, artifact, reviewer_state,"
        " reviewer_confidence, human_label, quality, source, held_out, created_at, human_competence)"
        " VALUES ('g1','tc','art','pass',0.9,'pass','good','real_run',1,1.0,'backed')"
    )
    # Mark migrations 1..25 as already applied so only migration 26 runs against this old DB.
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
    for v in range(1, 26):
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
    conn.commit(); conn.close()

    Store(db)  # opening must migrate

    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(dataset_examples)")}
    assert "provenance" in cols
    tables = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "crosscheck_round" in tables
    # backfill: held_out=1 row → provenance 'graded'
    prov = sqlite3.connect(db).execute(
        "SELECT provenance FROM dataset_examples WHERE id='g1'").fetchone()[0]
    assert prov == "graded"


def test_migration_26_idempotent(tmp_path):
    db = str(tmp_path / "idem.db")
    Store(db); Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 26 in versions
    assert sorted(versions) == sorted(set(versions))


def test_migration_27_adds_high_stakes_above_paygrade(tmp_path):
    db = str(tmp_path / "old20.db")
    # Simulate a DB with migrations 1..26 applied (jobs table WITHOUT the new columns).
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, brief_path TEXT NOT NULL,"
        " goal TEXT NOT NULL, status TEXT NOT NULL, worktree_path TEXT NOT NULL,"
        " branch TEXT NOT NULL, base_sha TEXT NOT NULL, max_iterations INTEGER NOT NULL,"
        " created_at REAL NOT NULL, updated_at REAL NOT NULL);"
        "CREATE TABLE dataset_examples (id TEXT PRIMARY KEY, task_context TEXT,"
        " artifact TEXT, reviewer_state TEXT, reviewer_confidence REAL,"
        " human_label TEXT, quality TEXT, source TEXT, held_out INTEGER NOT NULL DEFAULT 0,"
        " created_at REAL, est_marginal_gain REAL, graded_by TEXT, audit_status TEXT,"
        " human_confidence REAL, human_competence TEXT, provenance TEXT);"
        "CREATE TABLE crosscheck_round (id TEXT PRIMARY KEY, item_id TEXT, round_n INTEGER,"
        " method TEXT, verdict TEXT, confidence REAL, machine_anchored INTEGER,"
        " what_varied TEXT, created_at REAL);"
    )
    # Insert a job row with the old schema (no high_stakes/above_paygrade columns).
    conn.execute(
        "INSERT INTO jobs (job_id, brief_path, goal, status, worktree_path, branch,"
        " base_sha, max_iterations, created_at, updated_at)"
        " VALUES ('old-job','b.yaml','G','running','/wt','br','sha',3,1.0,1.0)"
    )
    # Mark migrations 1..26 as applied so only migration 27 runs.
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
    for v in range(1, 27):
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
    conn.commit(); conn.close()

    Store(db)  # must apply migration 27

    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(jobs)")}
    assert "high_stakes" in cols, f"high_stakes missing from jobs; cols={cols}"
    assert "above_paygrade" in cols, f"above_paygrade missing from jobs; cols={cols}"

    # Existing row must default to 0
    row = sqlite3.connect(db).execute(
        "SELECT high_stakes, above_paygrade FROM jobs WHERE job_id='old-job'"
    ).fetchone()
    assert row[0] == 0 and row[1] == 0, f"defaults not 0: {row}"


def test_migration_27_idempotent(tmp_path):
    db = str(tmp_path / "idem27.db")
    Store(db); Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 27 in versions
    assert sorted(versions) == sorted(set(versions))


_EVIDENCE_COLS = {"check_command", "check_output", "check_exit",
                  "baseline_failed", "grounding_path", "evidence_ok"}


def test_migration_28_adds_evidence_columns(tmp_path):
    db = str(tmp_path / "old28.db")
    # Simulate a DB with migrations 1..27 applied: crosscheck_round WITHOUT the 6 evidence cols.
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE crosscheck_round (id TEXT PRIMARY KEY, item_id TEXT, round_n INTEGER,"
        " method TEXT, verdict TEXT, confidence REAL, machine_anchored INTEGER,"
        " what_varied TEXT, created_at REAL);"
    )
    # A legacy row.
    conn.execute(
        "INSERT INTO crosscheck_round (id, item_id, round_n, method, verdict, confidence,"
        " machine_anchored, what_varied, created_at)"
        " VALUES ('legacy','A',1,'falsify','v',0.4,0,NULL,1.0)"
    )
    conn.execute(_DATASET_EXAMPLES_V20)
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
    for v in range(1, 28):
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
    conn.commit(); conn.close()

    Store(db)  # must apply migration 28

    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(crosscheck_round)")}
    assert _EVIDENCE_COLS <= cols, f"missing evidence cols; cols={cols}"

    # Legacy row reads back with the new columns NULL.
    row = sqlite3.connect(db).execute(
        "SELECT check_command, check_output, check_exit, baseline_failed, grounding_path,"
        " evidence_ok FROM crosscheck_round WHERE id='legacy'"
    ).fetchone()
    assert all(v is None for v in row), f"legacy evidence cols not NULL: {row}"


def test_migration_28_idempotent(tmp_path):
    db = str(tmp_path / "idem28.db")
    Store(db); Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 28 in versions
    assert sorted(versions) == sorted(set(versions))


def test_migration_29_adds_verification_eval_tables(tmp_path):
    db = str(tmp_path / "old29.db")
    # Simulate a DB with migrations 1..28 applied but WITHOUT the verification_eval tables.
    conn = sqlite3.connect(db)
    conn.execute(_DATASET_EXAMPLES_V20)
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
    for v in range(1, 29):
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
    conn.commit(); conn.close()

    Store(db)  # must apply migration 29

    db2 = sqlite3.connect(db)
    item_cols = {r[1] for r in db2.execute("PRAGMA table_info(verification_eval_item)")}
    method_cols = {r[1] for r in db2.execute("PRAGMA table_info(verification_eval_method)")}
    assert {"id", "corpus_id", "kind", "intended_verdict", "produced_verdict",
            "created_at"} <= item_cols, f"item cols={item_cols}"
    assert {"id", "item_id", "method", "caught", "machine_anchored",
            "created_at"} <= method_cols, f"method cols={method_cols}"


def test_migration_29_idempotent(tmp_path):
    db = str(tmp_path / "idem29.db")
    Store(db); Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 29 in versions
    assert sorted(versions) == sorted(set(versions))


def test_migration_30_adds_method_weights_table(tmp_path):
    db = str(tmp_path / "old30.db")
    # Simulate a DB with migrations 1..29 applied but WITHOUT method_weights.
    conn = sqlite3.connect(db)
    conn.execute(_DATASET_EXAMPLES_V20)
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
    for v in range(1, 30):
        conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, 0)", (v,))
    conn.commit(); conn.close()

    Store(db)  # must apply migration 30

    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(method_weights)")}
    assert {"method", "weight", "marginal_detection_rate", "n_seeded",
            "calibrated", "updated_at"} <= cols, f"method_weights cols={cols}"


def test_migration_30_idempotent(tmp_path):
    db = str(tmp_path / "idem30.db")
    Store(db); Store(db)
    rows = sqlite3.connect(db).execute("SELECT version FROM schema_migrations").fetchall()
    versions = [v[0] for v in rows]
    assert 30 in versions
    assert sorted(versions) == sorted(set(versions))
