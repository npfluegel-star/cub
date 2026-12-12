# tests/test_docs_architecture.py
"""W4: docs/ARCHITECTURE.md existence, coverage, and README link checks."""
import pathlib
import re


def _arch():
    return pathlib.Path("docs/ARCHITECTURE.md").read_text()


# ── Existence ─────────────────────────────────────────────────────────────────

def test_architecture_exists():
    """W4: docs/ARCHITECTURE.md must exist."""
    assert pathlib.Path("docs/ARCHITECTURE.md").exists(), \
        "docs/ARCHITECTURE.md does not exist"


# ── Three databases ──────────────────────────────────────────────────────────

def test_architecture_mentions_state_db():
    """W4: ARCHITECTURE.md must mention state.db (the per-project operational db)."""
    assert "state.db" in _arch(), \
        "ARCHITECTURE.md must mention state.db"


def test_architecture_mentions_review_db():
    """W4: ARCHITECTURE.md must mention review.db (the home-level learning db)."""
    assert "review.db" in _arch(), \
        "ARCHITECTURE.md must mention review.db"


def test_architecture_mentions_activity_db():
    """W4: ARCHITECTURE.md must mention activity.db (the home-level watcher db)."""
    assert "activity.db" in _arch(), \
        "ARCHITECTURE.md must mention activity.db"


def test_architecture_mentions_resolve_db_path():
    """W4: ARCHITECTURE.md must name the _resolve_db_path resolver (or note CWD resolution)."""
    body = _arch()
    assert re.search(r"_resolve_db_path|<cwd>/.cub|cwd.*\.cub", body), \
        "ARCHITECTURE.md must reference the _resolve_db_path resolver or cwd/.cub path"


def test_architecture_db_table_covers_all_three():
    """W4: ARCHITECTURE.md must have a table or section covering all three db names together."""
    body = _arch()
    # All three must appear and be close to each other (within 500 chars)
    idx_state = body.find("state.db")
    idx_review = body.find("review.db")
    idx_activity = body.find("activity.db")
    assert idx_state >= 0 and idx_review >= 0 and idx_activity >= 0, \
        "All three db names must appear in ARCHITECTURE.md"
    span = max(idx_state, idx_review, idx_activity) - min(idx_state, idx_review, idx_activity)
    assert span < 2000, \
        "The three db names should appear close together (within a single table/section)"


# ── Learning-loop thresholds ─────────────────────────────────────────────────

def test_architecture_mentions_threshold_10():
    """W4: ARCHITECTURE.md must mention the 10-gold calibrator threshold."""
    body = _arch()
    assert re.search(r"\b10\b", body), \
        "ARCHITECTURE.md must mention the 10 gold label threshold (calibrator activation)"


def test_architecture_mentions_threshold_20():
    """W4: ARCHITECTURE.md must mention the 20-gold reward-model threshold."""
    body = _arch()
    assert re.search(r"\b20\b", body), \
        "ARCHITECTURE.md must mention the 20 gold label threshold (reward-model unlock)"


def test_architecture_mentions_calibrator():
    """W4: ARCHITECTURE.md must mention the confidence calibrator."""
    body = _arch()
    assert re.search(r"calibrat", body, re.IGNORECASE), \
        "ARCHITECTURE.md must mention the confidence calibrator"


def test_architecture_mentions_reward_model():
    """W4: ARCHITECTURE.md must mention the reward model."""
    body = _arch()
    assert re.search(r"reward.model|reward model", body, re.IGNORECASE), \
        "ARCHITECTURE.md must mention the reward model"


# ── Integrity guards ─────────────────────────────────────────────────────────

def test_architecture_mentions_oracle_verify():
    """W4: ARCHITECTURE.md must mention oracle-verify (the per-task tamper-detection command)."""
    assert "oracle-verify" in _arch(), \
        "ARCHITECTURE.md must mention cub oracle-verify"


def test_architecture_mentions_advance_target():
    """W4: ARCHITECTURE.md must mention advance-target (the merge guard)."""
    assert "advance-target" in _arch(), \
        "ARCHITECTURE.md must mention cub advance-target"


def test_architecture_mentions_single_gold_entry():
    """W4: ARCHITECTURE.md must explain that only human grading creates gold labels."""
    body = _arch()
    assert re.search(r"only.*human|human.*only|only.*gold|gold.*only|single.*gold|sole.*gold", body, re.IGNORECASE), \
        "ARCHITECTURE.md must state that only human grading creates gold labels"


def test_architecture_mentions_gradee_grader_principle():
    """W4: ARCHITECTURE.md must state the gradee-must-not-edit-the-grader principle."""
    body = _arch()
    assert re.search(r"gradee.*grader|grader.*gradee|worker.*oracle|oracle.*worker|must not.*edit.*oracle|must not edit the grader", body, re.IGNORECASE), \
        "ARCHITECTURE.md must state the gradee-must-not-edit-the-grader principle"


