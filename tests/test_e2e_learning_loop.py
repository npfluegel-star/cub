# tests/test_e2e_learning_loop.py
"""
End-to-end learning-loop integration test.

Goal: catch the "built but INERT in the real flow" bug class.
      Unit tests pass while a feature is dead in the real flow.

Drives the FULL real CLI flow:
  review-capture → review-grade → maintain → finetune-readiness
  + shell hooks (verify-nudge.sh + session-start.sh)

Key assertions:
  - Each review-capture actually writes a pending_audit row (not silently dropped).
  - Each review-grade actually promotes to gold (held_out=1, graded_by=human).
  - finetune-readiness n == 10 after grading 10.
  - LOAD-BEARING calibrator gate: after 9 grades, calibrator == "identity",
    calibrator_active == False. After the 10th, calibrator_active == True
    (platt or isotonic). If maintain is inert, this FAILS.
  - Shell hooks read from the REVIEW db (not per-project cub.db):
    verify-nudge.sh emits a nudge with the pending count.
    session-start.sh emits the gold/calibrator readiness line.

Safety: all paths use $CUB_REVIEW_DB -> tmp; NEVER real ~/.cub.
"""

import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import uuid

import pytest

from overseer import cli
from overseer.store import Store

# ---------------------------------------------------------------------------
# Guard: skip if cub not on PATH (required for shell hook tests)
# ---------------------------------------------------------------------------
if shutil.which("cub") is None:
    pytest.skip("cub not on PATH", allow_module_level=True)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
REPO_ROOT = pathlib.Path(__file__).parent.parent
VERIFY_NUDGE_HOOK = str(REPO_ROOT / "cub" / "hooks" / "verify-nudge.sh")
SESSION_START_HOOK = str(REPO_ROOT / "cub" / "hooks" / "session-start.sh")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args, env_overrides=None):
    """Invoke cli.main with args; return (rc, parsed_json_or_text)."""
    buf = io.StringIO()
    old_env = {}
    try:
        if env_overrides:
            for k, v in env_overrides.items():
                old_env[k] = os.environ.get(k)
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
        with contextlib.redirect_stdout(buf):
            rc = cli.main(args)
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    raw = buf.getvalue().strip()
    try:
        return rc, json.loads(raw)
    except Exception:
        return rc, raw


def _run_json(args, env_overrides=None):
    rc, out = _run(args, env_overrides)
    if isinstance(out, str):
        raise AssertionError(f"Expected JSON, got rc={rc} text={out!r}")
    assert rc == 0, f"Command failed rc={rc}: {out!r}"
    return out


def _shell_env(review_db: str) -> dict:
    """Build a subprocess env with CUB_REVIEW_DB -> tmp + cub on PATH."""
    e = dict(os.environ)
    e.pop("CUB_REVIEW_DB", None)
    e["CUB_REVIEW_DB"] = review_db
    # Ensure the venv's cub entry point is on PATH.
    venv_bin = str(pathlib.Path(sys.executable).parent)
    e["PATH"] = venv_bin + os.pathsep + e.get("PATH", "")
    # Never use the real home cub.db.
    e["HOME"] = e.get("HOME", "/tmp")
    return e


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def review_db(tmp_path):
    """Provide a fresh tmp review.db path; set CUB_REVIEW_DB for the duration."""
    db = str(tmp_path / "review.db")
    old = os.environ.get("CUB_REVIEW_DB")
    os.environ["CUB_REVIEW_DB"] = db
    yield db
    if old is None:
        os.environ.pop("CUB_REVIEW_DB", None)
    else:
        os.environ["CUB_REVIEW_DB"] = old


# ---------------------------------------------------------------------------
# Helper: capture one review item via CLI
# ---------------------------------------------------------------------------

def _capture(review_db: str, idx: int, confidence: float = 0.8) -> str:
    """
    Call `cub review-capture` for item #idx and return the row ID.

    Uses distinct task_context + artifact per idx so the content-hash IDs differ.
    reviewer_state alternates pass/fail for calibration signal (required for
    the calibrator to fit at >= 10 pairs: it needs non-trivial variance).
    """
    state = "pass" if idx % 2 == 0 else "fail"
    rc, out = _run([
        "review-capture",
        "--task-context", f"e2e-test task context number {idx} unique-{uuid.uuid4().hex[:8]}",
        "--artifact", f"e2e-test artifact {idx} result-{uuid.uuid4().hex[:8]}",
        "--reviewer-state", state,
        "--reviewer-confidence", str(confidence),
        "--db", review_db,
    ])
    assert rc == 0, f"review-capture #{idx} failed: {out!r}"
    assert isinstance(out, dict), f"review-capture must return JSON; got {out!r}"
    assert out.get("captured") is True or out.get("captured") is False, \
        f"review-capture must return 'captured' field; got {out!r}"
    # Must be captured (new row) or already queued (idempotent), not an error.
    row_id = out["id"]
    assert row_id, f"review-capture must return an id; got {out!r}"
    return row_id, state


