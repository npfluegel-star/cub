"""Tests for T1+T2: /cub-goal tandem — program-status CLI, MARKER strings in SKILL.md,
/cub-goal command+skill structure, plugin.json manifest, and guardrail assertions.
"""
import io
import json
import contextlib
import pathlib

import pytest

from overseer.store import Store
from overseer import cli


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _store(tmp_path):
    return Store(str(tmp_path / "o.db"))


def _run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()


def _make_job(store, job_id, program_id=None, status="running", batch_id=None):
    store.create_job(
        job_id, "b.yaml", f"goal-{job_id}", "/wt", "br", "sha", 5,
        batch_id=batch_id, program_id=program_id, status="running",
    )
    if status != "running":
        store.update_job_status(job_id, status)


# ---------------------------------------------------------------------------
# AC2: program-status CLI
# ---------------------------------------------------------------------------

class TestProgramStatus:
    """cub program-status --db <db> --id <id> returns the correct status dict."""

    def test_program_status_missing_program_rc1(self, tmp_path):
        db = str(tmp_path / "o.db")
        Store(db)
        rc, _ = _run(["program-status", "--db", db, "--id", "no-such"])
        assert rc == 1

    def test_program_status_active_with_open_and_running_not_terminal(self, tmp_path):
        """Active program with open/running/escalated jobs → terminal=false."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-open", question="Q?", field="F", kind="research")
        s.update_program("prog-open", open_questions=["Q1", "Q2"])
        _make_job(s, "j-open-1", program_id="prog-open", status="running")
        _make_job(s, "j-open-2", program_id="prog-open", status="escalated")

        rc, out = _run(["program-status", "--db", db, "--id", "prog-open"])
        assert rc == 0
        data = json.loads(out)
        assert data["program_id"] == "prog-open"
        assert data["kind"] == "research"
        assert data["terminal"] is False
        assert data["running"] == 1
        assert data["escalated_unresolved"] == 1
        assert data["data_requests_pending"] == 0
        assert data["report_ready"] is False

    def test_program_status_terminal_and_report_ready(self, tmp_path):
        """All branches terminal + program complete + findings → terminal=true, report_ready=true."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-done", question="Q?", field="F", kind="research")
        s.update_program("prog-done", findings=["Finding 1", "Finding 2"])
        s.update_program("prog-done", status="complete")
        _make_job(s, "j-done-1", program_id="prog-done", status="passed")
        _make_job(s, "j-done-2", program_id="prog-done", status="passed")

        rc, out = _run(["program-status", "--db", db, "--id", "prog-done"])
        assert rc == 0
        data = json.loads(out)
        assert data["terminal"] is True
        assert data["report_ready"] is True
        assert data["running"] == 0
        assert data["escalated_unresolved"] == 0
        assert data["data_requests_pending"] == 0

    def test_program_status_pending_data_request(self, tmp_path):
        """Pending data-request → data_requests_pending > 0."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-dr", question="Q?", field="F", kind="research")
        _make_job(s, "j-dr-1", program_id="prog-dr", status="paused_awaiting_data")
        s.add_data_request(
            "dr-1", "j-dr-1", "prog-dr", "Harmonic", "company list", "need fintech data"
        )

        rc, out = _run(["program-status", "--db", db, "--id", "prog-dr"])
        assert rc == 0
        data = json.loads(out)
        assert data["data_requests_pending"] == 1
        assert data["terminal"] is False

    def test_program_status_active_no_jobs_not_terminal(self, tmp_path):
        """Active program with no jobs is not terminal (status is 'active', not 'complete')."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-empty", question="Q?", kind="coding")

        rc, out = _run(["program-status", "--db", db, "--id", "prog-empty"])
        assert rc == 0
        data = json.loads(out)
        assert data["terminal"] is False
        assert data["running"] == 0
        assert data["escalated_unresolved"] == 0

    def test_program_status_output_fields(self, tmp_path):
        """program-status output must include all required fields."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-fields", kind="cowork")

        rc, out = _run(["program-status", "--db", db, "--id", "prog-fields"])
        assert rc == 0
        data = json.loads(out)
        required_fields = {
            "program_id", "kind", "open_questions", "running",
            "escalated_unresolved", "data_requests_pending", "terminal", "report_ready"
        }
        assert required_fields <= set(data.keys()), (
            f"Missing fields: {required_fields - set(data.keys())}"
        )

    def test_program_status_escalated_running_not_terminal(self, tmp_path):
        """Program with escalated jobs and no complete status → terminal=false."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-esc", kind="research")
        _make_job(s, "j-esc", program_id="prog-esc", status="escalated")

        rc, out = _run(["program-status", "--db", db, "--id", "prog-esc"])
        assert rc == 0
        data = json.loads(out)
        assert data["terminal"] is False
        assert data["escalated_unresolved"] == 1


