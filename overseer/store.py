import json
import math
import sqlite3
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    brief_path TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    worktree_path TEXT NOT NULL,
    branch TEXT NOT NULL,
    base_sha TEXT NOT NULL,
    max_iterations INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS iterations (
    job_id TEXT NOT NULL,
    n INTEGER NOT NULL,
    worker_report TEXT NOT NULL,
    verdict TEXT NOT NULL,
    verdict_detail TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    created_at REAL NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0,
    needs_review INTEGER NOT NULL DEFAULT 0,
    applied_principles TEXT NOT NULL DEFAULT '[]',
    diff TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (job_id, n)
);
CREATE TABLE IF NOT EXISTS principles (
    id TEXT PRIMARY KEY, text TEXT NOT NULL, domain TEXT NOT NULL,
    source_feedback_id TEXT, is_synthetic INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active', created_at REAL NOT NULL,
    clean_streak INTEGER NOT NULL DEFAULT 0, calibrated INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL, n INTEGER NOT NULL,
    human_verdict TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    structured_scores TEXT, distilled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS gold_items (
    id TEXT PRIMARY KEY, job_id TEXT, n INTEGER,
    human_verdict TEXT NOT NULL, source_feedback_id TEXT, created_at REAL NOT NULL,
    context TEXT, artifact TEXT);
CREATE TABLE IF NOT EXISTS probes (
    id TEXT PRIMARY KEY, principle_id TEXT NOT NULL, scenario TEXT NOT NULL,
    candidate_answer TEXT NOT NULL, intended_verdict TEXT NOT NULL, is_contrast INTEGER NOT NULL,
    reviewer_verdict TEXT, reviewer_confidence REAL, status TEXT NOT NULL,
    human_verdict TEXT, created_at REAL NOT NULL);
"""

_MIGRATIONS: dict[int, list[str]] = {
    1: [
        "ALTER TABLE jobs ADD COLUMN pid INTEGER",
        "ALTER TABLE jobs ADD COLUMN heartbeat_at REAL",
        "ALTER TABLE jobs ADD COLUMN max_wall_seconds REAL",
        "ALTER TABLE jobs ADD COLUMN max_wall_seconds_total REAL",
        "ALTER TABLE jobs ADD COLUMN max_turns_per_iteration INTEGER",
        "ALTER TABLE jobs ADD COLUMN turn_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE iterations ADD COLUMN checkpoint_sha TEXT",
        "ALTER TABLE iterations ADD COLUMN checkpoint_at REAL",
    ],
    2: ["ALTER TABLE jobs ADD COLUMN batch_id TEXT"],
    3: [
        """CREATE TABLE IF NOT EXISTS dataset_examples (
            id TEXT PRIMARY KEY,
            task_context TEXT,
            artifact TEXT,
            reviewer_state TEXT,
            reviewer_confidence REAL,
            human_label TEXT,
            quality TEXT,
            source TEXT,
            held_out INTEGER NOT NULL DEFAULT 0,
            created_at REAL
        )"""
    ],
    4: [
        """CREATE TABLE IF NOT EXISTS session_state (
            project TEXT PRIMARY KEY,
            goal TEXT,
            current_focus TEXT,
            next_action TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            updated_at REAL
        )""",
        """CREATE TABLE IF NOT EXISTS session_plan (
            id TEXT PRIMARY KEY,
            project TEXT,
            item TEXT,
            done INTEGER NOT NULL DEFAULT 0,
            created_at REAL
        )""",
        """CREATE TABLE IF NOT EXISTS session_decision (
            id TEXT PRIMARY KEY,
            project TEXT,
            text TEXT,
            created_at REAL
        )""",
    ],
    5: [
        "ALTER TABLE dataset_examples ADD COLUMN est_marginal_gain REAL",
    ],
    6: [
        "ALTER TABLE dataset_examples ADD COLUMN graded_by TEXT",
        "ALTER TABLE dataset_examples ADD COLUMN audit_status TEXT",
        "CREATE TABLE IF NOT EXISTS calibration (id INTEGER PRIMARY KEY CHECK (id=1), agreement REAL, n_gold INTEGER, prev_agreement REAL, updated_at REAL)",
    ],
    7: [
        "ALTER TABLE dataset_examples ADD COLUMN human_confidence REAL",
        "ALTER TABLE dataset_examples ADD COLUMN human_competence TEXT",
    ],
    8: [
        """CREATE TABLE IF NOT EXISTS crosscheck (
            id TEXT PRIMARY KEY,
            task_context TEXT,
            artifact TEXT,
            reviewer_verdict TEXT,
            critic_verdict TEXT,
            agree INTEGER,
            divergence_note TEXT,
            created_at REAL
        )"""
    ],
    9: [
        "ALTER TABLE crosscheck ADD COLUMN outcome TEXT",
        "ALTER TABLE crosscheck ADD COLUMN lesson TEXT",
    ],
    10: [
        """CREATE TABLE IF NOT EXISTS metric_snapshots (
            id TEXT PRIMARY KEY,
            created_at REAL,
            agreement REAL,
            n_gold INTEGER,
            audit_rate REAL,
            critic_precision REAL,
            critic_value_rate REAL,
            principles_count INTEGER,
            jobs_passed INTEGER,
            jobs_total INTEGER,
            median_iters_to_done REAL
        )"""
    ],
    11: [
        "ALTER TABLE crosscheck ADD COLUMN distilled_at REAL",
    ],
    12: [
        "ALTER TABLE jobs ADD COLUMN deps TEXT",
    ],
    13: [
        """CREATE TABLE IF NOT EXISTS memory_notes (
            id TEXT PRIMARY KEY,
            project TEXT,
            kind TEXT,
            title TEXT,
            content TEXT,
            source TEXT,
            status TEXT DEFAULT 'active',
            used_count INTEGER DEFAULT 0,
            created_at REAL
        )"""
    ],
    14: [
        "ALTER TABLE metric_snapshots ADD COLUMN memory_count INTEGER",
    ],
    15: [
        """CREATE TABLE IF NOT EXISTS program_state (
            program_id TEXT PRIMARY KEY,
            question TEXT,
            field TEXT,
            open_questions TEXT,
            findings TEXT,
            threads TEXT,
            iteration_history TEXT,
            status TEXT DEFAULT 'active',
            budget_max_wall_seconds REAL,
            budget_max_subquestions INTEGER,
            budget_max_depth INTEGER,
            spent_subquestions INTEGER DEFAULT 0,
            created_at REAL,
            updated_at REAL
        )""",
        "ALTER TABLE jobs ADD COLUMN program_id TEXT",
    ],
    16: [
        """CREATE TABLE IF NOT EXISTS data_requests (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            program_id TEXT,
            source TEXT,
            query TEXT,
            reason TEXT,
            status TEXT DEFAULT 'open',
            created_at REAL
        )""",
    ],
    17: [
        "ALTER TABLE jobs ADD COLUMN escalation_count INTEGER NOT NULL DEFAULT 0",
    ],
    18: [
        "ALTER TABLE program_state ADD COLUMN kind TEXT DEFAULT 'research'",
        "ALTER TABLE program_state ADD COLUMN program_branch TEXT",
    ],
    19: [
        "ALTER TABLE jobs ADD COLUMN plain INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE jobs ADD COLUMN snapshot TEXT",
    ],
    20: [
        """CREATE TABLE IF NOT EXISTS eval_sets (
            version TEXT PRIMARY KEY,
            created_at REAL,
            n INTEGER,
            note TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS eval_items (
            id TEXT PRIMARY KEY,
            eval_version TEXT,
            task_context TEXT,
            artifact TEXT,
            human_label TEXT,
            human_competence TEXT,
            created_at REAL
        )""",
    ],
    21: [
        """CREATE TABLE IF NOT EXISTS eval_runs (
            id TEXT PRIMARY KEY,
            eval_version TEXT,
            label TEXT,
            agreement REAL,
            ece REAL,
            brier REAL,
            n INTEGER,
            created_at REAL
        )""",
    ],
    22: [
        "ALTER TABLE dataset_examples ADD COLUMN sampled_by TEXT",
    ],
    23: [
        "ALTER TABLE metric_snapshots ADD COLUMN active_grade_fraction REAL",
    ],
    24: [
        "ALTER TABLE metric_snapshots ADD COLUMN selfplay_blindspots INTEGER",
    ],
    25: [
        "ALTER TABLE probes ADD COLUMN source TEXT",
    ],
    26: [
        "ALTER TABLE dataset_examples ADD COLUMN provenance TEXT",
        "UPDATE dataset_examples SET provenance='graded' WHERE held_out=1 AND provenance IS NULL",
        "CREATE TABLE IF NOT EXISTS crosscheck_round (id TEXT PRIMARY KEY, item_id TEXT, round_n INTEGER, method TEXT, verdict TEXT, confidence REAL, machine_anchored INTEGER, what_varied TEXT, created_at REAL)",
    ],
    27: [
        "ALTER TABLE jobs ADD COLUMN high_stakes INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE jobs ADD COLUMN above_paygrade INTEGER NOT NULL DEFAULT 0",
    ],
    28: [
        "ALTER TABLE crosscheck_round ADD COLUMN check_command TEXT",
        "ALTER TABLE crosscheck_round ADD COLUMN check_output TEXT",
        "ALTER TABLE crosscheck_round ADD COLUMN check_exit INTEGER",
        "ALTER TABLE crosscheck_round ADD COLUMN baseline_failed INTEGER",
        "ALTER TABLE crosscheck_round ADD COLUMN grounding_path TEXT",
        "ALTER TABLE crosscheck_round ADD COLUMN evidence_ok INTEGER",
    ],
    29: [
        "CREATE TABLE IF NOT EXISTS verification_eval_item (id TEXT PRIMARY KEY, corpus_id TEXT, kind TEXT, intended_verdict TEXT, produced_verdict TEXT, created_at REAL)",
        "CREATE TABLE IF NOT EXISTS verification_eval_method (id TEXT PRIMARY KEY, item_id TEXT, method TEXT, caught INTEGER, machine_anchored INTEGER, created_at REAL)",
    ],
    30: [
        "CREATE TABLE IF NOT EXISTS method_weights (method TEXT PRIMARY KEY, weight REAL, marginal_detection_rate REAL, n_seeded INTEGER, calibrated INTEGER, updated_at REAL)",
    ],
    31: [
        "CREATE TABLE IF NOT EXISTS verification_catch_snapshot (id TEXT PRIMARY KEY, corpus_id TEXT, true_catch_rate REAL, false_positive_rate REAL, n_seeded INTEGER, n_correct INTEGER, created_at REAL)",
    ],
    32: ["ALTER TABLE dataset_examples ADD COLUMN crosscheck_item TEXT"],
    33: [
        "CREATE TABLE IF NOT EXISTS confidence_calibration (id INTEGER PRIMARY KEY CHECK (id=1), method TEXT, params TEXT, ece_before REAL, ece_after REAL, n INTEGER, fit_at REAL)",
    ],
    34: [
        # Use a callable to safely add columns to metric_snapshots only if the table exists.
        # In test-simulated "old" DBs, metric_snapshots may not exist (only specific tables are
        # created for each migration test), so we guard by checking table existence first.
        lambda conn: [
            conn.execute("ALTER TABLE metric_snapshots ADD COLUMN calibration_ece REAL"),
            conn.execute("ALTER TABLE metric_snapshots ADD COLUMN calibration_method TEXT"),
        ] if "metric_snapshots" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='metric_snapshots'"
            )
        } else None,
    ],
    35: [
        """CREATE TABLE IF NOT EXISTS decision_log (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            n INTEGER,
            decision_point TEXT,
            context TEXT,
            action TEXT,
            outcome TEXT,
            reward REAL,
            created_at REAL
        )""",
    ],
    36: [
        """CREATE TABLE IF NOT EXISTS policy_value (
            decision_point TEXT,
            action TEXT,
            mean_reward REAL,
            n INTEGER,
            updated_at REAL,
            PRIMARY KEY (decision_point, action)
        )""",
        lambda conn: [
            conn.execute("ALTER TABLE metric_snapshots ADD COLUMN policy_lift REAL"),
        ] if "metric_snapshots" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='metric_snapshots'"
            )
        } else None,
    ],
    37: [
        """CREATE TABLE IF NOT EXISTS embedding_cache (
            source TEXT,
            source_id TEXT,
            model_id TEXT,
            vector TEXT,
            created_at REAL,
            PRIMARY KEY (source, source_id, model_id)
        )""",
    ],
    38: [
        """CREATE TABLE IF NOT EXISTS reward_model (
            id TEXT PRIMARY KEY,
            model_blob BLOB,
            n INTEGER,
            feature_dim INTEGER,
            train_accuracy REAL,
            status TEXT,
            created_at REAL
        )""",
    ],
    39: [
        "ALTER TABLE reward_model ADD COLUMN eval_agreement REAL",
        "ALTER TABLE reward_model ADD COLUMN eval_ece REAL",
        "ALTER TABLE reward_model ADD COLUMN eval_brier REAL",
        "ALTER TABLE reward_model ADD COLUMN eval_n INTEGER",
    ],
    40: [
        """CREATE TABLE IF NOT EXISTS activity_events (
            id TEXT PRIMARY KEY,
            ts REAL,
            project TEXT,
            session_id TEXT,
            event_type TEXT,
            task_type TEXT,
            content TEXT,
            summary TEXT,
            outcome TEXT,
            duration_s REAL,
            meta TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS activity_config (
            id INTEGER PRIMARY KEY CHECK (id=1),
            capture_level TEXT,
            updated_at REAL
        )""",
    ],
    41: [
        """CREATE TABLE IF NOT EXISTS learned_patterns (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            support INTEGER NOT NULL DEFAULT 0,
            confidence REAL NOT NULL DEFAULT 0.0,
            updated_at REAL NOT NULL
        )""",
    ],
    42: [
        """CREATE TABLE IF NOT EXISTS maintenance_state (
            id INTEGER PRIMARY KEY CHECK (id=1),
            last_policy_refit_at REAL,
            last_outcome_count INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0
        )""",
    ],
    43: [
        # Per-axis grade store: JSON blob on dataset_examples capturing
        # {axis: {verdict, backed: bool}} for human-judgeable axes
        # (relevance/addressed_ask/obvious_errors/style/completeness) and
        # the correctness disposition chosen by the user.
        # axis_grades=NULL means old-style single-verdict grade (backward-compat).
        # Guard: dataset_examples may not exist in simulated test-only old DBs.
        lambda conn: [
            conn.execute("ALTER TABLE dataset_examples ADD COLUMN axis_grades TEXT"),
            conn.execute("ALTER TABLE dataset_examples ADD COLUMN correctness_disposition TEXT"),
        ] if "dataset_examples" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='dataset_examples'"
            )
        } else None,
    ],
    44: [
        # Machine per-axis PROPOSALS: JSON blob on dataset_examples capturing
        # the reviewer's proposed per-axis judgments before any human confirmation.
        # {axis: {verdict: pass|fail|na, confidence: float}} for all applicable axes
        # (relevance/addressed_ask/obvious_errors/style/completeness/correctness).
        # axis_proposals=NULL means no machine proposals (backward-compat, graceful).
        # INTEGRITY: axis_proposals are NEVER gold. Only axis_grades (human backing)
        # from review-grade creates human-axis gold. This column is purely informational.
        # Guard: dataset_examples may not exist in simulated test-only old DBs.
        lambda conn: [
            conn.execute("ALTER TABLE dataset_examples ADD COLUMN axis_proposals TEXT"),
        ] if "dataset_examples" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='dataset_examples'"
            )
        } else None,
    ],
    45: [
        # Per-job oracle freeze: paths + sha256 checksums of the acceptance test/golden files
        # written into the worker worktree at materialize-time (the FROZEN ground truth).
        # oracle_paths  — JSON list[str]  of repo-relative paths that form the oracle.
        # oracle_checksums — JSON {path: sha256hex} of frozen content hashes.
        # NULL means no frozen oracle (old jobs / no test_files) — graceful, backward-compat.
        # Guard: jobs table may not exist in simulated test-only old DBs.
        lambda conn: [
            conn.execute("ALTER TABLE jobs ADD COLUMN oracle_paths TEXT"),
            conn.execute("ALTER TABLE jobs ADD COLUMN oracle_checksums TEXT"),
        ] if "jobs" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='jobs'"
            )
        } else None,
    ],
    46: [
        # Per-job check_command hash: sha256 of the acceptance check_command string,
        # frozen at job-create time (the FROZEN ground truth for the check command).
        # check_command_hash — TEXT sha256hex, or NULL for old jobs / no check_command.
        # Backward-compat: old jobs without a check_command → NULL hash, graceful.
        # Guard: jobs table may not exist in simulated test-only old DBs.
        lambda conn: [
            conn.execute("ALTER TABLE jobs ADD COLUMN check_command_hash TEXT"),
        ] if "jobs" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='jobs'"
            )
        } else None,
    ],
    47: [
        # Per-job check_command TEXT: the verbatim frozen check_command string,
        # stored at job-create time alongside the hash (v46).  This is the SOLE
        # ground truth for Phase 4 (wrapper-script detection): extracting path tokens
        # from the frozen text must never read the live/mutable brief YAML.
        # check_command_text — TEXT, or NULL for old jobs / no check_command.
        # Guard: jobs table may not exist in simulated test-only old DBs.
        lambda conn: [
            conn.execute("ALTER TABLE jobs ADD COLUMN check_command_text TEXT"),
        ] if "jobs" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='jobs'"
            )
        } else None,
    ],
}

# Provisional (UNCALIBRATED) independence weights. These are documented defaults,
# NOT measured truth: independence_stats labels them weights_source="provisional".
# Once enough seeded-error data exists they are replaced by data-calibrated weights
# (each method's measured marginal/sole-catcher detection rate).
_METHOD_WEIGHTS: dict[str, float] = {
    "falsify": 0.5,
    "opposite-assumptions": 0.5,
    "sensitivity-sweep": 1.0,
    "independent-rederivation": 1.0,
    "real-data": 1.0,
}
_MACHINE_ANCHORED_METHODS = {"sensitivity-sweep", "independent-rederivation", "real-data"}

# The 5 canonical verification methods (each gets a calibrated weight row).
_CANONICAL_METHODS = [
    "falsify", "opposite-assumptions", "sensitivity-sweep",
    "independent-rederivation", "real-data",
]

# Minimum number of seeded-error eval items before calibrated weights are trusted.
# A sample-size gate, analogous to the breaker's n_gold<5 guard: below it the
# measured marginals are too noisy, so independence_stats stays on the provisional
# defaults (weights_source="provisional"). Weights are still written so the table
# is inspectable, but with calibrated=0.
CALIBRATION_MIN_N = 10


def _wilson_ci(k, n, z=1.96):
    """Wilson score interval for a proportion (k successes of n trials).

    Standard statistic (NOT an invented index). Returns [lo, hi] clamped to
    [0, 1], or None when n == 0 (no denominator). z=1.96 -> ~95% interval.
    """
    if n == 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = (z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / denom
    return [max(0.0, center - half), min(1.0, center + half)]


class Store:
    def __init__(self, db_path: str):
        self._db_path = db_path
        with self._connect() as conn:
            # Execute each schema statement individually to participate in transaction
            for stmt in _SCHEMA.split(";"):
                stmt = stmt.strip()
                if stmt:
                    conn.execute(stmt)
        self._apply_migrations()
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")

    def _apply_migrations(self) -> None:
        with self._connect() as conn:
            applied = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
            for version in sorted(_MIGRATIONS):
                if version in applied:
                    continue
                for stmt in _MIGRATIONS[version]:
                    if callable(stmt):
                        stmt(conn)
                    else:
                        conn.execute(stmt)
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, time.time()),
                )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def create_job(self, job_id, brief_path, goal, worktree_path, branch, base_sha, max_iterations, batch_id=None, deps=None, status="running", program_id=None, plain=0, snapshot=None, high_stakes=0, above_paygrade=0) -> None:
        now = time.time()
        deps_json = json.dumps(deps or [])
        snapshot_json = json.dumps(snapshot) if snapshot is not None else None
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO jobs (job_id, brief_path, goal, status, worktree_path, branch, base_sha, max_iterations, created_at, updated_at, batch_id, deps, program_id, plain, snapshot, high_stakes, above_paygrade) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, brief_path, goal, status, worktree_path, branch, base_sha, max_iterations, now, now, batch_id, deps_json, program_id, int(plain), snapshot_json, int(bool(high_stakes)), int(bool(above_paygrade))),
            )

    def get_job(self, job_id) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["deps"] = json.loads(d["deps"]) if d.get("deps") else []
        d["snapshot"] = json.loads(d["snapshot"]) if d.get("snapshot") else None
        # Parse oracle fields (v45) — may be absent on old DBs (None → no oracle frozen)
        d["oracle_paths"] = json.loads(d["oracle_paths"]) if d.get("oracle_paths") else []
        d["oracle_checksums"] = json.loads(d["oracle_checksums"]) if d.get("oracle_checksums") else {}
        return d

    def set_oracle(self, job_id: str, oracle_paths: list, oracle_checksums: dict) -> None:
        """Freeze the oracle for a job (v45). Idempotent — safe to call multiple times.

        oracle_paths: repo-relative path list (the acceptance test/golden files)
        oracle_checksums: {path: sha256hex} of the frozen file contents
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET oracle_paths=?, oracle_checksums=?, updated_at=? WHERE job_id=?",
                (json.dumps(oracle_paths), json.dumps(oracle_checksums), time.time(), job_id),
            )

    def get_oracle(self, job_id: str) -> dict:
        """Return the frozen oracle for a job.

        Returns {"oracle_paths": [...], "oracle_checksums": {...}}.
        Both are empty ([], {}) when no oracle is frozen (old jobs / no test_files).
        """
        job = self.get_job(job_id)
        if job is None:
            return {"oracle_paths": [], "oracle_checksums": {}}
        return {
            "oracle_paths": job.get("oracle_paths") or [],
            "oracle_checksums": job.get("oracle_checksums") or {},
        }

    def set_check_command_hash(self, job_id: str, check_command_hash: str) -> None:
        """Freeze the check_command hash for a job (v46). Idempotent.

        check_command_hash: sha256hex of the check_command string, or None to clear.
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET check_command_hash=?, updated_at=? WHERE job_id=?",
                (check_command_hash, time.time(), job_id),
            )

    def get_check_command_hash(self, job_id: str) -> str | None:
        """Return the frozen check_command hash for a job, or None if not frozen.

        None means no frozen hash (old jobs / no check_command) — graceful, backward-compat.
        """
        job = self.get_job(job_id)
        if job is None:
            return None
        return job.get("check_command_hash")

    def set_check_command_text(self, job_id: str, check_command_text: str) -> None:
        """Freeze the verbatim check_command TEXT for a job (v47). Idempotent.

        This is the SOLE ground truth for Phase 4 (wrapper-script detection).
        Never read the live brief file when this is available.
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET check_command_text=?, updated_at=? WHERE job_id=?",
                (check_command_text, time.time(), job_id),
            )

    def get_check_command_text(self, job_id: str) -> str | None:
        """Return the frozen verbatim check_command text for a job, or None if not stored.

        None means no frozen text (old jobs / no check_command) — graceful, backward-compat.
        """
        job = self.get_job(job_id)
        if job is None:
            return None
        return job.get("check_command_text")

    def update_job_status(self, job_id, status) -> None:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE job_id = ?",
                (status, time.time(), job_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(job_id)

    def add_iteration(self, job_id, n, worker_report, verdict, verdict_detail, commit_sha,
                      confidence=1.0, needs_review=0, applied_principles=None, diff="") -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO iterations (job_id, n, worker_report, verdict, verdict_detail, commit_sha,"
                " created_at, confidence, needs_review, applied_principles, diff)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, n, worker_report, verdict, verdict_detail, commit_sha, time.time(),
                 confidence, int(needs_review), json.dumps(applied_principles or []), diff),
            )

    def get_iterations(self, job_id) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM iterations WHERE job_id = ? ORDER BY n ASC", (job_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def latest_iteration(self, job_id) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM iterations WHERE job_id = ? ORDER BY n DESC LIMIT 1", (job_id,)
            ).fetchone()
        return dict(row) if row else None

    def add_principle(self, principle_id, text, domain, source_feedback_id=None, is_synthetic=0):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO principles (id,text,domain,source_feedback_id,is_synthetic,status,created_at)"
                " VALUES (?,?,?,?,?, 'active', ?)",
                (principle_id, text, domain, source_feedback_id, int(is_synthetic), time.time()))

    def list_active_principles(self):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM principles WHERE status='active' ORDER BY created_at ASC").fetchall()
        return [dict(r) for r in rows]

    def retire_principle(self, principle_id):
        with self._connect() as conn:
            conn.execute("UPDATE principles SET status='retired' WHERE id=?", (principle_id,))

    def add_feedback(self, feedback_id, job_id, n, human_verdict, note="", structured_scores=None):
        """Insert a feedback row.  Returns True if a new row was created, False if
        the id already existed (idempotent / INSERT OR IGNORE semantics)."""
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO feedback"
                " (id,job_id,n,human_verdict,note,structured_scores,distilled,created_at)"
                " VALUES (?,?,?,?,?,?,0,?)",
                (feedback_id, job_id, n, human_verdict, note,
                 json.dumps(structured_scores) if structured_scores is not None else None, time.time()))
            return cursor.rowcount > 0

    def list_feedback(self, only_undistilled=False):
        q = ("SELECT * FROM feedback" +
             (" WHERE distilled=0" if only_undistilled else "") +
             " ORDER BY created_at ASC")
        with self._connect() as conn:
            rows = conn.execute(q).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["structured_scores"] = json.loads(d["structured_scores"]) if d["structured_scores"] else None
            out.append(d)
        return out

    def mark_feedback_distilled(self, feedback_id):
        with self._connect() as conn:
            conn.execute("UPDATE feedback SET distilled=1 WHERE id=?", (feedback_id,))

    def add_gold_item(self, gold_id, job_id, n, human_verdict, source_feedback_id, context=None, artifact=None):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO gold_items (id,job_id,n,human_verdict,source_feedback_id,created_at,context,artifact)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (gold_id, job_id, n, human_verdict, source_feedback_id, time.time(), context, artifact))

    def list_gold_items(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM gold_items ORDER BY created_at ASC").fetchall()
        return [dict(r) for r in rows]

    def get_principle(self, principle_id):
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM principles WHERE id=?", (principle_id,)).fetchone()
        return dict(row) if row else None

    def bump_clean_streak(self, principle_id) -> int:
        with self._connect() as conn:
            conn.execute("UPDATE principles SET clean_streak = clean_streak + 1 WHERE id=?", (principle_id,))
            row = conn.execute("SELECT clean_streak FROM principles WHERE id=?", (principle_id,)).fetchone()
        return row["clean_streak"]

    def reset_clean_streak(self, principle_id):
        with self._connect() as conn:
            conn.execute("UPDATE principles SET clean_streak=0, calibrated=0 WHERE id=?", (principle_id,))

    def set_calibrated(self, principle_id, value=1):
        with self._connect() as conn:
            conn.execute("UPDATE principles SET calibrated=? WHERE id=?", (int(value), principle_id))

    def add_probe(self, probe_id, principle_id, scenario, candidate_answer, intended_verdict, is_contrast,
                  reviewer_verdict, reviewer_confidence, status, source=None):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO probes (id,principle_id,scenario,candidate_answer,intended_verdict,"
                "is_contrast,reviewer_verdict,reviewer_confidence,status,human_verdict,created_at,source)"
                " VALUES (?,?,?,?,?,?,?,?,?,NULL,?,?)",
                (probe_id, principle_id, scenario, candidate_answer, intended_verdict, int(is_contrast),
                 reviewer_verdict, reviewer_confidence, status, time.time(), source))

    def get_probe(self, probe_id):
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM probes WHERE id=?", (probe_id,)).fetchone()
        return dict(row) if row else None

    def list_probes(self, status=None, source=None):
        conditions = []
        params = []
        if status is not None:
            conditions.append("status=?")
            params.append(status)
        if source is not None:
            conditions.append("source=?")
            params.append(source)
        q = "SELECT * FROM probes"
        if conditions:
            q += " WHERE " + " AND ".join(conditions)
        q += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def set_probe_grade(self, probe_id, human_verdict):
        with self._connect() as conn:
            conn.execute("UPDATE probes SET human_verdict=?, status='human_graded' WHERE id=?",
                         (human_verdict, probe_id))

    def count_surfaced_today(self) -> int:
        import datetime
        midnight = datetime.datetime.now(datetime.timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0).timestamp()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) c FROM probes WHERE status='surfaced' AND created_at>=?", (midnight,)).fetchone()
        return row["c"]

    def update_heartbeat(self, job_id):
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET heartbeat_at=? WHERE job_id=?", (time.time(), job_id))

    def set_pid(self, job_id, pid):
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET pid=? WHERE job_id=?", (pid, job_id))

    def recover_stale_jobs(self, stale_seconds=180):
        cutoff = time.time() - stale_seconds
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id FROM jobs WHERE status='running' AND (heartbeat_at IS NULL OR heartbeat_at < ?)",
                (cutoff,)).fetchall()
            ids = [r["job_id"] for r in rows]
            for jid in ids:
                conn.execute("UPDATE jobs SET status='interrupted', updated_at=? WHERE job_id=?", (time.time(), jid))
        return ids

    def _parse_job_row(self, row) -> dict:
        d = dict(row)
        d["deps"] = json.loads(d["deps"]) if d.get("deps") else []
        d["snapshot"] = json.loads(d["snapshot"]) if d.get("snapshot") else None
        return d

    def list_jobs(self, status=None):
        q = "SELECT * FROM jobs" + (" WHERE status=?" if status else "") + " ORDER BY updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(q, (status,) if status else ()).fetchall()
        return [self._parse_job_row(r) for r in rows]

    def list_jobs_by_batch(self, batch_id):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM jobs WHERE batch_id=? ORDER BY created_at", (batch_id,)).fetchall()
        return [self._parse_job_row(r) for r in rows]

    def list_jobs_by_program(self, program_id):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM jobs WHERE program_id=? ORDER BY created_at", (program_id,)).fetchall()
        return [self._parse_job_row(r) for r in rows]

    def portfolio(self, batch_id: str | None) -> dict:
        """Compute the DAG-aware portfolio state for all jobs in a batch.

        If batch_id is None, aggregates over ALL jobs across all batches.

        State rules:
        - "passed" / "escalated" → terminal (done).
        - status == "running" → "running".
        - status == "paused_awaiting_data" → "paused_awaiting_data" (its own non-ready, non-terminal,
          non-blocking state; dependents treat this dep as "waiting", NOT "blocked" — the pause is not
          a failure and must not cascade to block sibling branches or downstream dependents).
        - pending AND all deps status == "passed" → "ready".
        - pending AND (any dep status == "escalated" OR any dep is blocked) → "blocked" (transitive).
        - pending, not ready, not blocked → "waiting".

        A dep_id not present in the batch is treated conservatively:
        if it is unknown (not in the batch index) we treat it as NOT passed,
        so the job stays waiting (or blocked if the missing dep is considered a failure risk).
        Specifically, a missing dep_id is NOT treated as escalated so it doesn't
        cascade to blocked — the job stays "waiting" until resolved externally.
        """
        _TERMINAL = {"passed", "escalated"}
        if batch_id is None:
            jobs = self.list_jobs()
        else:
            jobs = self.list_jobs_by_batch(batch_id)
        # Build index: job_id -> job row
        by_id = {j["job_id"]: j for j in jobs}

        # First pass: assign terminal, running, and paused states
        states: dict[str, str] = {}
        for jid, job in by_id.items():
            s = job["status"]
            if s in _TERMINAL:
                states[jid] = s
            elif s == "running":
                states[jid] = "running"
            elif s == "paused_awaiting_data":
                # Paused jobs get their own state immediately — they are NOT ready and NOT
                # terminal, and critically they must NOT cascade dependents to "blocked".
                # Dependents of a paused dep stay "waiting" until it resumes.
                states[jid] = "paused_awaiting_data"
            # else: pending-like (pending, interrupted, etc.) — resolved below

        # Iterative resolution for pending jobs
        # We repeat until no state changes (handles transitive blocking)
        pending_ids = [jid for jid in by_id if jid not in states]
        changed = True
        while changed:
            changed = False
            for jid in list(pending_ids):
                if jid in states:
                    continue  # already resolved this pass
                job = by_id[jid]
                deps = job.get("deps") or []
                dep_states = []
                for dep_id in deps:
                    if dep_id in states:
                        dep_states.append(states[dep_id])
                    else:
                        # dep not yet resolved — treat as "unresolved"
                        dep_states.append("unresolved")

                # Check blocked: any dep is escalated or blocked (paused_awaiting_data is NOT blocking)
                if any(ds in ("escalated", "blocked") for ds in dep_states):
                    states[jid] = "blocked"
                    changed = True
                elif all(ds == "passed" for ds in dep_states):
                    # All deps passed (or no deps → trivially ready)
                    states[jid] = "ready"
                    changed = True
                # else: some deps are unresolved/waiting/running/paused → stay unresolved

        # Anything still unresolved after convergence is "waiting"
        for jid in pending_ids:
            if jid not in states:
                states[jid] = "waiting"

        result_jobs = []
        counts: dict[str, int] = {}
        for job in jobs:
            jid = job["job_id"]
            state = states.get(jid, "waiting")
            result_jobs.append({
                "id": jid,
                "status": job["status"],
                "deps": job.get("deps") or [],
                "state": state,
            })
            counts[state] = counts.get(state, 0) + 1

        return {"jobs": result_jobs, "counts": counts}

    def ready_jobs(self, batch_id: str | None) -> list:
        """Return job_ids whose portfolio state == 'ready'."""
        p = self.portfolio(batch_id)
        return [j["id"] for j in p["jobs"] if j["state"] == "ready"]

    def get_principle_stats(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT calibrated, COUNT(*) c FROM principles WHERE status='active' GROUP BY calibrated").fetchall()
        by = {r["calibrated"]: r["c"] for r in rows}
        cal = by.get(1, 0); shaky = by.get(0, 0)
        return {"calibrated": cal, "shaky": shaky, "total_active": cal + shaky}

    def list_resumable(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM jobs WHERE status='interrupted' ORDER BY updated_at ASC").fetchall()
        return [dict(r) for r in rows]

    def delete_iteration(self, job_id, n) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM iterations WHERE job_id = ? AND n = ?", (job_id, n))

    def latest_checkpointed_iteration(self, job_id) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM iterations WHERE job_id = ? AND checkpoint_sha IS NOT NULL ORDER BY n DESC LIMIT 1",
                (job_id,),
            ).fetchone()
        return dict(row) if row else None

    def set_iteration_checkpoint(self, job_id, n, checkpoint_sha):
        with self._connect() as conn:
            conn.execute("UPDATE iterations SET checkpoint_sha=?, checkpoint_at=? WHERE job_id=? AND n=?",
                         (checkpoint_sha, time.time(), job_id, n))

    def increment_turn_count(self, job_id, delta):
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET turn_count = turn_count + ? WHERE job_id=?", (delta, job_id))

    def list_reviewable(self):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT i.job_id, i.n, i.verdict, i.confidence, i.needs_review, j.goal "
                "FROM iterations i JOIN jobs j ON j.job_id=i.job_id "
                "WHERE NOT EXISTS (SELECT 1 FROM feedback f WHERE f.job_id=i.job_id AND f.n=i.n) "
                "ORDER BY i.needs_review DESC, i.created_at ASC").fetchall()
        return [dict(r) for r in rows]

    def add_dataset_example(self, id, task_context, artifact, reviewer_state, reviewer_confidence,
                            human_label, quality, source, held_out,
                            est_marginal_gain=None, graded_by="human", audit_status=None,
                            human_confidence=None, human_competence="backed",
                            sampled_by=None, provenance=None, crosscheck_item=None,
                            axis_grades=None, correctness_disposition=None,
                            axis_proposals=None) -> None:
        # Integrity (defense in depth): corroborated rows can never be held-out gold.
        held_out = int(held_out)
        if provenance == "corroborated":
            held_out = 0
        axis_grades_json = json.dumps(axis_grades) if axis_grades is not None else None
        # axis_proposals: MACHINE per-axis proposals — informational ONLY, NEVER gold.
        # Stored alongside the row so review-next can pre-fill per-axis calls.
        axis_proposals_json = json.dumps(axis_proposals) if axis_proposals is not None else None
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO dataset_examples "
                "(id, task_context, artifact, reviewer_state, reviewer_confidence, "
                "human_label, quality, source, held_out, created_at, est_marginal_gain, "
                "graded_by, audit_status, human_confidence, human_competence, sampled_by, provenance, "
                "crosscheck_item, axis_grades, correctness_disposition, axis_proposals) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (id, task_context, artifact, reviewer_state, reviewer_confidence,
                 human_label, quality, source, held_out, time.time(),
                 est_marginal_gain, graded_by, audit_status,
                 human_confidence, human_competence, sampled_by, provenance, crosscheck_item,
                 axis_grades_json, correctness_disposition, axis_proposals_json))

    # --- crosscheck rounds + provenance-split metrics ---

    def add_crosscheck_round(self, id, item_id, round_n, method, verdict, confidence,
                             machine_anchored, what_varied=None,
                             check_command=None, check_output=None, check_exit=None,
                             baseline_failed=None, grounding_path=None, evidence_ok=None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO crosscheck_round "
                "(id, item_id, round_n, method, verdict, confidence, machine_anchored, "
                "what_varied, created_at, check_command, check_output, check_exit, "
                "baseline_failed, grounding_path, evidence_ok) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (id, item_id, round_n, method, verdict, confidence,
                 int(bool(machine_anchored)), what_varied, time.time(),
                 check_command, check_output, check_exit,
                 baseline_failed, grounding_path, evidence_ok))

    def list_crosscheck_rounds(self, item_id) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM crosscheck_round WHERE item_id=? ORDER BY round_n ASC",
                (item_id,)).fetchall()
        return [dict(r) for r in rows]

    def list_crosscheck_round_items(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT item_id FROM crosscheck_round ORDER BY item_id ASC").fetchall()
        return [r["item_id"] for r in rows]

    # --- verification efficacy eval corpus (seeded-error) ---

    def add_verification_eval_item(self, id, corpus_id, kind, intended_verdict,
                                   produced_verdict) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO verification_eval_item "
                "(id, corpus_id, kind, intended_verdict, produced_verdict, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (id, corpus_id, kind, intended_verdict, produced_verdict, time.time()))

    def add_verification_eval_method(self, id, item_id, method, caught,
                                     machine_anchored) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO verification_eval_method "
                "(id, item_id, method, caught, machine_anchored, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (id, item_id, method, int(bool(caught)),
                 int(bool(machine_anchored)), time.time()))

    def list_verification_eval_items(self, corpus_id=None) -> list[dict]:
        with self._connect() as conn:
            if corpus_id is None:
                rows = conn.execute(
                    "SELECT * FROM verification_eval_item ORDER BY created_at ASC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM verification_eval_item WHERE corpus_id=? "
                    "ORDER BY created_at ASC", (corpus_id,)).fetchall()
        return [dict(r) for r in rows]

    def list_verification_eval_methods(self, corpus_id=None) -> list[dict]:
        with self._connect() as conn:
            if corpus_id is None:
                rows = conn.execute(
                    "SELECT m.* FROM verification_eval_method m "
                    "ORDER BY m.created_at ASC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT m.* FROM verification_eval_method m "
                    "JOIN verification_eval_item i ON m.item_id = i.id "
                    "WHERE i.corpus_id=? ORDER BY m.created_at ASC",
                    (corpus_id,)).fetchall()
        return [dict(r) for r in rows]

    def verification_efficacy(self, corpus_id=None) -> dict:
        """Pure compute: directly-measured catch/false-positive/per-method lift.

        No invented composite score; every number is a directly-observed rate.
        Rates are None when their denominator is 0.
        """
        items = self.list_verification_eval_items(corpus_id)
        methods = self.list_verification_eval_methods(corpus_id)

        seeded = [i for i in items if i["kind"] == "seeded_error"]
        correct = [i for i in items if i["kind"] == "correct"]
        n_seeded = len(seeded)
        n_correct = len(correct)

        # true_catch_rate: seeded items whose produced verdict matched intended (== 'fail').
        true_catch_rate = None
        caught_items = sum(
            1 for i in seeded if i["produced_verdict"] == i["intended_verdict"])
        if n_seeded:
            true_catch_rate = caught_items / n_seeded

        # false_positive_rate: correct items flagged fail.
        false_positive_rate = None
        fp = sum(1 for i in correct if i["produced_verdict"] == "fail")
        if n_correct:
            false_positive_rate = fp / n_correct

        # Per-(seeded item) caught-method sets, restricted to in-scope seeded items.
        seeded_ids = {i["id"] for i in seeded}
        caught_methods = {sid: set() for sid in seeded_ids}  # item_id -> {method caught=1}
        caught_machine = {sid: False for sid in seeded_ids}  # any caught method machine-anchored
        method_rows = {sid: set() for sid in seeded_ids}     # item_id -> {method with any row}
        method_names = []  # preserve first-seen order
        for m in methods:
            sid = m["item_id"]
            if sid not in seeded_ids:
                continue
            meth = m["method"]
            if meth not in method_names:
                method_names.append(meth)
            method_rows[sid].add(meth)
            if m["caught"]:
                caught_methods[sid].add(meth)
                if m["machine_anchored"]:
                    caught_machine[sid] = True

        per_method = []
        for meth in method_names:
            n = sum(1 for sid in seeded_ids if meth in method_rows[sid])
            unique_catches = sum(
                1 for sid in seeded_ids if caught_methods[sid] == {meth})
            detection = (
                sum(1 for sid in seeded_ids if meth in caught_methods[sid]) / n_seeded
                if n_seeded else None)
            marginal = (unique_catches / n_seeded if n_seeded else None)
            per_method.append({
                "method": meth,
                "n": n,
                "detection_rate": detection,
                "marginal_detection_rate": marginal,
                # Wilson CI on the unique (sole-catcher) count over the seeded set.
                "marginal_ci": _wilson_ci(unique_catches, n_seeded),
            })

        machine_anchored_catch_rate = None
        claude_only_catch_rate = None
        if n_seeded:
            machine_anchored_catch_rate = (
                sum(1 for sid in seeded_ids if caught_machine[sid]) / n_seeded)
            claude_only_catch_rate = (
                sum(1 for sid in seeded_ids
                    if caught_methods[sid] and not caught_machine[sid]) / n_seeded)

        return {
            "n_seeded": n_seeded,
            "n_correct": n_correct,
            "true_catch_rate": true_catch_rate,
            "true_catch_rate_ci": _wilson_ci(caught_items, n_seeded),
            "false_positive_rate": false_positive_rate,
            "false_positive_rate_ci": _wilson_ci(fp, n_correct),
            # Sample-size adequacy of the seeded set (honesty flag, not a gate).
            "adequate": n_seeded >= CALIBRATION_MIN_N,
            "per_method": per_method,
            "machine_anchored_catch_rate": machine_anchored_catch_rate,
            "claude_only_catch_rate": claude_only_catch_rate,
        }

    def set_method_weight(self, method, weight, marginal_detection_rate,
                          n_seeded, calibrated) -> None:
        """UPSERT a calibrated weight row for a method."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO method_weights "
                "(method, weight, marginal_detection_rate, n_seeded, calibrated, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (method, weight, marginal_detection_rate,
                 int(n_seeded), int(calibrated), time.time()))

    def get_method_weights(self) -> dict:
        """{method: row-dict} for all stored method_weights rows."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM method_weights").fetchall()
        return {r["method"]: dict(r) for r in rows}

    def calibrate_method_weights(self, corpus_id=None) -> dict:
        """Calibrate each canonical method's weight to its MEASURED marginal lift.

        A calibrated weight IS the method's marginal_detection_rate (the fraction of
        seeded errors that ONLY it caught) — the measured rate verbatim, never an
        invented scalar and never normalized. A method with no unique catch gets
        weight 0 (it adds no independent evidence). Rows are flagged calibrated=1
        only when n_seeded >= CALIBRATION_MIN_N (a sample-size gate).
        """
        eff = self.verification_efficacy(corpus_id)
        n_seeded = eff["n_seeded"]
        calibrated = 1 if n_seeded >= CALIBRATION_MIN_N else 0
        marginals = {
            pm["method"]: (pm["marginal_detection_rate"] or 0.0)
            for pm in eff["per_method"]
        }
        weights = {}
        per_method = []
        for method in _CANONICAL_METHODS:
            marginal = marginals.get(method, 0.0)  # absent method -> 0.0
            self.set_method_weight(method, marginal, marginal, n_seeded, calibrated)
            weights[method] = marginal
            # unique_catches is an integer count; recover it from the measured rate.
            unique_catches = round(marginal * n_seeded)
            per_method.append({
                "method": method,
                "weight": marginal,
                "marginal_detection_rate": marginal,
                "ci": _wilson_ci(unique_catches, n_seeded),
                "n_seeded": n_seeded,
            })
        return {
            "n_seeded": n_seeded,
            "calibrated": calibrated,
            "adequate": n_seeded >= CALIBRATION_MIN_N,
            "weights": weights,        # backward-compat {method: weight} map
            "per_method": per_method,  # per-method CI + n_seeded
        }

    def agreement_by_provenance(self, provenance: str) -> dict:
        """Agreement (reviewer_state == human_label) over held_out=1 rows of a provenance."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT reviewer_state, human_label FROM dataset_examples "
                "WHERE held_out=1 AND provenance=? "
                "AND reviewer_state IS NOT NULL AND human_label IS NOT NULL",
                (provenance,)).fetchall()
        n = len(rows)
        if n == 0:
            return {"agreement": None, "n": 0}
        matches = sum(1 for r in rows if r["reviewer_state"] == r["human_label"])
        return {"agreement": matches / n, "n": n}

    def agreement_finetune_slice(self) -> dict:
        """Agreement over graded+adjudicated held-out gold only (corroborated excluded).

        Returns {"agreement": float|None, "n": int}.
        Corroborated rows are held_out=0 so they are already excluded, but the explicit
        provenance filter is defense-in-depth (Invariant 2).
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT reviewer_state, human_label FROM dataset_examples "
                "WHERE held_out=1 AND provenance IN ('graded', 'adjudicated') "
                "AND reviewer_state IS NOT NULL AND human_label IS NOT NULL"
            ).fetchall()
        n = len(rows)
        if n == 0:
            return {"agreement": None, "n": 0}
        matches = sum(1 for r in rows if r["reviewer_state"] == r["human_label"])
        return {"agreement": matches / n, "n": n}

    def corroboration_stats(self) -> dict:
        """Count of corroborated rows. NOT certified — never an agreement figure."""
        with self._connect() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM dataset_examples WHERE provenance='corroborated'"
            ).fetchone()[0]
        return {"n": n, "certified": False}

    # --- axis-grade methods (G2: decomposed grade) ---

    _HUMAN_AXES = ("relevance", "addressed_ask", "obvious_errors", "style", "completeness")
    _CORRECTNESS_DISPOSITIONS = ("backed-pass", "backed-fail", "machine-verified", "unsure", "abstain")

    def list_human_axis_backed_examples(self) -> list[dict]:
        """Return rows where at least one human axis is backed.

        A row qualifies when axis_grades is non-null and at least one of the
        human-judgeable axes (relevance/addressed_ask/obvious_errors/style/completeness)
        has backed=True.  Correctness disposition is irrelevant to this slice.
        """
        rows = self.list_dataset_examples()
        result = []
        for r in rows:
            ag = r.get("axis_grades")
            if not ag:
                continue
            for axis in self._HUMAN_AXES:
                if ag.get(axis, {}).get("backed"):
                    result.append(r)
                    break
        return result

    def per_axis_agreement(self) -> dict:
        """Per-axis agreement: machine axis_proposals vs human axis_grades backing.

        For each human-judgeable axis, computes:
          agreement = fraction of rows where BOTH conditions hold:
            1. The human backed that axis (axis_grades[axis].backed == True) with a verdict.
            2. A machine axis_proposals entry exists for that axis with a verdict.
          AND the two verdicts match.

        INTEGRITY: purely informational — does NOT create gold, does NOT feed or
        weaken the correctness finetune gate (20/0.85), does NOT auto-grade.
        Requires BOTH a machine proposal AND human backing; rows missing either are
        excluded from that axis's count (graceful degradation).

        Returns per-axis {n_backed, n_with_proposal, n_agree, agreement (float|None)}.
        agreement is None when n_with_proposal == 0 (too thin to compute).
        """
        all_rows = self.list_dataset_examples()
        per_axis: dict[str, dict] = {}
        for axis in self._HUMAN_AXES:
            n_backed = 0       # rows where human backed this axis with a verdict
            n_with_proposal = 0  # subset that also have a machine proposal
            n_agree = 0        # subset where verdicts match
            for r in all_rows:
                ag = r.get("axis_grades") or {}
                ax = ag.get(axis, {})
                # Human must have backed this axis with a verdict
                if not (ax.get("backed") and ax.get("verdict") is not None):
                    continue
                n_backed += 1
                hv = ax["verdict"]
                # Machine proposal must also exist for this axis with a verdict
                ap = r.get("axis_proposals") or {}
                ap_entry = ap.get(axis)
                if ap_entry is None or ap_entry.get("verdict") is None:
                    continue
                n_with_proposal += 1
                mv = ap_entry["verdict"]
                if hv == mv:
                    n_agree += 1
            per_axis[axis] = {
                "n_backed": n_backed,
                "n_with_proposal": n_with_proposal,
                "n_agree": n_agree,
                "agreement": (n_agree / n_with_proposal) if n_with_proposal > 0 else None,
            }
        return {
            "per_axis": per_axis,
            "note": (
                "Informational only. Per-axis agreement (machine proposal vs human "
                "backing) does NOT gate anything — not gold, not the finetune gate. "
                "Requires BOTH a machine proposal AND human backing to count."
            ),
        }

    def human_axis_readiness(self) -> dict:
        """Informational report: count of human-axis-backed rows + per-axis agreement.

        Includes two agreement sub-reports:
          - legacy 'per_axis': fraction where reviewer_state matches axis verdict
            (backward-compat, compares overall reviewer state, not per-axis proposal).
          - 'per_axis_agreement': machine axis_proposals vs human axis_grades verdict
            (the C2 payoff — tells user how reliable the reviewer is per axis).

        This is additive/informational ONLY — does NOT gate any training.
        """
        rows = self.list_human_axis_backed_examples()
        n = len(rows)
        per_axis: dict[str, dict] = {}
        for axis in self._HUMAN_AXES:
            matches = 0
            total = 0
            for r in rows:
                ag = r.get("axis_grades") or {}
                ax = ag.get(axis, {})
                if ax.get("backed") and ax.get("verdict") is not None:
                    total += 1
                    # For human-axis agreement we compare axis verdict vs reviewer_state
                    # (loosely: pass→done, fail→not done; or exact string match).
                    rv = r.get("reviewer_state")
                    hv = ax.get("verdict")
                    if rv == hv:
                        matches += 1
            per_axis[axis] = {
                "n_backed": total,
                "agreement": (matches / total) if total > 0 else None,
            }
        # C2: per-axis agreement (machine proposal vs human backing)
        _paa = self.per_axis_agreement()
        return {
            "n_human_axis_backed": n,
            "per_axis": per_axis,
            "per_axis_agreement": _paa["per_axis"],
            "certified": False,
            "note": (
                "Informational only. Human-axis backing does NOT feed the "
                "correctness finetune gate. Only correctness gold (held_out=1, "
                "backed-pass/backed-fail or adjudicated) feeds that gate. "
                "per_axis_agreement (machine proposal vs human backing) is "
                "informational — does NOT gate anything."
            ),
        }

    def count_surfaced_ungraded(self) -> int:
        """Count of dataset_examples rows where audit_status='pending_audit'."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM dataset_examples WHERE audit_status='pending_audit'"
            ).fetchone()
        return row[0]

    def independence_stats(self, item_id) -> dict:
        """Distinct-method independence credit + weighted convergence over an item's rounds."""
        rounds = self.list_crosscheck_rounds(item_id)
        distinct = []
        for r in rounds:
            if r["method"] not in distinct:
                distinct.append(r["method"])
        machine_n = sum(1 for m in distinct if m in _MACHINE_ANCHORED_METHODS)
        # Use data-calibrated weights once any method has been calibrated; otherwise
        # fall back to the documented provisional defaults (unchanged behavior).
        stored = self.get_method_weights()
        if any(row["calibrated"] == 1 for row in stored.values()):
            weights_source = "calibrated"
            weighted = sum(
                (stored[m]["weight"] if m in stored else 0.0) for m in distinct)
        else:
            weights_source = "provisional"
            weighted = sum(_METHOD_WEIGHTS.get(m, 0.0) for m in distinct)
        return {
            "rounds": len(rounds),
            "distinct_methods": distinct,
            "independent_n": len(distinct),
            "machine_anchored_n": machine_n,
            "weighted_convergence": weighted,
            "weights_source": weights_source,
        }

    # --- session-state methods ---

    def set_session_state(self, project, goal=None, current_focus=None, next_action=None, status=None) -> None:
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM session_state WHERE project=?", (project,)).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO session_state (project, goal, current_focus, next_action, status, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (project, goal, current_focus, next_action, status or 'active', now),
                )
            else:
                updates = {"updated_at": now}
                if goal is not None:
                    updates["goal"] = goal
                if current_focus is not None:
                    updates["current_focus"] = current_focus
                if next_action is not None:
                    updates["next_action"] = next_action
                if status is not None:
                    updates["status"] = status
                set_clause = ", ".join(f"{k}=?" for k in updates)
                values = list(updates.values()) + [project]
                conn.execute(f"UPDATE session_state SET {set_clause} WHERE project=?", values)

    def get_session_state(self, project) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM session_state WHERE project=?", (project,)).fetchone()
        return dict(row) if row else None

    def add_plan_item(self, project, item) -> str:
        import uuid
        item_id = str(uuid.uuid4())
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO session_plan (id, project, item, done, created_at) VALUES (?, ?, ?, 0, ?)",
                (item_id, project, item, now),
            )
        return item_id

    def check_plan_item(self, project, item) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE session_plan SET done=1 WHERE project=? AND item=?",
                (project, item),
            )
        return cursor.rowcount

    def list_plan(self, project) -> list:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM session_plan WHERE project=? ORDER BY created_at ASC", (project,)
            ).fetchall()
        return [dict(r) for r in rows]

    def add_decision(self, project, text) -> str:
        import uuid
        dec_id = str(uuid.uuid4())
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO session_decision (id, project, text, created_at) VALUES (?, ?, ?, ?)",
                (dec_id, project, text, now),
            )
        return dec_id

    def list_decisions(self, project) -> list:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM session_decision WHERE project=? ORDER BY created_at ASC", (project,)
            ).fetchall()
        return [dict(r) for r in rows]

    def list_active_projects(self) -> list:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT project FROM session_state WHERE status='active' ORDER BY updated_at DESC"
            ).fetchall()
        return [r["project"] for r in rows]

    def list_dataset_examples(self, source=None, held_out=None,
                              graded_by=None, audit_status=None,
                              human_competence=None) -> list[dict]:
        conditions = []
        params = []
        if source is not None:
            conditions.append("source = ?")
            params.append(source)
        if held_out is not None:
            conditions.append("held_out = ?")
            params.append(int(held_out))
        if graded_by is not None:
            conditions.append("graded_by = ?")
            params.append(graded_by)
        if audit_status is not None:
            conditions.append("audit_status = ?")
            params.append(audit_status)
        if human_competence is not None:
            conditions.append("human_competence = ?")
            params.append(human_competence)
        q = "SELECT * FROM dataset_examples"
        if conditions:
            q += " WHERE " + " AND ".join(conditions)
        q += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            if d.get("axis_grades"):
                try:
                    d["axis_grades"] = json.loads(d["axis_grades"])
                except (json.JSONDecodeError, TypeError):
                    d["axis_grades"] = None
            else:
                d["axis_grades"] = None
            if d.get("axis_proposals"):
                try:
                    d["axis_proposals"] = json.loads(d["axis_proposals"])
                except (json.JSONDecodeError, TypeError):
                    d["axis_proposals"] = None
            else:
                d["axis_proposals"] = None
            result.append(d)
        return result

    def reward_rows(self, source=None) -> list[dict]:
        """Reward-model export tuples (Phase C) — RAW measured signals only.

        One dict per dataset_example (optionally filtered by source). Ships the provenance
        tier + the raw independence signals; NEVER a composite/normalized reward scalar
        (downstream training chooses the weighting). graded/adjudicated are certified=true;
        corroborated is a SEPARATE tier with certified=false and its independence evidence
        joined via the row's crosscheck_item.
        """
        weight_source = self.weights_source()
        out = []
        for ex in self.list_dataset_examples(source=source):
            provenance = ex.get("provenance")
            crosscheck_item = ex.get("crosscheck_item")
            independent_n = None
            weighted_convergence = None
            machine_anchored_rounds = None
            if crosscheck_item:
                st = self.independence_stats(crosscheck_item)
                independent_n = st["independent_n"]
                weighted_convergence = st["weighted_convergence"]
                machine_anchored_rounds = sum(
                    1 for r in self.list_crosscheck_rounds(crosscheck_item)
                    if r["machine_anchored"])
            out.append({
                "id": ex.get("id"),
                "task_context": ex.get("task_context"),
                "artifact": ex.get("artifact"),
                "label": ex.get("human_label"),
                "verdict": ex.get("reviewer_state"),
                "provenance": provenance,
                "certified": provenance in ("graded", "adjudicated"),
                "independent_n": independent_n,
                "weighted_convergence": weighted_convergence,
                "machine_anchored_rounds": machine_anchored_rounds,
                "weight_source": weight_source,
            })
        return out

    def set_agreement(self, agreement: float, n_gold: int) -> None:
        """UPSERT the singleton calibration row (id=1).

        On update, carry the existing agreement into prev_agreement first.
        """
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute("SELECT agreement FROM calibration WHERE id=1").fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO calibration (id, agreement, n_gold, prev_agreement, updated_at)"
                    " VALUES (1, ?, ?, NULL, ?)",
                    (agreement, n_gold, now),
                )
            else:
                prev = existing["agreement"]
                conn.execute(
                    "UPDATE calibration SET agreement=?, n_gold=?, prev_agreement=?, updated_at=?"
                    " WHERE id=1",
                    (agreement, n_gold, prev, now),
                )

    def get_agreement(self) -> dict | None:
        """Return the calibration singleton as a dict or None if not yet set."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM calibration WHERE id=1").fetchone()
        if row is None:
            return None
        return {
            "agreement": row["agreement"],
            "n_gold": row["n_gold"],
            "prev_agreement": row["prev_agreement"],
            "updated_at": row["updated_at"],
        }

    def add_crosscheck(self, id, task_context, artifact, reviewer_verdict, critic_verdict,
                       agree, divergence_note=None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO crosscheck (id, task_context, artifact, reviewer_verdict, critic_verdict,"
                " agree, divergence_note, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (id, task_context, artifact, reviewer_verdict, critic_verdict,
                 int(agree), divergence_note, time.time()),
            )

    def get_crosscheck(self, id: str) -> dict | None:
        """Return a single crosscheck row by id, or None if not found."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM crosscheck WHERE id=?", (id,)).fetchone()
        return dict(row) if row else None

    def adjudicate_crosscheck(self, id: str, outcome: str, lesson: str | None = None) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE crosscheck SET outcome=?, lesson=? WHERE id=?",
                (outcome, lesson, id),
            )
            return cur.rowcount

    def mark_crosscheck_distilled(self, id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE crosscheck SET distilled_at=? WHERE id=?",
                (time.time(), id),
            )
            return cur.rowcount

    def list_crosscheck(self, disagreements_only=False,
                        unadjudicated_only=False, outcome=None,
                        not_distilled=False) -> list[dict]:
        conditions = []
        params: list = []
        if disagreements_only:
            conditions.append("agree=0")
        if unadjudicated_only:
            conditions.append("outcome IS NULL")
        if outcome is not None:
            conditions.append("outcome=?")
            params.append(outcome)
        if not_distilled:
            conditions.append("distilled_at IS NULL")
        q = "SELECT * FROM crosscheck"
        if conditions:
            q += " WHERE " + " AND ".join(conditions)
        q += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def add_snapshot(self, id: str, agreement, n_gold, audit_rate, critic_precision,
                     critic_value_rate, principles_count, jobs_passed, jobs_total,
                     median_iters_to_done, memory_count=None,
                     active_grade_fraction=None, selfplay_blindspots=None,
                     calibration_ece=None, calibration_method=None,
                     policy_lift=None) -> None:
        """Insert a metric snapshot row stamped with the current time."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO metric_snapshots "
                "(id, created_at, agreement, n_gold, audit_rate, critic_precision, "
                "critic_value_rate, principles_count, jobs_passed, jobs_total, median_iters_to_done, "
                "memory_count, active_grade_fraction, selfplay_blindspots, "
                "calibration_ece, calibration_method, policy_lift) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (id, time.time(), agreement, n_gold, audit_rate, critic_precision,
                 critic_value_rate, principles_count, jobs_passed, jobs_total, median_iters_to_done,
                 memory_count, active_grade_fraction, selfplay_blindspots,
                 calibration_ece, calibration_method, policy_lift),
            )

    def list_snapshots(self, limit=None) -> list[dict]:
        """Return metric snapshots ordered by created_at ASC. If limit is given, return last N."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM metric_snapshots ORDER BY created_at ASC"
            ).fetchall()
        result = [dict(r) for r in rows]
        if limit is not None:
            result = result[-limit:]
        return result

    # --- memory_notes methods ---

    def add_memory(self, project: str, kind: str, title: str, content: str,
                   source: str | None = None) -> tuple[dict, bool]:
        """Insert a memory note, deduplicating on (project, kind, title) for active notes.

        Returns (row_dict, created) where created=True if a new row was inserted,
        False if an existing active row with the same (project, kind, title) was found.
        """
        import uuid
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM memory_notes WHERE project=? AND kind=? AND title=? AND status='active'",
                (project, kind, title),
            ).fetchone()
            if existing is not None:
                return dict(existing), False
            note_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO memory_notes (id, project, kind, title, content, source, status, used_count, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'active', 0, ?)",
                (note_id, project, kind, title, content, source, now),
            )
            row = conn.execute("SELECT * FROM memory_notes WHERE id=?", (note_id,)).fetchone()
            return dict(row), True

    def list_memory(self, project: str, kind: str | None = None,
                    query: str | None = None, limit: int | None = None,
                    include_retired: bool = False) -> list[dict]:
        """Return memory notes for a project, ranked by query relevance then recency.

        - Filters: project (strict), status='active' (unless include_retired), optional kind.
        - Ranking: if query given, keyword-overlap (lowercased token set) of query against
          (title+content) DESC, then created_at DESC. With no query, rank by created_at DESC.
        - Capped to limit if given.
        """
        conditions = ["project=?"]
        params: list = [project]
        if not include_retired:
            conditions.append("status='active'")
        if kind is not None:
            conditions.append("kind=?")
            params.append(kind)
        q = "SELECT * FROM memory_notes WHERE " + " AND ".join(conditions) + " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        notes = [dict(r) for r in rows]

        if query:
            query_tokens = set(query.lower().split())

            def _score(note: dict) -> int:
                text = ((note.get("title") or "") + " " + (note.get("content") or "")).lower()
                note_tokens = set(text.split())
                return len(query_tokens & note_tokens)

            notes.sort(key=lambda n: (_score(n), n["created_at"]), reverse=True)

        if limit is not None:
            notes = notes[:limit]
        return notes

    def list_memory_vector(self, project: str, query: str,
                           kind: str | None = None, limit: int | None = None,
                           include_retired: bool = False,
                           encoder=None) -> list[dict]:
        """Rank memory notes by embedding cosine to *query* (semantic mode).

        Falls back to keyword ranking (``list_memory``) when the [ml] extra
        is unavailable AND no *encoder* is injected.

        Returns the same list[dict] as list_memory but adds a ``mode`` field
        (``'vector'`` or ``'keyword'``) to every note.
        """
        from .embed import ml_available, embed, cosine as _cosine, EMBED_MODEL

        use_vector = encoder is not None or ml_available()
        if not use_vector:
            notes = self.list_memory(project, kind=kind, query=query,
                                     limit=limit, include_retired=include_retired)
            for n in notes:
                n["mode"] = "keyword"
            return notes

        # Fetch all candidate notes (no limit yet — rank first).
        notes = self.list_memory(project, kind=kind,
                                 limit=None, include_retired=include_retired)
        if not notes:
            return []

        model_id = EMBED_MODEL if encoder is None else "injected"

        # Embed query (with cache when a real DB-backed encoder is available).
        q_vecs = embed([query], encoder=encoder)
        if not q_vecs:
            # Embed failed; degrade to keyword.
            notes = self.list_memory(project, kind=kind, query=query,
                                     limit=limit, include_retired=include_retired)
            for n in notes:
                n["mode"] = "keyword"
            return notes
        q_vec = q_vecs[0]

        # Score each note.
        for note in notes:
            note_id = note["id"]
            cached = self.get_cached_embedding("memory_note", note_id, model_id)
            if cached is not None:
                note_vec = cached
            else:
                text = (note.get("title") or "") + " " + (note.get("content") or "")
                vecs = embed([text], encoder=encoder)
                note_vec = vecs[0] if vecs else []
                if note_vec:
                    self.cache_embedding("memory_note", note_id, model_id, note_vec)
            note["_vec_score"] = _cosine(q_vec, note_vec) if note_vec else 0.0
            note["mode"] = "vector"

        notes.sort(key=lambda n: n["_vec_score"], reverse=True)
        for note in notes:
            note.pop("_vec_score", None)

        if limit is not None:
            notes = notes[:limit]
        return notes

    def retire_memory(self, note_id: str) -> bool:
        """Set a memory note's status to 'retired'. Returns True if found, False otherwise."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE memory_notes SET status='retired' WHERE id=?", (note_id,)
            )
            return cur.rowcount > 0

    def bump_memory_used(self, note_id: str) -> None:
        """Increment used_count by 1 for the given memory note."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE memory_notes SET used_count = used_count + 1 WHERE id=?", (note_id,)
            )

    def count_memory(self, project: str | None = None) -> int:
        """Return number of active memory_notes. If project is None, counts all projects."""
        if project is None:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) c FROM memory_notes WHERE status='active'"
                ).fetchone()
        else:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) c FROM memory_notes WHERE status='active' AND project=?",
                    (project,),
                ).fetchone()
        return row["c"]

    # --- program_state methods ---

    _PROGRAM_JSON_COLS = ("open_questions", "findings", "threads", "iteration_history")

    def _parse_program_row(self, row) -> dict:
        d = dict(row)
        for col in self._PROGRAM_JSON_COLS:
            raw = d.get(col)
            if raw is None:
                d[col] = []
            else:
                try:
                    d[col] = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    d[col] = []
        return d

    def create_program(self, program_id, question=None, field=None,
                       budget_max_wall_seconds=None, budget_max_subquestions=None,
                       budget_max_depth=None, kind="research", program_branch=None) -> None:
        now = time.time()
        empty = json.dumps([])
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO program_state "
                "(program_id, question, field, open_questions, findings, threads, iteration_history, "
                "status, budget_max_wall_seconds, budget_max_subquestions, budget_max_depth, "
                "spent_subquestions, created_at, updated_at, kind, program_branch) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?)",
                (program_id, question, field, empty, empty, empty, empty,
                 'active', budget_max_wall_seconds, budget_max_subquestions, budget_max_depth,
                 now, now, kind, program_branch),
            )

    def get_program(self, program_id) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM program_state WHERE program_id=?", (program_id,)).fetchone()
        if row is None:
            return None
        return self._parse_program_row(row)

    def update_program(self, program_id, **fields) -> None:
        now = time.time()
        col_map = {}
        for k, v in fields.items():
            if k in self._PROGRAM_JSON_COLS:
                col_map[k] = json.dumps(v) if isinstance(v, list) else v
            else:
                col_map[k] = v
        col_map["updated_at"] = now
        set_clause = ", ".join(f"{k}=?" for k in col_map)
        values = list(col_map.values()) + [program_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE program_state SET {set_clause} WHERE program_id=?", values)

    def list_programs(self, status=None, kind=None) -> list[dict]:
        conditions = []
        params: list = []
        if status is not None:
            conditions.append("status=?")
            params.append(status)
        if kind is not None:
            conditions.append("kind=?")
            params.append(kind)
        q = "SELECT * FROM program_state"
        if conditions:
            q += " WHERE " + " AND ".join(conditions)
        q += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        return [self._parse_program_row(r) for r in rows]

    def bump_program_spent(self, program_id, n=1) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE program_state SET spent_subquestions = spent_subquestions + ?, updated_at=? WHERE program_id=?",
                (n, time.time(), program_id),
            )

    def bump_escalation_count(self, job_id) -> int:
        """Increment escalation_count for a job and return the new value."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET escalation_count = escalation_count + 1, updated_at=? WHERE job_id=?",
                (time.time(), job_id),
            )
            row = conn.execute(
                "SELECT escalation_count FROM jobs WHERE job_id=?", (job_id,)
            ).fetchone()
        if row is None:
            raise KeyError(job_id)
        return row[0]

    # --- data_requests methods ---

    def add_data_request(self, id: str, job_id: str, program_id: str | None,
                         source: str, query: str, reason: str) -> None:
        """Record a data request from a paused research job."""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO data_requests (id, job_id, program_id, source, query, reason, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                (id, job_id, program_id, source, query, reason, now),
            )

    def list_data_requests(self, status: str | None = None,
                           program_id: str | None = None) -> list[dict]:
        """List data requests, optionally filtered by status and/or program_id."""
        clauses = []
        params: list = []
        if status is not None:
            clauses.append("status=?")
            params.append(status)
        if program_id is not None:
            clauses.append("program_id=?")
            params.append(program_id)
        q = "SELECT * FROM data_requests"
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def resolve_data_request(self, id: str) -> bool:
        """Mark a data request as resolved. Returns True if found, False if not."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE data_requests SET status='resolved' WHERE id=?",
                (id,),
            )
            return cursor.rowcount > 0

    # --- eval set methods (v20) ---

    _SYNTHETIC_SOURCES = frozenset({"contrast_probe", "practice_batch"})

    def freeze_eval_set(self, version: str, note: str | None = None) -> dict:
        """Snapshot the current gold into an immutable versioned eval set.

        Only rows that are gold-quality are included:
          held_out=1 AND graded_by='human' AND human_competence='backed'
          AND source NOT IN ('contrast_probe', 'practice_batch')

        Re-using an existing version raises ValueError (immutable).
        Returns {version, n}.
        """
        import uuid as _uuid
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT version FROM eval_sets WHERE version=?", (version,)
            ).fetchone()
            if existing is not None:
                raise ValueError(f"eval_set version {version!r} already exists (immutable)")

            # Fetch qualifying gold rows
            rows = conn.execute(
                "SELECT id, task_context, artifact, human_label, human_competence "
                "FROM dataset_examples "
                "WHERE held_out=1 AND graded_by='human' AND human_competence='backed' "
                "  AND source NOT IN ('contrast_probe','practice_batch')",
            ).fetchall()

            n = len(rows)
            for row in rows:
                item_id = str(_uuid.uuid4())
                conn.execute(
                    "INSERT INTO eval_items "
                    "(id, eval_version, task_context, artifact, human_label, human_competence, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (item_id, version, row["task_context"], row["artifact"],
                     row["human_label"], row["human_competence"], now),
                )
            conn.execute(
                "INSERT INTO eval_sets (version, created_at, n, note) VALUES (?,?,?,?)",
                (version, now, n, note),
            )
        return {"version": version, "n": n}

    def get_eval_set(self, version: str) -> dict | None:
        """Return the eval_sets row for version, or None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM eval_sets WHERE version=?", (version,)
            ).fetchone()
        return dict(row) if row else None

    def list_eval_sets(self) -> list[dict]:
        """Return all eval_sets rows ordered by created_at ASC."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_sets ORDER BY created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def list_eval_items(self, version: str) -> list[dict]:
        """Return all eval_items for the given eval_version, ordered by id ASC."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_items WHERE eval_version=? ORDER BY id ASC",
                (version,),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- eval run methods (v21) ---

    def add_eval_run(self, id: str, eval_version: str, label: str,
                     agreement: float, ece: float, brier: float, n: int) -> None:
        """Insert an eval_runs row recording a scored eval run."""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO eval_runs (id, eval_version, label, agreement, ece, brier, n, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (id, eval_version, label, agreement, ece, brier, n, now),
            )

    def list_eval_runs(self, eval_version: str | None = None,
                       label: str | None = None) -> list[dict]:
        """Return eval_runs rows, optionally filtered by eval_version and/or label."""
        clauses = []
        params: list = []
        if eval_version is not None:
            clauses.append("eval_version=?")
            params.append(eval_version)
        if label is not None:
            clauses.append("label=?")
            params.append(label)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM eval_runs{where} ORDER BY created_at ASC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def get_latest_eval_run(self, eval_version: str, label: str) -> dict | None:
        """Return the most-recently created eval_runs row for (eval_version, label), or None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM eval_runs WHERE eval_version=? AND label=? "
                "ORDER BY created_at DESC LIMIT 1",
                (eval_version, label),
            ).fetchone()
        return dict(row) if row else None
    # --- verification_catch_snapshot methods ---

    def add_catch_snapshot(self, id: str, corpus_id, true_catch_rate, false_positive_rate,
                           n_seeded: int, n_correct: int) -> None:
        """Insert a verification catch-rate snapshot row."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO verification_catch_snapshot "
                "(id, corpus_id, true_catch_rate, false_positive_rate, n_seeded, n_correct, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (id, corpus_id, true_catch_rate, false_positive_rate,
                 int(n_seeded), int(n_correct), time.time()),
            )

    def list_catch_snapshots(self, corpus_id=None, limit=None) -> list[dict]:
        """Return catch snapshots ordered by created_at ASC. If limit given, return last N."""
        with self._connect() as conn:
            if corpus_id is not None:
                rows = conn.execute(
                    "SELECT * FROM verification_catch_snapshot WHERE corpus_id=? ORDER BY created_at ASC",
                    (corpus_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM verification_catch_snapshot ORDER BY created_at ASC"
                ).fetchall()
        result = [dict(r) for r in rows]
        if limit is not None:
            result = result[-limit:]
        return result

    def weights_source(self) -> str:
        """Return 'calibrated' if any method_weights row has calibrated==1, else 'provisional'."""
        weights = self.get_method_weights()
        if any(row.get("calibrated") == 1 for row in weights.values()):
            return "calibrated"
        return "provisional"

    def set_confidence_calibration(self, method: str, params: str,
                                   ece_before: float, ece_after: float,
                                   n: int) -> None:
        """UPSERT the singleton confidence_calibration row (id=1)."""
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM confidence_calibration WHERE id=1"
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO confidence_calibration "
                    "(id, method, params, ece_before, ece_after, n, fit_at) "
                    "VALUES (1, ?, ?, ?, ?, ?, ?)",
                    (method, params, ece_before, ece_after, n, now),
                )
            else:
                conn.execute(
                    "UPDATE confidence_calibration "
                    "SET method=?, params=?, ece_before=?, ece_after=?, n=?, fit_at=? "
                    "WHERE id=1",
                    (method, params, ece_before, ece_after, n, now),
                )

    def get_confidence_calibration(self) -> dict | None:
        """Return the confidence_calibration singleton as a dict, or None if not set."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM confidence_calibration WHERE id=1"
            ).fetchone()
        if row is None:
            return None
        return {
            "method": row["method"],
            "params": json.loads(row["params"]) if row["params"] else None,
            "ece_before": row["ece_before"],
            "ece_after": row["ece_after"],
            "n": row["n"],
            "fit_at": row["fit_at"],
        }

    # --- decision_log methods ---

    def add_decision_log(self, id: str, job_id, n, decision_point: str,
                         context: dict, action: str) -> dict:
        """Insert a decision_log row with reward/outcome null initially.

        Returns the inserted row as a dict (context is parsed back to dict).
        """
        now = time.time()
        context_json = json.dumps(context) if context is not None else "{}"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO decision_log "
                "(id, job_id, n, decision_point, context, action, outcome, reward, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?)",
                (id, job_id, n, decision_point, context_json, action, now),
            )
            row = conn.execute(
                "SELECT * FROM decision_log WHERE id=?", (id,)
            ).fetchone()
        d = dict(row)
        d["context"] = json.loads(d["context"]) if d.get("context") else {}
        return d

    def set_decision_log_outcome(self, id: str, outcome: str, reward: float) -> None:
        """Backfill outcome and reward on an existing decision_log row."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE decision_log SET outcome=?, reward=? WHERE id=?",
                (outcome, reward, id),
            )

    def list_decision_log(self, decision_point=None, job_id=None) -> list[dict]:
        """Return decision_log rows, optionally filtered by decision_point and/or job_id."""
        conditions = []
        params: list = []
        if decision_point is not None:
            conditions.append("decision_point=?")
            params.append(decision_point)
        if job_id is not None:
            conditions.append("job_id=?")
            params.append(job_id)
        q = "SELECT * FROM decision_log"
        if conditions:
            q += " WHERE " + " AND ".join(conditions)
        q += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["context"] = json.loads(d["context"]) if d.get("context") else {}
            out.append(d)
        return out

    # --- policy_value methods ---

    def upsert_policy_value(self, decision_point: str, action: str,
                            mean_reward: float, n: int) -> None:
        """Insert or replace a policy_value row."""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO policy_value "
                "(decision_point, action, mean_reward, n, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (decision_point, action, mean_reward, n, now),
            )

    def list_policy_values(self, decision_point=None) -> list[dict]:
        """Return policy_value rows, optionally filtered by decision_point."""
        if decision_point is not None:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM policy_value WHERE decision_point=? ORDER BY mean_reward DESC",
                    (decision_point,),
                ).fetchall()
        else:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM policy_value ORDER BY decision_point ASC, mean_reward DESC"
                ).fetchall()
        return [dict(r) for r in rows]

    def compute_policy_lift(self) -> float | None:
        """Compute policy_lift = (mean reward of best-policy actions) - (mean reward of all actions).

        For each decision_point that has policy data, find the best action's mean_reward.
        Compare against the overall mean reward across all decision_log rows with a reward.
        Returns None if no policy data exists or no rewards exist.
        """
        with self._connect() as conn:
            # All policy values
            pv_rows = conn.execute(
                "SELECT decision_point, action, mean_reward FROM policy_value"
            ).fetchall()
            # All decision_log rows with a reward
            dl_rows = conn.execute(
                "SELECT reward FROM decision_log WHERE reward IS NOT NULL"
            ).fetchall()

        if not pv_rows:
            return None
        if not dl_rows:
            return None

        # Overall mean across all decision_log rows
        all_rewards = [r[0] for r in dl_rows]
        overall_mean = sum(all_rewards) / len(all_rewards)

        # For each decision_point, find the best (highest mean_reward) action
        best_by_dp: dict[str, float] = {}
        for r in pv_rows:
            dp = r[0]
            mr = r[2]
            if dp not in best_by_dp or mr > best_by_dp[dp]:
                best_by_dp[dp] = mr

        if not best_by_dp:
            return None

        policy_mean = sum(best_by_dp.values()) / len(best_by_dp)
        return policy_mean - overall_mean

    # ── maintenance_state ─────────────────────────────────────────────────────

    def count_decision_outcomes(self) -> int:
        """Return the count of decision_log rows that have a non-null reward (backfilled outcomes)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM decision_log WHERE reward IS NOT NULL"
            ).fetchone()
        return row[0] if row else 0

    def get_maintenance_state(self) -> dict:
        """Return the maintenance_state singleton as a dict.

        Returns defaults (last_policy_refit_at=None, last_outcome_count=0) if not set.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM maintenance_state WHERE id=1"
            ).fetchone()
        if row is None:
            return {
                "last_policy_refit_at": None,
                "last_outcome_count": 0,
            }
        return {
            "last_policy_refit_at": row["last_policy_refit_at"],
            "last_outcome_count": row["last_outcome_count"],
        }

    def set_maintenance_state(self, last_policy_refit_at, last_outcome_count: int) -> None:
        """UPSERT the maintenance_state singleton (id=1)."""
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM maintenance_state WHERE id=1"
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO maintenance_state "
                    "(id, last_policy_refit_at, last_outcome_count, updated_at) "
                    "VALUES (1, ?, ?, ?)",
                    (last_policy_refit_at, last_outcome_count, now),
                )
            else:
                conn.execute(
                    "UPDATE maintenance_state "
                    "SET last_policy_refit_at=?, last_outcome_count=?, updated_at=? "
                    "WHERE id=1",
                    (last_policy_refit_at, last_outcome_count, now),
                )

    # ── embedding_cache ───────────────────────────────────────────────────────

    def cache_embedding(self, source: str, source_id: str, model_id: str,
                        vector: list) -> None:
        """Store a vector (list[float]) for (source, source_id, model_id).

        The vector is JSON-serialised so it can be stored in TEXT column.
        Upsert semantics: if the row already exists it is replaced.
        """
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO embedding_cache"
                " (source, source_id, model_id, vector, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (source, source_id, model_id, json.dumps(vector), time.time()),
            )

    def get_cached_embedding(self, source: str, source_id: str,
                             model_id: str) -> list | None:
        """Return cached vector as list[float], or None on miss."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT vector FROM embedding_cache"
                " WHERE source=? AND source_id=? AND model_id=?",
                (source, source_id, model_id),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row[0])

    def list_cached_embeddings(self, source: str,
                               model_id: str) -> list[tuple]:
        """Return [(source_id, vector)] for all rows matching (source, model_id).

        vector is returned as a list[float] (deserialized from JSON).
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT source_id, vector FROM embedding_cache"
                " WHERE source=? AND model_id=? ORDER BY created_at ASC",
                (source, model_id),
            ).fetchall()
        return [(r[0], json.loads(r[1])) for r in rows]

    def count_cached_embeddings(self) -> int:
        """Return total number of cached embedding rows."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM embedding_cache"
            ).fetchone()
        return row[0]

    # --- reward_model methods (migration 38) ---

    def add_reward_model(self, id: str, model_blob: bytes, n: int,
                         feature_dim: int, train_accuracy: float,
                         status: str = "trained") -> None:
        """Insert a new reward_model row.

        Args:
            id:            Unique identifier for this model version.
            model_blob:    Pickled sklearn model bytes.
            n:             Number of training examples.
            feature_dim:   Dimensionality of the feature vector.
            train_accuracy: Fraction correct on training data.
            status:        One of 'trained', 'promoted', 'rejected'.
        """
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO reward_model"
                " (id, model_blob, n, feature_dim, train_accuracy, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id, model_blob, n, feature_dim, train_accuracy, status, time.time()),
            )

    def get_active_reward_model(self) -> dict | None:
        """Return the most-recently created reward_model with status='promoted', or None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reward_model WHERE status='promoted'"
                " ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def list_reward_models(self) -> list[dict]:
        """Return all reward_model rows ordered by created_at DESC."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reward_model ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_reward_model(self, model_id: str) -> dict | None:
        """Return a reward_model row by id, or None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reward_model WHERE id=?", (model_id,)
            ).fetchone()
        return dict(row) if row else None

    def set_reward_model_status(self, model_id: str, status: str) -> None:
        """Update the status of a reward_model row.

        Args:
            model_id: The model's unique identifier.
            status:   New status ('promoted', 'rejected', 'archived', 'trained').
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE reward_model SET status=? WHERE id=?",
                (status, model_id),
            )

    def set_reward_model_eval(self, model_id: str, agreement: float,
                              ece: float, brier: float, n: int) -> None:
        """Store evaluation metrics on an existing reward_model row.

        Args:
            model_id:  The model's unique identifier.
            agreement: Fraction of held-out examples predicted correctly.
            ece:       Expected calibration error on the held-out set.
            brier:     Brier score on the held-out set.
            n:         Number of held-out examples evaluated.
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE reward_model"
                " SET eval_agreement=?, eval_ece=?, eval_brier=?, eval_n=?"
                " WHERE id=?",
                (agreement, ece, brier, n, model_id),
            )

    def demote_promoted_reward_models(self, except_id: str) -> None:
        """Set all currently-promoted reward_model rows to 'archived', except the given id.

        Called just before a new model is promoted, to ensure only one
        model is active (status='promoted') at a time.
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE reward_model SET status='archived'"
                " WHERE status='promoted' AND id != ?",
                (except_id,),
            )

    # --- activity log methods (watcher foundation, home-level) ---

    def add_activity_event(self, id, ts, project, session_id, event_type,
                           task_type=None, content=None, summary=None,
                           outcome=None, duration_s=None, meta=None) -> None:
        """Insert one activity event into activity_events.

        meta should be a JSON-serialisable dict or None; it is stored as TEXT.
        """
        meta_json = json.dumps(meta) if meta is not None else None
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO activity_events"
                " (id, ts, project, session_id, event_type, task_type,"
                "  content, summary, outcome, duration_s, meta)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (id, ts, project, session_id, event_type, task_type,
                 content, summary, outcome, duration_s, meta_json),
            )

    def list_activity_events(self, event_type=None, project=None,
                             since=None, limit=None) -> list[dict]:
        """Return activity_events ordered by ts ASC.

        Args:
            event_type: filter to this event_type (exact match).
            project:    filter to this project (exact match).
            since:      lower-bound on ts (exclusive — ts > since).
            limit:      maximum number of rows to return.
        """
        conditions = []
        params: list = []
        if event_type is not None:
            conditions.append("event_type=?")
            params.append(event_type)
        if project is not None:
            conditions.append("project=?")
            params.append(project)
        if since is not None:
            conditions.append("ts>?")
            params.append(since)
        q = "SELECT * FROM activity_events"
        if conditions:
            q += " WHERE " + " AND ".join(conditions)
        q += " ORDER BY ts ASC"
        if limit is not None:
            q += f" LIMIT {int(limit)}"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("meta"):
                try:
                    d["meta"] = json.loads(d["meta"])
                except (ValueError, TypeError):
                    pass
            out.append(d)
        return out

    def get_capture_level(self) -> str:
        """Return the current capture_level. Defaults to 'metadata' when UNSET.

        Changed from 'rich' on 2026-07-30, before this plugin was handed to colleagues. An unset value
        means nobody chose, and defaulting an unchosen value to the MAXIMUM capture tier is capture
        without consent — the Stop hook writes on every turn end from the moment of install, opt-out
        only, and nothing tells the user it is happening.

        'metadata' keeps what the tool needs to be useful (which project, which session, when) and drops
        the content. A user who wants the rich tier can still ask for it:
        `cub activity-config --set-level rich`. Explicitly stored values of any tier are honoured
        unchanged — this only governs the case where no choice was ever made.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT capture_level FROM activity_config WHERE id=1"
            ).fetchone()
        if row is None:
            return "metadata"
        return row["capture_level"] or "metadata"

    def set_capture_level(self, level: str) -> None:
        """UPSERT the singleton activity_config row.

        Args:
            level: must be one of 'off', 'metadata', 'rich'.

        Raises:
            ValueError: if level is not a permitted value.
        """
        if level not in ("off", "metadata", "rich"):
            raise ValueError(f"capture_level must be off|metadata|rich, got: {level!r}")
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM activity_config WHERE id=1"
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO activity_config (id, capture_level, updated_at)"
                    " VALUES (1, ?, ?)",
                    (level, now),
                )
            else:
                conn.execute(
                    "UPDATE activity_config SET capture_level=?, updated_at=? WHERE id=1",
                    (level, now),
                )

    # --- learned_patterns methods (watcher O3) ---

    def upsert_learned_pattern(self, id: str, kind: str, key: str,
                               value: str, support: int, confidence: float) -> None:
        """Insert or replace a learned pattern row.

        Args:
            id:         Unique row ID (kind + key works as a stable composite).
            kind:       Pattern kind: temporal | sequential | velocity | theme.
            key:        The pattern key (e.g. "Mon/morning/research", "coding->review").
            value:      JSON-encoded pattern detail.
            support:    Observation count backing this pattern.
            confidence: Frequency / confidence in [0, 1].
        """
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO learned_patterns"
                " (id, kind, key, value, support, confidence, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id, kind, key, value, support, confidence, now),
            )

    def list_learned_patterns(self, kind: str | None = None) -> list[dict]:
        """Return learned_patterns rows ordered by support DESC.

        Args:
            kind: optional filter — one of temporal|sequential|velocity|theme.
        """
        if kind is not None:
            q = "SELECT * FROM learned_patterns WHERE kind=? ORDER BY support DESC"
            params: list = [kind]
        else:
            q = "SELECT * FROM learned_patterns ORDER BY support DESC"
            params = []
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("value"):
                try:
                    d["value"] = json.loads(d["value"])
                except (ValueError, TypeError):
                    pass
            out.append(d)
        return out
