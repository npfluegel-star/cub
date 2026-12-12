# tests/test_wiring_coherence.py
"""
Structural wiring-coherence tests.

Each test asserts that a MUST-FIRE wiring point EXISTS in the shipped
hooks/skill/CLI files.  These tests are deliberately specific: they fail if
the wiring is removed or changed, not just when a loose keyword disappears.

Bug class caught: "feature BUILT but INERT in real flow" — e.g.
  - oracle-verify unwired at job-create
  - briefing patterns block dead because call-sites didn't pass the review store
  - verify-nudge read the wrong db
  - maintain inert (never called from the Stop hook)
"""

import json
import pathlib
import re

HOOKS_JSON   = pathlib.Path("cub/hooks/hooks.json")
ACT_LOG      = pathlib.Path("cub/hooks/activity-log.sh")
VERIFY_NUDGE = pathlib.Path("cub/hooks/verify-nudge.sh")
SESSION_ST   = pathlib.Path("cub/hooks/session-start.sh")
SKILL_MD     = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md")
CLI_PY       = pathlib.Path("overseer/cli.py")
ROUTES_PY    = pathlib.Path("overseer/dashboard/routes.py")


# ── WC1: hooks.json event→script mapping ─────────────────────────────────────

def test_hooks_json_sessionstart_maps_to_session_start_sh():
    """WC1a: hooks.json must map SessionStart to session-start.sh.

    guards: if session-start.sh is renamed or the hook is removed the hook
    machinery stops running on session resume — state injection becomes inert.
    """
    data = json.loads(HOOKS_JSON.read_text())
    hooks = data["hooks"]["SessionStart"]
    commands = [
        h["command"]
        for entry in hooks
        for h in entry.get("hooks", [])
    ]
    assert any("session-start.sh" in c for c in commands), (
        f"hooks.json SessionStart must map to session-start.sh; got: {commands}"
    )


def test_hooks_json_userpromptsubmit_maps_to_verify_nudge_sh():
    """WC1b: hooks.json must map UserPromptSubmit to verify-nudge.sh.

    guards: if verify-nudge.sh is renamed or removed the grading queue is never
    surfaced on every prompt — the nudge becomes inert.
    """
    data = json.loads(HOOKS_JSON.read_text())
    hooks = data["hooks"]["UserPromptSubmit"]
    commands = [
        h["command"]
        for entry in hooks
        for h in entry.get("hooks", [])
    ]
    assert any("verify-nudge.sh" in c for c in commands), (
        f"hooks.json UserPromptSubmit must map to verify-nudge.sh; got: {commands}"
    )


def test_hooks_json_stop_maps_to_activity_log_sh():
    """WC1c: hooks.json must map Stop to activity-log.sh.

    guards: if activity-log.sh is removed from the Stop hook the activity DB
    never gets written and `cub maintain` never runs — bandit + calibrator become inert.
    """
    data = json.loads(HOOKS_JSON.read_text())
    hooks = data["hooks"]["Stop"]
    commands = [
        h["command"]
        for entry in hooks
        for h in entry.get("hooks", [])
    ]
    assert any("activity-log.sh" in c for c in commands), (
        f"hooks.json Stop must map to activity-log.sh; got: {commands}"
    )


# ── WC2: activity-log.sh calls cub activity-add AND cub maintain ─────────────

def test_activity_log_calls_cub_activity_add():
    """WC2a: activity-log.sh must call `cub activity-add`.

    guards: if the call is removed the Stop hook never logs a session-stop event
    → the activity watcher sees no data, learning loop starves.
    """
    text = ACT_LOG.read_text()
    # Must be a bare cub command call, not commented out
    assert re.search(r'^\s*cub activity-add\b', text, re.MULTILINE), (
        "activity-log.sh must contain an uncommented `cub activity-add` call"
    )


def test_activity_log_calls_cub_maintain():
    """WC2b: activity-log.sh must call `cub maintain`.

    guards: if the call is removed the bandit refit + confidence calibrator are
    never triggered autonomously — maintain becomes inert.
    """
    text = ACT_LOG.read_text()
    assert re.search(r'^\s*cub maintain\b', text, re.MULTILINE), (
        "activity-log.sh must contain an uncommented `cub maintain` call"
    )


# ── WC3: verify-nudge.sh uses the REVIEW db (not $dir/cub.db) ───────────────

def test_verify_nudge_resolves_review_db_via_cub_review_db_path_or_env():
    """WC3a: verify-nudge.sh must resolve the review DB via cub review-db-path
    (or $CUB_REVIEW_DB), NOT from the per-project cub.db.

    guards: the shipped bug where verify-nudge read $dir/cub.db instead of the
    home-level review.db — grading queue was always empty.
    """
    text = VERIFY_NUDGE.read_text()
    # Must reference the global review db resolution pattern
    assert "cub review-db-path" in text or "CUB_REVIEW_DB" in text, (
        "verify-nudge.sh must resolve the review db via `cub review-db-path` "
        "or $CUB_REVIEW_DB"
    )