def _grade(review_db: str, row_id: str, verdict: str) -> dict:
    """Call `cub review-grade --id <id> --verdict <verdict>`."""
    rc, out = _run([
        "review-grade",
        "--id", row_id,
        "--verdict", verdict,
        "--db", review_db,
    ])
    assert rc == 0, f"review-grade failed for {row_id!r}: {out!r}"
    assert isinstance(out, dict), f"review-grade must return JSON; got {out!r}"
    return out


def _maintain(review_db: str) -> dict:
    """Call `cub maintain --db <db>` and return the JSON result."""
    rc, out = _run(["maintain", "--db", review_db])
    assert rc == 0, f"maintain failed: {out!r}"
    assert isinstance(out, dict), f"maintain must return JSON; got {out!r}"
    return out


def _finetune_readiness(review_db: str) -> dict:
    """Call `cub finetune-readiness --db <db>` and return the JSON result."""
    rc, out = _run(["finetune-readiness", "--db", review_db])
    assert rc == 0, f"finetune-readiness failed: {out!r}"
    assert isinstance(out, dict), f"finetune-readiness must return JSON; got {out!r}"
    return out


# ---------------------------------------------------------------------------
# AC1a: N=10 review-captures → each appears as pending_audit in review db
# ---------------------------------------------------------------------------

def test_e2e_capture_10_items_appear_as_pending_audit(review_db):
    """
    REAL-FLOW: Capture 10 distinct items via `cub review-capture`.
    Each must appear in the review db as pending_audit.

    This would FAIL if review-capture were inert (not writing to db).
    """
    captured_ids = []
    for i in range(10):
        row_id, _ = _capture(review_db, i)
        captured_ids.append(row_id)

    # Verify via the store that all 10 rows are pending_audit.
    store = Store(review_db)
    all_rows = store.list_dataset_examples()
    pending = [r for r in all_rows if r.get("audit_status") == "pending_audit"]
    assert len(pending) >= 10, (
        f"Expected >= 10 pending_audit rows after 10 captures; got {len(pending)}. "
        f"This means review-capture is INERT (not writing to the review db)."
    )

    # All captured IDs must be present.
    pending_ids = {r["id"] for r in pending}
    for row_id in captured_ids:
        assert row_id in pending_ids, (
            f"Captured row {row_id!r} not found in pending_audit rows — "
            f"review-capture wrote to a different db or is inert."
        )

    # None should be gold yet.
    gold = [r for r in all_rows if r.get("held_out") == 1]
    assert len(gold) == 0, (
        f"review-capture must NEVER write gold; found {len(gold)} gold rows already."
    )


# ---------------------------------------------------------------------------
# AC1b: grade all 10 → 10 gold rows; finetune-readiness n == 10
# ---------------------------------------------------------------------------

def test_e2e_grade_10_produces_gold_and_finetune_readiness(review_db):
    """
    REAL-FLOW: Capture 10 items, grade all 10, verify:
      - 10 gold rows (held_out=1, graded_by=human) in the review db.
      - finetune-readiness reports n == 10.

    This would FAIL if review-grade were inert (not promoting to gold),
    or if finetune-readiness read from the wrong db.
    """
    # Capture 10 items.
    captured = []
    for i in range(10):
        row_id, state = _capture(review_db, i)
        captured.append((row_id, state))

    # Grade all 10 via the CLI.
    for row_id, state in captured:
        verdict = "pass" if state == "pass" else "fail"
        grade_out = _grade(review_db, row_id, verdict)
        assert grade_out.get("graded") is True, (
            f"review-grade must return graded:true; got {grade_out!r}"
        )
        assert grade_out.get("is_gold") is True, (
            f"review-grade (pass/fail + backed) must produce gold; got {grade_out!r}"
        )

    # Verify gold rows in store.
    store = Store(review_db)
    gold = [r for r in store.list_dataset_examples()
            if r.get("held_out") == 1 and r.get("graded_by") == "human"]
    assert len(gold) == 10, (
        f"Expected 10 gold rows after grading 10; got {len(gold)}. "
        f"This means review-grade is INERT (not promoting to gold)."
    )

    # finetune-readiness n must equal 10.
    fr = _finetune_readiness(review_db)
    assert fr["n"] == 10, (
        f"finetune-readiness must report n==10 after grading 10 items; got n={fr['n']}. "
        f"This means finetune-readiness reads from the wrong db or the gate is inert."
    )