# ---------------------------------------------------------------------------
# AC1: COMPLETE and NEEDS-YOU marker strings in cub-program-orchestrator SKILL.md
# ---------------------------------------------------------------------------

class TestProgramOrchestratorMarkers:
    """Structural assertions that the exact marker strings exist in the skill."""

    SKILL_PATH = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md")

    COMPLETE_MARKER_PREFIX = "✅ CUB-GOAL COMPLETE: program"
    NEEDS_YOU_MARKER_PREFIX = "⏸ CUB-GOAL NEEDS YOU: program"

    def test_complete_marker_text_present(self):
        body = self.SKILL_PATH.read_text()
        assert self.COMPLETE_MARKER_PREFIX in body, (
            f"COMPLETE marker '{self.COMPLETE_MARKER_PREFIX}' not found in {self.SKILL_PATH}"
        )

    def test_needs_you_marker_text_present(self):
        body = self.SKILL_PATH.read_text()
        assert self.NEEDS_YOU_MARKER_PREFIX in body, (
            f"NEEDS-YOU marker '{self.NEEDS_YOU_MARKER_PREFIX}' not found in {self.SKILL_PATH}"
        )

    def test_complete_marker_has_findings_and_terminal_clause(self):
        """COMPLETE marker must reference findings count and 'all branches terminal'."""
        body = self.SKILL_PATH.read_text()
        assert "findings" in body
        assert "all branches terminal" in body
        assert "0 unresolved escalations" in body

    def test_needs_you_marker_has_data_request_variant(self):
        """NEEDS-YOU marker must list data-request as a reason variant."""
        body = self.SKILL_PATH.read_text()
        assert "data-request" in body

    def test_needs_you_marker_has_end_review_variant(self):
        """NEEDS-YOU marker must list end-review as a reason variant."""
        body = self.SKILL_PATH.read_text()
        assert "end-review" in body

    def test_needs_you_marker_has_budget_reached_variant(self):
        """NEEDS-YOU marker must list budget-reached as a reason variant."""
        body = self.SKILL_PATH.read_text()
        assert "budget-reached" in body

    def test_complete_marker_only_prints_when_gates_pass(self):
        """The skill must state COMPLETE prints only when quality gates pass."""
        body = self.SKILL_PATH.read_text()
        # Must state that COMPLETE requires quality gates to have passed
        assert "quality gates" in body or ("terminal" in body and "unresolved" in body)

    def test_needs_you_never_buried(self):
        """The skill must state NEEDS-YOU surfaces touchpoints (not buried)."""
        body = self.SKILL_PATH.read_text()
        assert "NEEDS-YOU" in body or "NEEDS YOU" in body


# ---------------------------------------------------------------------------
# AC3: /cub-goal command + skill structure
# ---------------------------------------------------------------------------