def test_verify_nudge_uses_audit_status_pending_audit():
    """WC3b: verify-nudge.sh must pass --audit-status pending_audit to dataset-list.

    guards: if this flag is dropped the hook returns a wrong count (all rows,
    not just pending) → every session gets a nudge even when nothing needs grading.
    """
    text = VERIFY_NUDGE.read_text()
    assert "--audit-status pending_audit" in text, (
        "verify-nudge.sh must call dataset-list with --audit-status pending_audit"
    )


def test_verify_nudge_does_not_use_per_project_cub_db_for_pending_count():
    """WC3c: verify-nudge.sh must NOT use the per-project $dir/cub.db for the
    pending_audit count (it must use the home-level review db).

    guards: directly catches the old wrong-db bug: `dataset-list --db "$dir/cub.db"
    --audit-status pending_audit` would always return 0 because pending_audit
    rows live only in the global review.db.
    """
    text = VERIFY_NUDGE.read_text()
    # The old bug pattern was: --db "$dir/cub.db" near --audit-status pending_audit
    # Presence of $dir/cub.db would indicate the old wrong-db pattern.
    # The hook should NOT reference dir/cub.db at all.
    assert "dir/cub.db" not in text, (
        "verify-nudge.sh must not reference $dir/cub.db (the per-project db) — "
        "pending_audit rows live in the home-level review.db only"
    )


# ── WC4: session-start.sh uses the REVIEW db for pending_audit ──────────────

def test_session_start_resolves_review_db_via_cub_review_db_path_or_env():
    """WC4a: session-start.sh must resolve the review DB via cub review-db-path
    (or $CUB_REVIEW_DB) for the grading queue display.

    guards: same wrong-db bug class as verify-nudge — if session-start reads the
    per-project db for pending_audit the grading line is always empty.
    """
    text = SESSION_ST.read_text()
    assert "cub review-db-path" in text or "CUB_REVIEW_DB" in text, (
        "session-start.sh must resolve the review db via `cub review-db-path` "
        "or $CUB_REVIEW_DB"
    )


def test_session_start_uses_audit_status_pending_audit():
    """WC4b: session-start.sh must pass --audit-status pending_audit to dataset-list.

    guards: without this flag the hook doesn't show grading queue size accurately.
    """
    text = SESSION_ST.read_text()
    assert "--audit-status pending_audit" in text, (
        "session-start.sh must call dataset-list with --audit-status pending_audit"
    )


def test_session_start_pending_audit_uses_review_db_not_per_project_db():
    """WC4c: in session-start.sh the --audit-status pending_audit call must use
    the review db variable ($CUB_REVIEW_DB / $_review_db), NOT $db (the per-project db).

    guards: directly catches the old wrong-db bug for session-start: the
    `cub dataset-list --db "$db" --audit-status pending_audit` pattern (wrong)
    must be absent.
    """
    text = SESSION_ST.read_text()
    # If the pending_audit call used "$db" (the per-project cub.db variable)
    # that would be the old bug.  Check: the lines containing
    # `--audit-status pending_audit` must NOT also reference `"$db"` (which is
    # defined as `$dir/cub.db` earlier in the file).
    lines_with_pending = [
        line for line in text.splitlines()
        if "--audit-status pending_audit" in line
    ]
    assert lines_with_pending, (
        "session-start.sh must contain at least one line with --audit-status pending_audit"
    )
    for line in lines_with_pending:
        assert '"$db"' not in line and "'$db'" not in line, (
            f"session-start.sh: --audit-status pending_audit line must not use "
            f"$db (per-project db); found: {line!r}"
        )


# ── WC5: cub-orchestrator SKILL.md wiring ────────────────────────────────────

def test_skill_md_contains_oracle_verify_with_check_command():
    """WC5a: SKILL.md step 2d must invoke `cub oracle-verify` with `--check-command`
    on the SAME command line (not just in surrounding prose).

    guards: if oracle-verify is absent or loses its --check-command flag the
    tamper-guard is inert — workers can substitute the check command or edit
    oracle files and pass unchallenged.
    """
    text = SKILL_MD.read_text()
    # Must contain the literal cub oracle-verify --check-command call on one line
    # (or as a multi-line shell command block), not just a prose mention.
    assert re.search(r'cub oracle-verify\b[^\n]*--check-command', text), (
        "SKILL.md must contain a `cub oracle-verify ... --check-command ...` "
        "command call (step 2d oracle tamper-guard); found prose mention only "
        "or --check-command is missing from the oracle-verify command line"
    )


def test_skill_md_contains_review_capture():
    """WC5b: SKILL.md must contain `cub review-capture` (at stop points).

    guards: if review-capture is removed from the skill the provisional artifact
    queue is never written — human grading queue stays empty → learning loop
    never fires.
    """
    text = SKILL_MD.read_text()
    assert "cub review-capture" in text, (
        "SKILL.md must contain `cub review-capture` calls at stop points"
    )


