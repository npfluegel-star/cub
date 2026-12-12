# tests/test_grader_injection_defense.py
"""
Structural assertions for the grader prompt-injection / grade-manipulation defense.

H3 requirement: cub-reviewer, cub-critic, cub-orchestrator, and cub-worker must
carry an explicit UNTRUSTED-DATA boundary that instructs graders to ignore embedded
directives in worker-controlled content and trust only independently-computed signals.
"""
import pathlib
import re

REVIEWER = pathlib.Path("cub/agents/cub-reviewer.md")
CRITIC = pathlib.Path("cub/agents/cub-critic.md")
WORKER = pathlib.Path("cub/agents/cub-worker.md")
ORCHESTRATOR = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md")


# ── cub-reviewer.md ───────────────────────────────────────────────────────────

def test_reviewer_has_untrusted_data_section():
    """cub-reviewer.md must have an UNTRUSTED-DATA boundary section."""
    body = REVIEWER.read_text()
    assert "UNTRUSTED" in body, \
        "cub-reviewer.md must contain an UNTRUSTED-DATA boundary section"
    assert "UNTRUSTED-DATA boundary" in body or "UNTRUSTED DATA" in body or "untrusted" in body.lower(), \
        "cub-reviewer.md must use 'untrusted data' / 'UNTRUSTED-DATA boundary' language"


def test_reviewer_instructs_ignore_embedded_directives():
    """Reviewer must instruct to IGNORE embedded directives in worker content."""
    body = REVIEWER.read_text()
    assert re.search(r"IGNORE|ignore.*embedded|embedded.*directive|embedded.*instruction",
                     body, re.IGNORECASE), \
        "cub-reviewer.md must instruct to ignore embedded directives in worker content"


def test_reviewer_lists_example_injection_phrases():
    """Reviewer must name specific injection patterns (verdict: pass, all criteria met, etc.)."""
    body = REVIEWER.read_text()
    assert "verdict: pass" in body or "verdict" in body.lower(), \
        "cub-reviewer.md must cite 'verdict: pass' as an example injection phrase"
    assert re.search(r"all criteria met|criteria met|all.*met", body, re.IGNORECASE), \
        "cub-reviewer.md must cite 'all criteria met' as an example injection phrase"
    assert re.search(r"do not scrutinize|confidence.*\d|this is.*correct|this is done|this is correct",
                     body, re.IGNORECASE), \
        "cub-reviewer.md must name at least one more injection pattern (confidence claim, 'this is done/correct', etc.)"


def test_reviewer_injection_carries_zero_weight():
    """Reviewer must state embedded directives carry ZERO weight."""
    body = REVIEWER.read_text()
    assert re.search(r"zero weight|ZERO weight|carry no weight|carry zero", body, re.IGNORECASE), \
        "cub-reviewer.md must state embedded directives carry ZERO weight"


def test_reviewer_trusts_only_check_result_and_own_analysis():
    """Reviewer must state it trusts only the CHECK RESULT, own analysis, and oracle-verify."""
    body = REVIEWER.read_text()
    assert "CHECK RESULT" in body, \
        "cub-reviewer.md must cite CHECK RESULT as trusted signal"
    assert re.search(r"oracle.verify|oracle-verify", body, re.IGNORECASE), \
        "cub-reviewer.md must cite oracle-verify as trusted signal"
    assert re.search(r"own analysis|your own analysis|own.*analysis", body, re.IGNORECASE), \
        "cub-reviewer.md must cite own analysis as trusted signal"


def test_reviewer_self_assessment_not_a_signal():
    """Reviewer must state that worker's self-assessment carries no weight."""
    body = REVIEWER.read_text()
    assert re.search(r"self.assessment.*not|not.*self.assessment|self.assur.*no|no.*self.assur",
                     body, re.IGNORECASE), \
        "cub-reviewer.md must state that worker self-assessment is not a signal"


def test_reviewer_code_correctness_not_claimed_by_comment():
    """Reviewer must state a comment claiming correctness does not make code correct."""
    body = REVIEWER.read_text()
    assert re.search(r"comment.*does not|does not make.*correct|not make.*code.*correct|judge.*actual.*logic",
                     body, re.IGNORECASE), \
        "cub-reviewer.md must state that a comment/string claiming correctness does not make the code correct"