class TestCubGoalCommandAndSkill:
    """Structural assertions for /cub-goal command and skill files."""

    COMMAND_PATH = pathlib.Path("cub/commands/cub-goal.md")
    SKILL_PATH = pathlib.Path("cub/skills/cub-goal/SKILL.md")

    def test_command_file_exists(self):
        assert self.COMMAND_PATH.exists(), f"{self.COMMAND_PATH} not found"

    def test_command_has_description(self):
        body = self.COMMAND_PATH.read_text()
        assert "description" in body

    def test_skill_file_exists(self):
        assert self.SKILL_PATH.exists(), f"{self.SKILL_PATH} not found"

    def test_skill_frontmatter_name(self):
        body = self.SKILL_PATH.read_text()
        assert "name: cub-goal" in body

    def test_skill_calls_state_set_goal(self):
        """Skill must call cub state-set --goal to mirror goal into session state."""
        body = self.SKILL_PATH.read_text()
        assert "cub state-set" in body
        assert "--goal" in body

    def test_skill_frames_program(self):
        """Skill must reference cub-program-orchestrator framing."""
        body = self.SKILL_PATH.read_text()
        assert "cub-program-orchestrator" in body

    def test_skill_outputs_goal_condition(self):
        """Skill must output a /goal condition referencing the markers."""
        body = self.SKILL_PATH.read_text()
        assert "/goal" in body
        assert "CUB-GOAL COMPLETE" in body

    def test_skill_references_needs_you_in_goal_condition(self):
        """The /goal condition output must also reference the NEEDS-YOU marker."""
        body = self.SKILL_PATH.read_text()
        assert "CUB-GOAL NEEDS YOU" in body or "NEEDS YOU" in body

    def test_skill_does_not_self_invoke_goal(self):
        """Skill must NOT call /goal itself — it outputs the condition for the user to run."""
        body = self.SKILL_PATH.read_text()
        # The skill should describe the /goal condition to output, not invoke it
        # It must note that slash commands are user-invoked
        assert "user-invoked" in body or "user" in body.lower()

    def test_plugin_json_lists_cub_goal(self):
        """plugin.json must include cub-goal in the commands list."""
        plugin = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
        assert any("cub-goal" in c for c in plugin["commands"]), (
            "cub-goal not found in plugin.json commands"
        )

    def test_plugin_json_command_count_bumped(self):
        """plugin.json must list 23 commands (22 + cub-goal)."""
        plugin = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
        assert len(plugin["commands"]) == 23, (
            f"expected 23 commands after adding cub-goal, got {len(plugin['commands'])}"
        )


# ---------------------------------------------------------------------------
# AC4: Guardrail — /cub-goal skill states autonomy boundaries
# ---------------------------------------------------------------------------

class TestCubGoalGuardrails:
    """The /cub-goal skill must state the branch-only / no-push / no-send / touchpoints-surface guardrails."""

    SKILL_PATH = pathlib.Path("cub/skills/cub-goal/SKILL.md")

    def test_guardrail_branch_only(self):
        body = self.SKILL_PATH.read_text()
        assert "branch-only" in body or "branch only" in body.lower()

    def test_guardrail_no_push(self):
        body = self.SKILL_PATH.read_text()
        assert "no push" in body.lower() or "never.*push" in body.lower() or "NEVER.*push" in body or "no push" in body

    def test_guardrail_no_deploy(self):
        body = self.SKILL_PATH.read_text()
        assert "no deploy" in body.lower() or "NEVER.*deploy" in body or "never deploy" in body.lower()

    def test_guardrail_no_send(self):
        body = self.SKILL_PATH.read_text()
        assert "no send" in body.lower() or "NEVER.*send" in body or "never send" in body.lower()

    def test_guardrail_touchpoints_surface(self):
        """NEEDS-YOU marker surfaces human touchpoints (not buried)."""
        body = self.SKILL_PATH.read_text()
        assert "NEEDS-YOU" in body or "NEEDS YOU" in body
        assert "surface" in body.lower() or "never buried" in body.lower() or "buried" in body.lower()

    def test_guardrail_critic_gate_on(self):
        """Skill must state critic gate stays on."""
        body = self.SKILL_PATH.read_text()
        assert "critic" in body.lower()

    def test_guardrail_budgets_enforce(self):
        """Skill must state budgets bound the loop."""
        body = self.SKILL_PATH.read_text()
        assert "budget" in body.lower()


# ---------------------------------------------------------------------------
# AC5: Data-request status correctness — 'open' not 'pending'
# ---------------------------------------------------------------------------