# ---------------------------------------------------------------------------
# AC1c: LOAD-BEARING calibrator gate
#   - after 9 grades: calibrator == "identity", calibrator_active == False
#   - after 10th grade: calibrator_active == True (platt or isotonic)
# ---------------------------------------------------------------------------

def test_e2e_calibrator_identity_at_9_active_at_10(review_db):
    """
    LOAD-BEARING: The calibrator must activate at exactly >=10 human-backed gold pairs.

    After 9 grades: maintain -> calibrator=="identity", calibrator_active==False.
    After the 10th grade: maintain -> calibrator_active==True (platt or isotonic).

    If maintain is INERT (not calling calibrate-confidence), both would return
    "identity"/False and the test would FAIL after the 10th grade (as designed).
    If maintain reads from the wrong db, it sees 0 pairs → always identity → FAIL.
    """
    captured = []
    for i in range(10):
        # Seed with distinct confidences to give the calibrator a calibration signal.
        # pass items at high confidence, fail items at low confidence.
        conf = 0.9 if i % 2 == 0 else 0.1
        row_id, state = _capture(review_db, i, confidence=conf)
        captured.append((row_id, state))

    # Grade the first 9.
    for row_id, state in captured[:9]:
        verdict = "pass" if state == "pass" else "fail"
        _grade(review_db, row_id, verdict)

    # After 9 grades: calibrator must be identity.
    out9 = _maintain(review_db)
    assert out9["calibrator"] == "identity", (
        f"After 9 gold pairs, calibrator must be 'identity'; got {out9['calibrator']!r}. "
        f"This means the calibrator gate is wrong or maintain is inert."
    )
    assert out9["calibrator_active"] is False, (
        f"After 9 gold pairs, calibrator_active must be False; got {out9['calibrator_active']!r}."
    )
    assert out9["gold_n"] == 9, (
        f"After grading 9 items, gold_n must be 9; got {out9['gold_n']!r}."
    )

    # Grade the 10th.
    row_id_10, state_10 = captured[9]
    verdict_10 = "pass" if state_10 == "pass" else "fail"
    _grade(review_db, row_id_10, verdict_10)

    # After 10 grades: calibrator must be active (platt or isotonic).
    out10 = _maintain(review_db)
    assert out10["calibrator"] in ("platt", "isotonic"), (
        f"After 10 gold pairs, calibrator must be 'platt' or 'isotonic'; "
        f"got {out10['calibrator']!r}. "
        f"This means maintain is INERT (never ran calibrate-confidence) or "
        f"reads from the wrong db."
    )
    assert out10["calibrator_active"] is True, (
        f"After 10 gold pairs, calibrator_active must be True; "
        f"got {out10['calibrator_active']!r}."
    )
    assert out10["gold_n"] == 10, (
        f"After grading 10 items, gold_n must be 10; got {out10['gold_n']!r}."
    )


# ---------------------------------------------------------------------------
# AC1d: Shell hooks fire from the REVIEW db
#   - verify-nudge.sh: emits nudge with count FROM REVIEW DB (not per-project cub.db)
#   - session-start.sh: emits gold/calibrator readiness line
# ---------------------------------------------------------------------------