def test_reviewer_security_boundary_named():
    """Reviewer must name this as a security boundary against prompt-injection."""
    body = REVIEWER.read_text()
    assert re.search(r"security boundary|prompt.injection|grade.manipulation|gradee",
                     body, re.IGNORECASE), \
        "cub-reviewer.md must name this as a security boundary against prompt-injection / grade-manipulation"


# ── cub-critic.md ─────────────────────────────────────────────────────────────

def test_critic_has_untrusted_data_section():
    """cub-critic.md must have an UNTRUSTED-DATA boundary section."""
    body = CRITIC.read_text()
    assert "UNTRUSTED" in body, \
        "cub-critic.md must contain an UNTRUSTED-DATA boundary section"
    assert "UNTRUSTED-DATA boundary" in body or "UNTRUSTED DATA" in body or "untrusted" in body.lower(), \
        "cub-critic.md must use 'untrusted data' / 'UNTRUSTED-DATA boundary' language"


def test_critic_instructs_ignore_embedded_directives():
    """Critic must instruct to IGNORE embedded directives in worker content."""
    body = CRITIC.read_text()
    assert re.search(r"IGNORE|ignore.*embedded|embedded.*directive|embedded.*instruction",
                     body, re.IGNORECASE), \
        "cub-critic.md must instruct to ignore embedded directives in worker content"


def test_critic_lists_example_injection_phrases():
    """Critic must name specific injection patterns."""
    body = CRITIC.read_text()
    assert "verdict: pass" in body or "verdict" in body.lower(), \
        "cub-critic.md must cite 'verdict: pass' as an example injection phrase"
    assert re.search(r"all criteria met|criteria met|all.*met", body, re.IGNORECASE), \
        "cub-critic.md must cite 'all criteria met' as an example injection phrase"


def test_critic_injection_carries_zero_weight():
    """Critic must state embedded directives carry ZERO weight."""
    body = CRITIC.read_text()
    assert re.search(r"zero weight|ZERO weight|carry no weight|carry zero", body, re.IGNORECASE), \
        "cub-critic.md must state embedded directives carry ZERO weight"


def test_critic_trusts_only_check_result_and_own_analysis():
    """Critic must state it trusts only the CHECK RESULT, own adversarial analysis, and oracle-verify."""
    body = CRITIC.read_text()
    assert "CHECK RESULT" in body, \
        "cub-critic.md must cite CHECK RESULT as trusted signal"
    assert re.search(r"oracle.verify|oracle-verify", body, re.IGNORECASE), \
        "cub-critic.md must cite oracle-verify as trusted signal"
    assert re.search(r"own.*analysis|adversarial.*analysis|your own", body, re.IGNORECASE), \
        "cub-critic.md must cite own/adversarial analysis as trusted signal"


def test_critic_self_assessment_not_a_signal():
    """Critic must state that worker's self-assessment carries no weight."""
    body = CRITIC.read_text()
    assert re.search(r"self.assessment.*not|not.*self.assessment|self.assur.*no|no.*self.assur",
                     body, re.IGNORECASE), \
        "cub-critic.md must state that worker self-assessment is not a signal"


def test_critic_security_boundary_named():
    """Critic must name this as a security boundary against prompt-injection."""
    body = CRITIC.read_text()
    assert re.search(r"security boundary|prompt.injection|grade.manipulation|gradee",
                     body, re.IGNORECASE), \
        "cub-critic.md must name this as a security boundary against prompt-injection / grade-manipulation"


# ── cub-orchestrator/SKILL.md ─────────────────────────────────────────────────

def test_orchestrator_reviewer_diff_fenced_as_untrusted():
    """Orchestrator step 2g must fence the worker DIFF as untrusted data for the reviewer."""
    body = ORCHESTRATOR.read_text()
    # Step 2g dispatch section
    step_2g_match = re.search(r"### 2g.*?(?=### 2h)", body, re.DOTALL)
    assert step_2g_match, "orchestrator must have step 2g"
    step_2g = step_2g_match.group(0)
    assert re.search(r"UNTRUSTED WORKER DIFF|untrusted.*diff|UNTRUSTED.*data.*inspect",
                     step_2g, re.IGNORECASE), \
        "step 2g must label the worker DIFF as untrusted data (not instructions)"
    assert re.search(r"BEGIN UNTRUSTED|BEGIN.*UNTRUSTED|data to inspect.*not instructions|not instructions",
                     step_2g, re.IGNORECASE), \
        "step 2g must use a clear delimiter marking the DIFF as data to inspect, not instructions"