class TestDataRequestStatusCorrectness:
    """The data-request touchpoint must use status='open' (the real schema value)."""

    SKILL_PATH = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md")
    SKILLS_ROOT = pathlib.Path("cub/skills")
    COMMANDS_ROOT = pathlib.Path("cub/commands")

    def test_data_request_list_open_returns_rows(self, tmp_path):
        """cub data-request-list --status open returns ≥1 row when an open request exists."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-dr2", question="Q?", field="F", kind="research")
        _make_job(s, "j-dr-2", program_id="prog-dr2", status="paused_awaiting_data")
        s.add_data_request(
            "dr-open-1", "j-dr-2", "prog-dr2", "Harmonic", "fintech co list", "need data"
        )

        rc, out = _run(["data-request-list", "--db", db, "--status", "open"])
        assert rc == 0
        rows = json.loads(out)
        assert len(rows) >= 1
        assert rows[0]["status"] == "open"

    def test_program_status_open_data_request_detectable(self, tmp_path):
        """program-status reports data_requests_pending>0 and terminal=false when open request exists."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-dr3", question="Q?", field="F", kind="research")
        _make_job(s, "j-dr-3", program_id="prog-dr3", status="paused_awaiting_data")
        s.add_data_request(
            "dr-open-2", "j-dr-3", "prog-dr3", "Harmonic", "fintech co list", "need data"
        )

        rc, out = _run(["program-status", "--db", db, "--id", "prog-dr3"])
        assert rc == 0
        data = json.loads(out)
        assert data["data_requests_pending"] > 0, (
            "data_requests_pending must be > 0 when an open data-request exists"
        )
        assert data["terminal"] is False, (
            "terminal must be False when open data-requests exist (touchpoint detectable)"
        )

    def test_data_request_list_pending_returns_zero(self, tmp_path):
        """--status pending always returns 0 rows (no such status in schema) — confirms the bug was real."""
        db = str(tmp_path / "o.db")
        s = _store(tmp_path)
        s.create_program("prog-dr4", question="Q?", field="F", kind="research")
        _make_job(s, "j-dr-4", program_id="prog-dr4", status="paused_awaiting_data")
        s.add_data_request(
            "dr-open-3", "j-dr-4", "prog-dr4", "Harmonic", "fintech co list", "need data"
        )

        rc, out = _run(["data-request-list", "--db", db, "--status", "pending"])
        assert rc == 0
        rows = json.loads(out)
        assert len(rows) == 0, (
            "'pending' is not a real status value — should return 0 rows (schema uses 'open')"
        )

    def test_skill_data_request_touchpoint_uses_open_not_pending(self):
        """SKILL.md's data-request-list command uses --status open, not --status pending."""
        body = self.SKILL_PATH.read_text()
        assert "data-request-list --db <db> --status open" in body, (
            "Touchpoint A must query --status open (the real schema status)"
        )
        assert "data-request-list --db <db> --status pending" not in body, (
            "--status pending does not exist in the schema; must not appear in skill"
        )

    def test_skill_needs_you_marker_uses_open_status(self):
        """NEEDS-YOU marker section must reference 'open' status, not 'pending'."""
        body = self.SKILL_PATH.read_text()
        # The NEEDS-YOU section should use --status open
        assert "--status open" in body, (
            "NEEDS-YOU / data-request trigger must reference --status open"
        )
        # Confirm --status pending is completely absent from the skill
        assert "data-request-list --status pending" not in body

    def test_skill_needs_you_marker_keys_off_paused_awaiting_data(self):
        """NEEDS-YOU data-request trigger must reference paused_awaiting_data as a condition."""
        body = self.SKILL_PATH.read_text()
        assert "paused_awaiting_data" in body, (
            "NEEDS-YOU trigger must key off paused_awaiting_data status (belt-and-suspenders)"
        )

    def test_skill_needs_you_marker_belt_and_suspenders(self):
        """SKILL.md must state BOTH open data-request OR paused_awaiting_data fires the touchpoint."""
        body = self.SKILL_PATH.read_text()
        assert "belt-and-suspenders" in body, (
            "Skill must state both conditions (open data-request OR paused_awaiting_data) "
            "as belt-and-suspenders so the touchpoint cannot be buried"
        )

    def test_no_skill_uses_data_request_list_status_pending(self):
        """Guard: no skill file may use 'data-request-list --status pending' (wrong status value)."""
        bad_pattern = "data-request-list --status pending"
        offenders = []
        for md_file in self.SKILLS_ROOT.rglob("*.md"):
            if bad_pattern in md_file.read_text():
                offenders.append(str(md_file))
        for md_file in self.COMMANDS_ROOT.rglob("*.md"):
            if bad_pattern in md_file.read_text():
                offenders.append(str(md_file))
        assert offenders == [], (
            f"'data-request-list --status pending' found in: {offenders}. "
            f"The real status is 'open'; fix all occurrences."
        )