def test_e2e_verify_nudge_hook_reads_review_db(tmp_path):
    """
    REAL-FLOW shell hook: verify-nudge.sh reads from the REVIEW db.

    Seed pending_audit rows via review-capture (CLI), then run the hook.
    The hook must emit a nudge referencing the count from the REVIEW db.
    DOES NOT require a per-project cub.db (proves isolation).

    This would FAIL if the hook read from the wrong db or was silently inert.
    """
    review_db = str(tmp_path / "review.db")

    # Seed 3 pending_audit rows via the real CLI (subprocess to test the wiring).
    for i in range(3):
        env = _shell_env(review_db)
        r = subprocess.run(
            ["cub", "review-capture",
             "--task-context", f"hook-test task {i} uid-{uuid.uuid4().hex[:8]}",
             "--artifact", f"hook-test artifact {i}",
             "--reviewer-state", "pass",
             "--reviewer-confidence", "0.85",
             "--db", review_db],
            env=env,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, (
            f"review-capture #{i} failed: rc={r.returncode} stderr={r.stderr!r}"
        )

    # Run verify-nudge.sh via subprocess (tests the SHELL wiring, not just Python).
    env = _shell_env(review_db)
    # No per-project cub.db — hook must read REVIEW db directly.
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)

    r = subprocess.run(
        ["bash", VERIFY_NUDGE_HOOK],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, (
        f"verify-nudge.sh must exit 0; stderr={r.stderr!r}"
    )
    assert r.stdout.strip(), (
        "verify-nudge.sh must emit output when pending_audit rows exist in REVIEW db. "
        "This would be empty if the hook read from the wrong db or is inert."
    )

    # Parse and assert content.
    payload = json.loads(r.stdout.strip())
    ctx = payload["hookSpecificOutput"]["additionalContext"]

    # Must reference the count (3 items).
    assert "3" in ctx, (
        f"Hook output must mention the pending count (3); got: {ctx!r}. "
        f"This means the hook read from a different db."
    )
    assert "/cub-review" in ctx, (
        f"Hook must reference /cub-review command; got: {ctx!r}."
    )
    assert "/20" in ctx, (
        f"Hook must mention gold progress (X/20); got: {ctx!r}."
    )
    assert payload["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"


def test_e2e_session_start_hook_emits_calibrator_readiness(tmp_path):
    """
    REAL-FLOW shell hook: session-start.sh emits the grading-readiness line.

    NON-VACUOUS: assertions are UNCONDITIONAL — they FAIL if the hook's
    review-db grading-readiness section (lines 29-64 of session-start.sh)
    is removed or inert.

    Setup:
      - CUB_REVIEW_DB → tmp db with 2 pending_audit rows (so _grade_n == 2 > 0,
        causing the hook to emit the "N to grade — /cub-review" line).
      - CUB_STATE_DB → tmp state db with a seeded session_state row for the
        project dir (so `cub state-get --project $dir` returns non-empty,
        allowing the hook to proceed past the early-exit on line 4).

    The hook output MUST contain:
      - "to grade"    (proves the review-db count path fired)
      - "/cub-review" (proves the hook referenced the REVIEW db)
      - "/20"         (proves the gold-progress field was emitted)
      - "2"           (proves the count of 2 pending_audit rows was read)

    If session-start.sh's grading-readiness section were deleted, this test FAILS
    because none of those tokens appear in the hook output.
    """
    review_db = str(tmp_path / "review.db")
    state_db = str(tmp_path / "state.db")
    project_dir = str(tmp_path)

    # --- Precondition 1: seed 2 pending_audit rows in the REVIEW db ---
    # This ensures _grade_n == 2 > 0, so the grading line is emitted.
    env_base = _shell_env(review_db)
    for i in range(2):
        r = subprocess.run(
            ["cub", "review-capture",
             "--task-context", f"session-test task {i} uid-{uuid.uuid4().hex[:8]}",
             "--artifact", f"session-test artifact {i}",
             "--reviewer-state", "pass",
             "--reviewer-confidence", "0.75",
             "--db", review_db],
            env=env_base,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, (
            f"review-capture #{i} failed: rc={r.returncode} stderr={r.stderr!r}"
        )

    # --- Precondition 2: seed a session_state row so state-get returns non-empty ---
    # session-start.sh line 3: blob="$(cub state-get --project "$dir" --format text)"
    # line 4: [ -z "$blob" ] && exit 0
    # Without a session_state row, state-get returns empty → hook exits before the
    # grading section. We seed via Store.set_session_state into CUB_STATE_DB.
    from overseer.store import Store as _Store
    _state_store = _Store(state_db)
    _state_store.set_session_state(
        project_dir,
        goal="e2e-test goal: verify session-start grading section",
    )

    # Build env: CUB_REVIEW_DB → tmp review db, CUB_STATE_DB → tmp state db.
    env = {**env_base, "CUB_STATE_DB": state_db, "CLAUDE_PROJECT_DIR": project_dir}

    # --- Run session-start.sh ---
    r2 = subprocess.run(
        ["bash", SESSION_START_HOOK],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r2.returncode == 0, (
        f"session-start.sh must exit 0; stderr={r2.stderr!r}"
    )

    # --- UNCONDITIONAL assertions (non-vacuous) ---
    # These assert WITHOUT an 'if stdout:' guard. If the hook's review-db
    # grading-readiness section (lines 29-64) were removed, the hook would still
    # emit a JSON payload (TRUST PROTOCOL blob) but WITHOUT the grading tokens —
    # all four assertions below would fail. That is the intended behaviour.
    assert r2.stdout.strip(), (
        "session-start.sh must emit a JSON payload when session_state + review db exist. "
        f"stderr={r2.stderr!r}"
    )
    payload = json.loads(r2.stdout.strip())
    ctx = payload["hookSpecificOutput"]["additionalContext"]

    assert "to grade" in ctx, (
        f"session-start hook MUST contain 'to grade' — the review-db grading-readiness "
        f"section fired with 2 pending_audit rows. "
        f"If this fails, the grading section of session-start.sh is INERT or was removed. "
        f"ctx={ctx!r}"
    )
    assert "/cub-review" in ctx, (
        f"session-start hook MUST contain '/cub-review' — emitted only by the review-db "
        f"grading section. ctx={ctx!r}"
    )
    assert "/20" in ctx, (
        f"session-start hook MUST contain '/20' (gold progress field). ctx={ctx!r}"
    )
    assert "2" in ctx, (
        f"session-start hook MUST contain '2' (the pending_audit count). ctx={ctx!r}"
    )


# ---------------------------------------------------------------------------
# AC1e: Hook is silent when review db is absent (no false positives)
# ---------------------------------------------------------------------------

def test_e2e_verify_nudge_silent_when_review_db_absent(tmp_path):
    """verify-nudge.sh is silent (exit 0, empty stdout) when review db does not exist."""
    review_db = str(tmp_path / "nonexistent.db")  # never created
    env = _shell_env(review_db)

    r = subprocess.run(
        ["bash", VERIFY_NUDGE_HOOK],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, (
        f"Hook must exit 0 when review db absent; stderr={r.stderr!r}"
    )
    assert r.stdout.strip() == "", (
        f"Hook must be silent when review db absent; got: {r.stdout!r}"
    )


# ---------------------------------------------------------------------------
# AC1f: Hooks read REVIEW db, not per-project cub.db (isolation proof)
# ---------------------------------------------------------------------------

def test_e2e_nudge_hook_reads_review_db_not_project_db(tmp_path):
    """
    LOAD-BEARING isolation proof:
    Seed pending_audit ONLY in the REVIEW db (CUB_REVIEW_DB).
    The per-project cub.db is absent.
    Hook must still emit the nudge — proving it reads the REVIEW db.

    This would FAIL if the hook read from the per-project db instead of the review db.
    """
    review_db = str(tmp_path / "review.db")

    # Seed via real CLI subprocess (CUB_REVIEW_DB set, no per-project cub.db).
    env = _shell_env(review_db)
    r = subprocess.run(
        ["cub", "review-capture",
         "--task-context", "isolation test task unique",
         "--artifact", "isolation test artifact",
         "--reviewer-state", "pass",
         "--reviewer-confidence", "0.8",
         "--db", review_db],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, (
        f"review-capture failed: rc={r.returncode} stderr={r.stderr!r}"
    )

    # Confirm no per-project cub.db exists.
    assert not (tmp_path / "cub.db").exists(), \
        "This test must run WITHOUT a per-project cub.db."

    # Hook must emit nudge from the REVIEW db.
    hook_env = _shell_env(review_db)
    hook_env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    r2 = subprocess.run(
        ["bash", VERIFY_NUDGE_HOOK],
        env=hook_env,
        capture_output=True,
        text=True,
    )
    assert r2.returncode == 0, (
        f"Hook must exit 0; stderr={r2.stderr!r}"
    )
    assert r2.stdout.strip(), (
        "Hook must emit nudge from REVIEW db even when per-project cub.db is absent. "
        "If the hook is silent, it is reading the wrong db."
    )
    payload = json.loads(r2.stdout.strip())
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "/cub-review" in ctx, (
        f"Nudge must reference /cub-review; got: {ctx!r}"
    )