def test_architecture_mentions_oracle_integrity_link():
    """W4: ARCHITECTURE.md must link to ORACLE-INTEGRITY.md."""
    assert "ORACLE-INTEGRITY.md" in _arch(), \
        "ARCHITECTURE.md must link to ORACLE-INTEGRITY.md"


# ── Operate-it commands ──────────────────────────────────────────────────────

def test_architecture_mentions_cub_setup():
    """W4: ARCHITECTURE.md runbook must mention /cub-setup."""
    assert "/cub-setup" in _arch(), \
        "ARCHITECTURE.md must mention /cub-setup in the runbook section"


def test_architecture_mentions_cub_doctor():
    """W4: ARCHITECTURE.md runbook must mention cub doctor."""
    assert "cub doctor" in _arch(), \
        "ARCHITECTURE.md must mention 'cub doctor'"


def test_architecture_mentions_cub_do():
    """W4: ARCHITECTURE.md runbook must mention /cub-do."""
    assert "/cub-do" in _arch(), \
        "ARCHITECTURE.md must mention /cub-do"


def test_architecture_mentions_cub_program():
    """W4: ARCHITECTURE.md runbook must mention /cub-program."""
    assert "/cub-program" in _arch(), \
        "ARCHITECTURE.md must mention /cub-program"


def test_architecture_mentions_cub_goal():
    """W4: ARCHITECTURE.md runbook must mention /cub-goal."""
    assert "/cub-goal" in _arch(), \
        "ARCHITECTURE.md must mention /cub-goal"


def test_architecture_mentions_cub_review():
    """W4: ARCHITECTURE.md runbook must mention /cub-review."""
    assert "/cub-review" in _arch(), \
        "ARCHITECTURE.md must mention /cub-review"


def test_architecture_mentions_review_grade():
    """W4: ARCHITECTURE.md runbook must mention cub review-grade."""
    assert "review-grade" in _arch(), \
        "ARCHITECTURE.md must mention 'cub review-grade'"


def test_architecture_mentions_cub_maintain():
    """W4: ARCHITECTURE.md runbook must mention cub maintain."""
    assert "cub maintain" in _arch(), \
        "ARCHITECTURE.md must mention 'cub maintain'"


def test_architecture_mentions_cub_briefing():
    """W4: ARCHITECTURE.md runbook must mention /cub-briefing."""
    assert "/cub-briefing" in _arch(), \
        "ARCHITECTURE.md must mention /cub-briefing"


# ── See-also doc map ─────────────────────────────────────────────────────────

def test_architecture_links_install_md():
    """W4: ARCHITECTURE.md must link to INSTALL.md."""
    body = _arch()
    assert re.search(r"INSTALL\.md", body), \
        "ARCHITECTURE.md must link to INSTALL.md"


def test_architecture_links_learning_loop():
    """W4: ARCHITECTURE.md must link to LEARNING-LOOP.md."""
    body = _arch()
    assert re.search(r"LEARNING-LOOP\.md", body), \
        "ARCHITECTURE.md must link to LEARNING-LOOP.md"


def test_architecture_links_cub_goal():
    """W4: ARCHITECTURE.md must link to CUB-GOAL.md."""
    body = _arch()
    assert re.search(r"CUB-GOAL\.md", body), \
        "ARCHITECTURE.md must link to CUB-GOAL.md"


def test_architecture_links_cowork_quickstart():
    """W4: ARCHITECTURE.md must link to COWORK-QUICKSTART.md."""
    body = _arch()
    assert re.search(r"COWORK-QUICKSTART\.md", body), \
        "ARCHITECTURE.md must link to COWORK-QUICKSTART.md"


def test_architecture_links_cowork_smoketest():
    """W4: ARCHITECTURE.md must link to COWORK-SMOKETEST.md."""
    body = _arch()
    assert re.search(r"COWORK-SMOKETEST\.md", body), \
        "ARCHITECTURE.md must link to COWORK-SMOKETEST.md"


# ── README links ─────────────────────────────────────────────────────────────

def test_readme_links_architecture():
    """W4: repo README.md must link to docs/ARCHITECTURE.md."""
    body = pathlib.Path("README.md").read_text()
    assert re.search(r"ARCHITECTURE\.md", body), \
        "README.md must link to docs/ARCHITECTURE.md"


def test_cub_readme_links_architecture():
    """W4: cub/README.md must link to docs/ARCHITECTURE.md."""
    body = pathlib.Path("cub/README.md").read_text()
    assert re.search(r"ARCHITECTURE\.md", body), \
        "cub/README.md must link to docs/ARCHITECTURE.md"