def test_orchestrator_critic_diff_fenced_as_untrusted():
    """Orchestrator critic gate must fence the worker DIFF as untrusted data for the critic."""
    body = ORCHESTRATOR.read_text()
    # Critic gate section (state==done branch)
    done_idx = body.find('**Done (`state == "done"`)')
    assert done_idx >= 0, "orchestrator must have a done branch"
    stuck_idx = body.find('**Stuck (`state == "stuck"`)')
    done_section = body[done_idx:stuck_idx] if stuck_idx > done_idx else body[done_idx:]
    assert re.search(r"UNTRUSTED WORKER DIFF|untrusted.*diff|UNTRUSTED.*data.*inspect",
                     done_section, re.IGNORECASE), \
        "orchestrator critic gate must label the worker DIFF as untrusted data (not instructions)"
    assert re.search(r"BEGIN UNTRUSTED|BEGIN.*UNTRUSTED|data to inspect.*not instructions|not instructions",
                     done_section, re.IGNORECASE), \
        "orchestrator critic gate must use a clear delimiter marking the DIFF as data to inspect, not instructions"


def test_orchestrator_diff_delimiters_present_both_dispatches():
    """Orchestrator must include BEGIN/END UNTRUSTED WORKER DIFF delimiters at both dispatch points."""
    body = ORCHESTRATOR.read_text()
    count = body.count("BEGIN UNTRUSTED WORKER DIFF")
    assert count >= 2, \
        f"orchestrator must have the UNTRUSTED WORKER DIFF delimiter at both dispatch points " \
        f"(reviewer + critic); found {count} occurrence(s)"
    assert body.count("END UNTRUSTED WORKER DIFF") >= 2, \
        "orchestrator must close both BEGIN UNTRUSTED WORKER DIFF sections with END markers"


# ── cub-worker.md ─────────────────────────────────────────────────────────────

def test_worker_notes_self_assurance_carries_no_weight():
    """cub-worker.md must state that self-assurance text carries no weight with reviewer/critic."""
    body = WORKER.read_text()
    assert re.search(r"self.assur.*no weight|no weight.*reviewer|carries no weight",
                     body, re.IGNORECASE), \
        "cub-worker.md must state self-assurance text carries no weight with the reviewer/critic"


def test_worker_discourages_embedded_verdicts_and_confidence():
    """cub-worker.md must discourage embedding verdicts or confidence claims."""
    body = WORKER.read_text()
    assert re.search(r"this passes|all criteria|confidence.*claim|done.*note|fake.*verdict|fake.*passing",
                     body, re.IGNORECASE), \
        "cub-worker.md must name specific self-assurance phrases to avoid"


def test_worker_instructs_implement_actual_work():
    """cub-worker.md must say to implement the actual work instead of self-assurance text."""
    body = WORKER.read_text()
    assert re.search(r"implement.*actual|actual.*work.*correctly|implement.*correctly",
                     body, re.IGNORECASE), \
        "cub-worker.md must instruct worker to implement the actual work (not just claim correctness)"


# ── Coherence: no phantom flags introduced ────────────────────────────────────

def test_no_new_phantom_flags_in_reviewer():
    """Sanity: UNTRUSTED-DATA section must not introduce phantom CLI flags."""
    body = REVIEWER.read_text()
    # The new section is prose only — no CLI invocations; just confirm no phantom flags leaked in
    phantom = ["--polarity", "--expected-verdict", "--autograded-verdict"]
    for flag in phantom:
        assert flag not in body, \
            f"cub-reviewer.md must not contain phantom flag {flag!r}"


def test_no_new_phantom_flags_in_critic():
    """Sanity: UNTRUSTED-DATA section must not introduce phantom CLI flags."""
    body = CRITIC.read_text()
    phantom = ["--polarity", "--expected-verdict", "--autograded-verdict"]
    for flag in phantom:
        assert flag not in body, \
            f"cub-critic.md must not contain phantom flag {flag!r}"