def test_skill_md_decision_log_add_uses_review_db_path():
    """WC5c: SKILL.md decision-log-add must target the global review db via
    `$(cub review-db-path)`, NOT a per-project db.

    guards: if decision-log-add wrote to the per-project cub.db instead of the
    global review.db, `cub maintain` (which reads the global db) would never see
    the bandit training data → bandit is inert.
    """
    text = SKILL_MD.read_text()
    # The pattern must be: decision-log-add --db $(cub review-db-path)
    assert re.search(r'cub decision-log-add\b.*\$\(cub review-db-path\)', text), (
        "SKILL.md `cub decision-log-add` must use `--db $(cub review-db-path)` "
        "(global review db, not per-project db)"
    )


def test_skill_md_decision_outcome_uses_review_db_path():
    """WC5d: SKILL.md decision-outcome must target the global review db via
    `$(cub review-db-path)`.

    guards: same as WC5c — bandit reward backfill written to wrong db → policy
    never updates.
    """
    text = SKILL_MD.read_text()
    assert re.search(r'cub decision-outcome\b.*\$\(cub review-db-path\)', text), (
        "SKILL.md `cub decision-outcome` must use `--db $(cub review-db-path)` "
        "(global review db)"
    )


# ── WC6: overseer/cli.py _cmd_briefing passes review_store= ──────────────────

def test_cmd_briefing_passes_review_store_to_build_briefing():
    """WC6a: _cmd_briefing in cli.py must pass `review_store=` to build_briefing.

    guards: the dead-patterns-block bug — if build_briefing is called without
    review_store= the learning-readiness block (gold count, calibration, patterns)
    is always empty regardless of how much data is in review.db.
    """
    text = CLI_PY.read_text()
    # Find _cmd_briefing function and the build_briefing call within it
    func_match = re.search(
        r'def _cmd_briefing\b.*?(?=\ndef |\Z)',
        text,
        re.DOTALL,
    )
    assert func_match, "cli.py must define _cmd_briefing"
    func_body = func_match.group(0)
    # The call to build_briefing inside _cmd_briefing must pass review_store=
    assert re.search(r'build_briefing\s*\(.*?review_store\s*=', func_body, re.DOTALL), (
        "_cmd_briefing must call build_briefing(..., review_store=...) — "
        "missing review_store= means the learning-readiness block is always empty"
    )


# ── WC7: overseer/dashboard/routes.py /inbox passes review_store= ───────────

def test_routes_inbox_passes_review_store_to_build_briefing():
    """WC7: routes.py /inbox handler must pass `review_store=` to build_briefing.

    guards: the dead-patterns-block bug on the dashboard side — if the /inbox
    route calls build_briefing without review_store= the dashboard inbox shows
    no learning-readiness data even when review.db has graded examples.
    This is the exact bug class that shipped once (briefing CLI fixed but
    dashboard call-site left un-wired).
    """
    text = ROUTES_PY.read_text()
    # Find the inbox function and the build_briefing call within it
    inbox_match = re.search(
        r'def inbox\s*\(.*?\).*?(?=\n    @app\.|\Z)',
        text,
        re.DOTALL,
    )
    assert inbox_match, "routes.py must define an inbox function"
    inbox_body = inbox_match.group(0)
    assert re.search(r'build_briefing\s*\(.*?review_store\s*=', inbox_body, re.DOTALL), (
        "routes.py /inbox must call build_briefing(..., review_store=...) — "
        "missing review_store= means the dashboard inbox never shows learning data"
    )


# ── WC8: review-grade is the sole human-gold writer ──────────────────────────

def test_label_add_rejects_human_graded_by():
    """WC8: cli.py must contain the label-add guardrail that rejects
    graded_by=human gold-minting attempts.

    guards: prevents any autonomous code path from minting human-gold via
    label-add, which would corrupt the reward-model training signal.
    The guardrail is the H4 block: if `args.graded_by == "human"` AND
    held_out=1 AND human_label AND backed → return 1.
    """
    text = CLI_PY.read_text()
    # The guardrail must check for graded_by == "human" inside the label-add branch
    label_add_match = re.search(
        r'if args\.cmd == ["\']label-add["\'].*?(?=\n    if args\.cmd|\Z)',
        text,
        re.DOTALL,
    )
    assert label_add_match, (
        "cli.py must have a `if args.cmd == 'label-add':` branch (H4 guardrail)"
    )
    branch_body = label_add_match.group(0)
    assert re.search(r'args\.graded_by\s*==\s*["\']human["\']', branch_body), (
        "label-add branch must check `args.graded_by == 'human'` (H4 gold-mint guard)"
    )
    # Must return non-zero (reject) when the gold-minting conditions are met
    assert "return 1" in branch_body, (
        "label-add branch must `return 1` when human gold-minting is attempted"
    )
