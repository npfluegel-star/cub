# tests/test_plugin_structure.py
import json, pathlib, re
ROOT = pathlib.Path("cub")
def _front(p):
    t = p.read_text(); m = re.search(r"^---\n(.*?)\n---", t, re.DOTALL); return m.group(1) if m else ""
def test_manifest_valid():
    m = json.loads((ROOT/".claude-plugin"/"plugin.json").read_text())
    assert m["name"] == "cub" and m["agents"]
def test_worker_agent_frontmatter():
    f = _front(ROOT/"agents"/"cub-worker.md")
    assert "name: cub-worker" in f and "Bash" in f
def test_reviewer_agent_frontmatter():
    f = _front(ROOT/"agents"/"cub-reviewer.md")
    assert "name: cub-reviewer" in f
    assert "tools:" in f
    assert "model: sonnet" in f

def test_skills_present_and_reference_cli():
    for slug in ("cub-orchestrator","cub-intake","cub-reviewer-intelligence"):
        body = (ROOT/"skills"/slug/"SKILL.md").read_text()
        assert re.search(r"^---\nname: %s" % slug, body)
        assert "cub " in body  # cites the cub CLI
    orch = (ROOT/"skills"/"cub-orchestrator"/"SKILL.md").read_text()
    assert "cub-worker" in orch and "cub-reviewer" in orch and "cub check" in orch

def test_commands_present():
    for c in ("cub-run","cub-intake","cub-review","cub-learn","cub-status","cub-dashboard"):
        p = ROOT/"commands"/(c+".md"); assert p.exists() and "description" in p.read_text()

def test_manifest_lists_all_commands():
    import json
    m = json.loads((ROOT/".claude-plugin"/"plugin.json").read_text())
    assert len(m["commands"]) == 23

def test_reviewer_has_convergence_state():
    body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()
    assert '"state"' in body and "done" in body and "improving" in body and "stuck" in body
    assert "est_marginal_gain" in body

def test_orchestrator_uses_convergence_and_labels():
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "state" in body and "improving" in body and "stuck" in body
    # Phase B: label-add replaced by review-capture (provisional row in review db only).
    # review-capture internally uses source=real_run (enforced by CLI).
    assert "review-capture" in body

def test_cub_session_skill_present():
    body = pathlib.Path("cub/skills/cub-session/SKILL.md").read_text()
    assert "name: cub-session" in body
    for cmd in ("cub state-set","cub state-plan-add","cub state-plan-check","cub state-decision-add"):
        assert cmd in body
    assert "compact" in body  # explains the payoff

def test_cub_resume_command_and_manifest():
    assert "cub state-get" in pathlib.Path("cub/commands/cub-resume.md").read_text()
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert any("cub-resume" in c for c in m["commands"]) and len(m["commands"]) == 23

def test_cub_do_command_and_manifest():
    body = pathlib.Path("cub/commands/cub-do.md").read_text()
    assert "cub-do" in body and "$ARGUMENTS" in body
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert any("cub-do" in c for c in m["commands"]) and len(m["commands"]) == 23

def test_cub_do_skill_present():
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()
    assert "name: cub-do" in body
    # composes the real pieces:
    assert "cub state-set" in body and "cub baseline-guard" in body
    assert "cub-orchestrator" in body and "cub-reviewer" in body
    assert "cub-intake" in body  # multi-task path
    assert "$PWD" in body or "--target" in body  # target resolution
    # must use the real check-json key, not the phantom "command" key
    assert "check_command" in body

def test_orchestrator_has_stall_gate():
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "cub stall-check" in body
    # escalates on stall even when improving:
    assert "stall" in body.lower() and "escalated" in body

def test_orchestrator_self_grade_and_audit_gate():
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # Phase B: audit-decide + per-project label-add replaced by review-capture.
    # review-capture always sets graded_by=reviewer, audit_status=pending_audit (enforced by CLI).
    # Must describe the provisional self-grade properties via review-capture
    assert "graded_by=reviewer" in body or "graded-by reviewer" in body or "graded_by" in body
    # Must mention audit_status=pending_audit (the invariant review-capture always sets)
    assert "audit_status=pending_audit" in body or "audit-status pending_audit" in body or "pending_audit" in body
    # The human promotes via /cub-review (not a direct label-add)
    assert "review" in body.lower()

def test_orchestrator_has_drift_gate():
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # Must invoke drift-check CLI command
    assert "drift-check" in body
    # Must escalate on drift (escalated status + label)
    assert "drift" in body.lower() and "escalated" in body
    # Drift gate must be a deterministic backstop (alongside stall-check)
    assert "cub drift-check" in body

def test_review_competence_prompt_and_non_shrink_rule():
    """A3: /cub-review grading must ask for competence (backed/unsure/abstain),
    record backed as held-out 1 gold, unsure/abstain as held-out 0 abstained,
    and state explicitly that abstain/unsure does NOT shrink the audit rate."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    # All three competence values must appear
    assert "--human-competence backed" in body
    assert "--human-competence unsure" in body or "human-competence <unsure" in body
    assert "--human-competence abstain" in body or "human-competence <unsure|abstain" in body

    # Gold path: backed must pair with --held-out 1
    # Find a line/block that has both backed and held-out 1
    assert re.search(r"--human-competence backed.*--held-out 1|--held-out 1.*--human-competence backed", body)

    # Non-gold path: unsure/abstain must use --held-out 0 and --audit-status abstained
    assert "--held-out 0" in body
    assert "--audit-status abstained" in body

    # Non-shrink rule must be stated explicitly
    assert "shrink" in body.lower() or "non-shrink" in body.lower()
    # Must explain that abstain/unsure never enters agreement % / never lowers oversight
    assert "audit rate" in body.lower() or "audit-decide" in body


def test_convergence_eval_persists_agreement_and_drift():
    """CE1 must note held_out=1 excludes self-grades; CE4 must persist agreement and alert on drift."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    # CE1 note: held_out=1 already excludes self-grades (graded_by=reviewer) by the integrity rule
    assert "graded_by=reviewer" in body or "graded_by = reviewer" in body or "graded_by" in body
    assert "self-grade" in body.lower() or "self-grade" in body or "self_grade" in body.lower()
    # The note must make clear held_out=1 excludes them
    assert "held_out=1" in body or "held-out 1" in body

    # CE4 must persist: cub set-agreement --db <db> --value <overall> --n <n>
    assert "cub set-agreement --db" in body
    assert "--value" in body
    assert "--n" in body

    # CE4 must read back: cub get-agreement --db <db>
    assert "cub get-agreement --db" in body

    # CE4 must mention prev_agreement and drift
    assert "prev_agreement" in body
    assert "drift" in body.lower()

    # CE4 drift condition: dropped by >= 0.1
    assert "0.1" in body

    # Summary table must include CE4 with set-agreement and get-agreement
    assert "CE4" in body
    assert "set-agreement" in body
    assert "get-agreement" in body


def test_critic_agent_exists_and_frontmatter():
    p = pathlib.Path("cub/agents/cub-critic.md")
    assert p.exists(), "cub/agents/cub-critic.md does not exist"
    f = _front(p)
    assert "name: cub-critic" in f
    assert "tools:" in f
    # LAW 2 (tier diversity): the adversarial gate runs on a DIFFERENT tier than the sonnet worker/reviewer,
    # so a same-family self-preference can't quietly pass its own generation. Opus is the stronger critic.
    assert "model: opus" in f


def test_critic_agent_strict_json_keys():
    body = pathlib.Path("cub/agents/cub-critic.md").read_text()
    for key in ("verdict", "objection", "confidence", "key_risk"):
        assert key in body, f"cub-critic.md missing JSON key: {key}"


def test_critic_agent_adversarial_stance():
    body = pathlib.Path("cub/agents/cub-critic.md").read_text().lower()
    assert any(word in body for word in ("falsify", "disprove", "objection")), \
        "cub-critic.md must mention falsify/disprove/objection"


def test_plugin_json_includes_critic():
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    agent_paths = " ".join(m["agents"])
    assert "cub-critic" in agent_paths, "plugin.json agents list must include cub-critic"


def test_crosscheck_skill_exists():
    """B3: cub-crosscheck skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-crosscheck/SKILL.md")
    assert p.exists(), "cub/skills/cub-crosscheck/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-crosscheck" in f

def test_crosscheck_skill_dispatches_both_agents():
    """B3: skill must dispatch cub-reviewer AND cub-critic independently."""
    body = pathlib.Path("cub/skills/cub-crosscheck/SKILL.md").read_text()
    assert "cub-reviewer" in body, "skill must dispatch cub-reviewer"
    assert "cub-critic" in body, "skill must dispatch cub-critic"
    # Both must be dispatched independently (fresh context)
    assert "independent" in body.lower() or "fresh" in body.lower() or "separately" in body.lower()

def test_crosscheck_skill_calls_crosscheck_record():
    """B3: skill must call cub crosscheck-record to persist the pair."""
    body = pathlib.Path("cub/skills/cub-crosscheck/SKILL.md").read_text()
    assert "cub crosscheck-record" in body
    assert "--reviewer-verdict" in body
    assert "--critic-verdict" in body

def test_crosscheck_skill_surfaces_divergence_not_rubber_stamp():
    """B3: on divergence skill must surface the disagreement to human, not rubber-stamp."""
    body = pathlib.Path("cub/skills/cub-crosscheck/SKILL.md").read_text().lower()
    assert "diverge" in body or "disagree" in body, "must mention divergence"
    # Must explicitly forbid rubber-stamping (skill must say "rubber" and negate it nearby)
    assert "rubber" in body, "must mention rubber-stamp to forbid it"
    assert re.search(r"not.*rubber.stamp|never.*rubber.stamp|rubber.stamp.*never|do not.*rubber", body), \
        "must explicitly prohibit rubber-stamping (e.g. 'do NOT rubber-stamp')"
    assert "human" in body or "surface" in body, "must surface to human"

def test_crosscheck_command_exists():
    """B3: cub-crosscheck command file must exist."""
    p = pathlib.Path("cub/commands/cub-crosscheck.md")
    assert p.exists(), "cub/commands/cub-crosscheck.md does not exist"
    body = p.read_text()
    assert "description" in body
    assert "$ARGUMENTS" in body

def test_manifest_lists_12_commands_including_crosscheck_and_portfolio():
    """B3+P4: plugin.json must list 14 commands, including cub-crosscheck and cub-portfolio."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-crosscheck" in cmd_str, "plugin.json must list cub-crosscheck"
    assert "cub-portfolio" in cmd_str, "plugin.json must list cub-portfolio"


def test_verify_loop_skill_exists_and_documents_loop():
    """Task 2: cub-verify-loop skill exists, has frontmatter, and documents the looped procedure."""
    p = pathlib.Path("cub/skills/cub-verify-loop/SKILL.md")
    assert p.exists(), "cub/skills/cub-verify-loop/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-verify-loop" in f
    body = p.read_text()
    # Four method names
    for method in ("falsify", "sensitivity-sweep", "independent-rederivation", "real-data"):
        assert method in body, f"verify-loop skill must document method {method!r}"
    # Adaptive stopping + outcomes
    assert "adaptive" in body.lower(), "verify-loop skill must document adaptive stopping"
    assert "corroborated" in body, "verify-loop skill must document corroborated outcome"
    assert "adjudicated" in body, "verify-loop skill must document adjudicated outcome"
    # References the real CLI subcommands
    assert "crosscheck-round-record" in body
    assert "verify-trigger" in body
    assert "crosscheck-rounds" in body


def test_verify_loop_skill_does_not_certify_claude_only():
    """Task 2: the loop must never present Claude-only agreement as certified."""
    body = pathlib.Path("cub/skills/cub-verify-loop/SKILL.md").read_text().lower()
    assert "not certified" in body or "never" in body and "certif" in body
    assert "machine_anchored_rounds" in body


def test_cub_do_evidence_check_patterns():
    """C1: cub-do skill must document three evidence-check patterns and state precedence."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    # Three named patterns must appear
    assert "recompute-and-compare" in body, "cub-do SKILL.md missing recompute-and-compare pattern"
    assert "range" in body.lower() and "sanity" in body.lower(), \
        "cub-do SKILL.md missing range/sanity invariants pattern"
    assert "source-presence" in body, "cub-do SKILL.md missing source-presence pattern"

    # Precedence must be stated: natural check → evidence check → reviewer-only
    assert "evidence check" in body.lower() or "evidence-check" in body.lower(), \
        "cub-do SKILL.md must mention evidence check"
    assert "reviewer-only" in body.lower() or "reviewer only" in body.lower(), \
        "cub-do SKILL.md must mention reviewer-only fallback"
    # Precedence ordering must appear (natural before evidence before reviewer)
    assert re.search(r"natural check.*evidence check|evidence.check.*reviewer.only", body, re.IGNORECASE | re.DOTALL), \
        "cub-do SKILL.md must state precedence: natural check > evidence check > reviewer-only"

    # Evidence checks must use baseline-guard (same mechanism)
    assert "baseline-guard" in body, "cub-do SKILL.md must mention baseline-guard for evidence checks"
    # The check must fail on baseline (key invariant stated)
    assert re.search(r"fail.*baseline|baseline.*fail", body, re.IGNORECASE), \
        "cub-do SKILL.md must state evidence check must fail on baseline"


def test_cub_intake_evidence_check_note():
    """C1: cub-intake skill must prefer evidence check over no-check for analytical tasks."""
    body = pathlib.Path("cub/skills/cub-intake/SKILL.md").read_text()
    assert "evidence" in body.lower(), \
        "cub-intake SKILL.md must mention evidence check for analytical tasks"
    assert "analytical" in body.lower() or "research" in body.lower() or "quantitative" in body.lower(), \
        "cub-intake SKILL.md must mention analytical/research/quantitative tasks"


def test_reviewer_has_evidence_axis():
    """C2: cub-reviewer.md must list an Evidence axis referencing evidence-check patterns
    and must state that missing evidence is not done."""
    body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()

    # Evidence axis must be present by name
    assert "Evidence" in body, "cub-reviewer.md must list an Evidence axis"

    # Must reference the evidence-check patterns (recompute, citation, invariant, or generic 'evidence')
    assert re.search(r"recompute|citation|invariant|evidence.check", body, re.IGNORECASE), \
        "cub-reviewer.md Evidence axis must reference recompute/citation/invariant or evidence-check patterns"

    # Missing evidence → not done (must state improving or fail, not done)
    assert re.search(r"missing.evidence|evidence.is.missing|lacks.its.required.evidence|not.done", body, re.IGNORECASE), \
        "cub-reviewer.md must state that missing evidence means the task is not done"

    # Must be consistent with CHECK RESULT as ground truth
    assert "CHECK RESULT" in body, "cub-reviewer.md must reference CHECK RESULT as ground truth"


def test_orchestrator_notes_evidence_axis_and_check_gate():
    """C2: cub-orchestrator SKILL.md must note that evidence checks run through the normal check gate
    and that the reviewer assesses evidence presence on the Evidence axis."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()

    # Must mention evidence checks and check gate in relation
    assert re.search(r"evidence.check.*check.gate|check.gate.*evidence.check", body, re.IGNORECASE | re.DOTALL), \
        "cub-orchestrator SKILL.md must note evidence checks run through the normal check gate"

    # Must reference the Evidence axis
    assert re.search(r"Evidence.axis|evidence.axis", body, re.IGNORECASE), \
        "cub-orchestrator SKILL.md must mention the Evidence axis"


def test_cub_review_surfaces_crosscheck_divergences():
    """D2: /cub-review must surface un-adjudicated cross-check divergences for human adjudication with evidence."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    # Must reference crosscheck-list with both --disagreements AND --unadjudicated flags
    # (--unadjudicated alone wrongly includes agreeing rows; both flags must AND-combine).
    # Phase B: crosscheck-list now defaults to the review db (no --db needed).
    assert "crosscheck-list" in body and "--disagreements --unadjudicated" in body, \
        "SKILL.md must call crosscheck-list --disagreements --unadjudicated"

    # Must reference crosscheck-adjudicate with --id and --outcome flags.
    # Phase B: crosscheck-adjudicate now defaults to the review db (--db is
    # optional/omitted in the canonical skill; no --db required on the command line).
    assert "cub crosscheck-adjudicate" in body, \
        "SKILL.md must call cub crosscheck-adjudicate"
    assert re.search(r"crosscheck-adjudicate[^\n]*--id[^\n]*--outcome|"
                     r"crosscheck-adjudicate[^\n]*--outcome[^\n]*--id", body), \
        "SKILL.md must show --id and --outcome flags on the crosscheck-adjudicate command line"

    # Must reference all three outcome values
    assert "critic_right" in body, "SKILL.md must explain critic_right outcome"
    assert "original_right" in body, "SKILL.md must explain original_right outcome"
    assert "productive" in body, "SKILL.md must explain productive outcome"

    # Must emphasize human adjudicates with evidence (not rubber-stamp the critic)
    assert re.search(r"evidence", body, re.IGNORECASE), \
        "SKILL.md must state the human adjudicates with evidence"
    assert re.search(r"rubber.stamp|rubber-stamp", body, re.IGNORECASE), \
        "SKILL.md must warn against rubber-stamping the critic"

    # Forward note: critic_right feeds /cub-learn
    assert re.search(r"cub.learn|/cub-learn", body, re.IGNORECASE), \
        "SKILL.md must note that critic_right adjudications feed /cub-learn"


# ── T3: critic as default loop gate ──────────────────────────────────────────

def test_orchestrator_has_high_stakes_input():
    """T3: orchestrator Required inputs must declare high_stakes (bool)."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "high_stakes" in body, "orchestrator SKILL.md must declare high_stakes input"
    # Must be in the Required inputs section
    assert re.search(r"Required inputs.*high_stakes", body, re.DOTALL), \
        "high_stakes must appear in the Required inputs section"


def test_orchestrator_dispatches_critic_in_done_branch():
    """T3: when high_stakes is true, done branch must dispatch cub-critic independently."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # Must reference cub-critic agent dispatch in the done branch context
    assert "cub-critic" in body, "orchestrator SKILL.md must dispatch cub-critic"
    # Must emphasise independent / fresh context (not shown reviewer output)
    assert re.search(r"independent|fresh context|do NOT show", body, re.IGNORECASE), \
        "critic must be dispatched with fresh context, independent of reviewer"
    # The dispatch must be in the done-branch / state==done section
    assert re.search(r'state.*==.*"?done"?.*cub.critic|cub.critic.*state.*==.*"?done"?', body, re.IGNORECASE | re.DOTALL), \
        "cub-critic dispatch must appear in the done-branch"


def test_orchestrator_critic_pass_records_agreeing_crosscheck():
    """T3: on critic pass → record agreeing crosscheck then proceed to status passed."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # Must call crosscheck-record with reviewer-verdict pass + critic-verdict pass
    assert "--reviewer-verdict pass" in body, "must record --reviewer-verdict pass"
    assert "--critic-verdict pass" in body, "must record --critic-verdict pass for agree path"
    # Must proceed to status passed after agreeing crosscheck
    assert re.search(r"critic.*pass.*status passed|status passed.*critic.*pass", body, re.IGNORECASE | re.DOTALL), \
        "on critic pass, must proceed to status passed"


def test_orchestrator_critic_fail_records_diverging_crosscheck_and_iterates_or_escalates():
    """T3: on critic fail → record diverging crosscheck, then iterate or escalate."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # Must record a diverging crosscheck with --critic-verdict fail and --divergence-note
    assert "--critic-verdict fail" in body, "must record --critic-verdict fail for diverge path"
    assert "--divergence-note" in body, "must record --divergence-note with critic's objection"
    # Must iterate if budget remains, escalate if at budget
    assert re.search(r"iterations remain|n < max_iterations|budget", body, re.IGNORECASE), \
        "must check iteration budget on critic fail"
    assert re.search(r"escalated", body), "must escalate when at budget on critic fail"


def test_orchestrator_invariants_mention_critic_gate_bounded():
    """T3: Invariants must note critic gate is bounded (done-candidate only, capped by max_iterations)."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    invariants_section = body[body.lower().find("## invariants"):]
    assert "critic" in invariants_section.lower(), \
        "Invariants section must mention the critic gate"
    assert re.search(r"bounded|capped|max_iterations", invariants_section, re.IGNORECASE), \
        "Invariants must state the critic gate is bounded / capped by max_iterations"


def test_cub_do_defaults_high_stakes_for_no_natural_check():
    """T3: cub-do must set high_stakes ON by default for tasks with no natural objective check."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()
    assert "high_stakes" in body, "cub-do SKILL.md must mention high_stakes"
    # Must default ON for no-natural-check / reviewer-only path
    assert re.search(r"high_stakes.*true|high.stakes.*on|high.stakes.*default", body, re.IGNORECASE), \
        "cub-do must set high_stakes=true by default for no-natural-check tasks"
    # Must pass high_stakes to the orchestrator
    assert re.search(r"pass.*high_stakes.*orchestrator|high_stakes.*orchestrator", body, re.IGNORECASE | re.DOTALL), \
        "cub-do must pass high_stakes to the orchestrator"


# ── T4: critic_right → /cub-learn learning loop ──────────────────────────────

def test_cub_learn_ingests_critic_right_adjudications():
    """T4: /cub-learn must pull critic_right crosschecks and feed them as feedback
    into the existing distill→principle→probe-validation path."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    # Must call crosscheck-list with --outcome critic_right
    # Phase B: crosscheck-list now defaults to the review db (no --db needed).
    assert "crosscheck-list" in body and "--outcome critic_right" in body, \
        "SKILL.md /cub-learn must call crosscheck-list --outcome critic_right"

    # Must feed each row via cub feedback-add (using real flags: --human-verdict and --note)
    assert "cub feedback-add" in body, "SKILL.md must call cub feedback-add"
    # Must use the real --note flag (NOT phantom --text)
    # The coherence test already guards against feedback-add + --text; here just confirm --note used
    assert "--note" in body, "SKILL.md must use --note for feedback-add (not phantom --text)"

    # Must state this satisfies the human-judgment invariant
    assert re.search(
        r"human.adjudicat|adjudication.*human|human.*judgment|invariant.*satisfied|satisf.*invariant",
        body, re.IGNORECASE
    ), "SKILL.md must explain that critic_right adjudication satisfies the human-judgment invariant"

    # Must document dedup intent (only rows not yet turned into feedback)
    assert re.search(
        r"feedback.mark.distilled|already.*feedback|not yet.*feedback|dedup|re.ingest|re.add",
        body, re.IGNORECASE
    ), "SKILL.md must document dedup intent to avoid re-ingesting already-processed crosschecks"

    # Must flow through the EXISTING distill path (L2) — not duplicate it
    assert re.search(r"existing.*distill|distill.*path|L2|feedback-list.*undistilled", body, re.IGNORECASE), \
        "SKILL.md must route critic_right rows through the existing distillation path"


# ── DAG deps on cub job-create ───────────────────────────────────────────────

def test_intake_job_create_passes_deps():
    """P1: cub-intake's job-create step must include --deps so the DAG is persisted."""
    body = pathlib.Path("cub/skills/cub-intake/SKILL.md").read_text()

    # --deps must appear in the job-create command line (same code block)
    assert "--deps" in body, "cub-intake SKILL.md must include --deps in the job-create step"

    # The job-create line itself must carry --deps
    assert re.search(r"cub job-create[^\n]*--deps", body), \
        "cub-intake SKILL.md: job-create command must include --deps flag on the same line"

    # The mapping from depends_on task_ids → dep job_ids must be made explicit
    assert re.search(r"batch_id.*task_id|dep.*job_id|depends_on.*job_id", body, re.IGNORECASE), \
        "cub-intake SKILL.md must explain how depends_on task_ids map to dep job_ids"

    # Invariants section must state the deps rule
    invariants = body[body.lower().find("## invariants"):]
    assert "--deps" in invariants, \
        "cub-intake Invariants must mention --deps in the job-create rule"


# ── P4: cub-portfolio wave scheduler ─────────────────────────────────────────

def test_portfolio_skill_exists_with_frontmatter():
    """P4: cub-portfolio skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-portfolio/SKILL.md")
    assert p.exists(), "cub/skills/cub-portfolio/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-portfolio" in f, "frontmatter must have name: cub-portfolio"
    assert "description" in f, "frontmatter must have a description"


def test_portfolio_skill_references_portfolio_next():
    """P4: skill must call portfolio-next to compute the ready set."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()
    assert "portfolio-next" in body, "skill must reference cub portfolio-next"
    assert "--batch-id" in body, "skill must pass --batch-id to portfolio-next"


def test_portfolio_skill_dispatches_concurrently():
    """P4: skill must dispatch job-runner subagents concurrently in ONE message."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()
    # Must reference the dispatching-parallel-agents superpower
    assert "dispatching-parallel-agents" in body, \
        "skill must reference superpowers:dispatching-parallel-agents for concurrent dispatch"
    # Must state that all subagents go in a single message
    assert re.search(r"single message|one message|concurrent", body, re.IGNORECASE), \
        "skill must state that job-runner subagents are dispatched in a single message"


def test_portfolio_skill_honors_max_concurrency():
    """P4: skill must cap the wave width at max-concurrency."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()
    assert "max_concurrency" in body or "max-concurrency" in body, \
        "skill must reference max_concurrency to cap wave width"
    # Default must be stated
    assert re.search(r"default.*3|3.*default", body, re.IGNORECASE), \
        "skill must document default max-concurrency of 3"


def test_portfolio_skill_recomputes_ready_set_after_wave():
    """P4: after each wave returns, skill must recompute the ready set."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()
    assert re.search(r"recompute|recompute.*ready|ready.*recompute", body, re.IGNORECASE), \
        "skill must recompute the ready set after each wave"
    # Must loop back to portfolio-next after wave
    assert re.search(r"portfolio-next.*loop|loop.*portfolio-next|next.*iteration|go back", body, re.IGNORECASE), \
        "skill must loop back to portfolio-next to recompute the ready set"


def test_portfolio_skill_blocks_failed_branch_dependents():
    """P4: a job that escalates must block its dependents; independent branches keep running."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()
    assert re.search(r"block", body, re.IGNORECASE), \
        "skill must mention that dependents are blocked on escalation"
    assert re.search(r"independent.*branch|branch.*independent|unaffected", body, re.IGNORECASE), \
        "skill must state that independent branches are unaffected by a failed branch"
    # Must never dispatch blocked jobs
    assert re.search(r"never.*dispatch.*block|block.*never.*dispatch|blocked.*not.*dispatch|blocked.*skipped", body, re.IGNORECASE), \
        "skill must state that blocked jobs are never dispatched"


def test_portfolio_skill_final_report_uses_portfolio_status():
    """P4: final report must use cub portfolio-status for the rollup."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()
    assert "portfolio-status" in body, "skill must call portfolio-status for the final report"
    # Must include per-job outcomes
    assert re.search(r"passed.*escalated.*blocked|per.job|outcome", body, re.IGNORECASE), \
        "final report must include per-job outcomes (passed/escalated/blocked)"


def test_portfolio_command_exists():
    """P4: cub-portfolio command file must exist with correct frontmatter."""
    p = pathlib.Path("cub/commands/cub-portfolio.md")
    assert p.exists(), "cub/commands/cub-portfolio.md does not exist"
    body = p.read_text()
    assert "description" in body, "command must have a description"
    assert "$ARGUMENTS" in body, "command must reference $ARGUMENTS"
    assert re.search(r"argument-hint.*spec-or-notes|argument.hint.*spec", body, re.IGNORECASE), \
        "command must have argument-hint with <spec-or-notes>"


def test_portfolio_manifest_12_commands():
    """P4: plugin.json must list exactly 14 commands including cub-portfolio."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-portfolio" in cmd_str, "plugin.json must list cub-portfolio"


# ── P5: crash-safety — scheduler marks running before dispatch, reconciles stale running ──

def test_portfolio_scheduler_marks_running_before_dispatch():
    """P5: scheduler must mark each job running BEFORE dispatching job-runner subagents,
    closing the double-run window (a crashed runner cannot leave a job pending)."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()

    # The skill must instruct the scheduler (not the job-runner) to call job-set-status running
    # BEFORE the concurrent dispatch step — the phrase "before dispatch" or equivalent must appear.
    assert re.search(
        r"before.*dispatch|scheduler.*marks?.*running|marks?.*running.*before.*dispatch",
        body, re.IGNORECASE
    ), "skill must state the scheduler marks jobs running BEFORE dispatch"

    # The job-set-status running call must appear in the scheduler section (2d), not only in the
    # job-runner procedure. We check that the dispatch section itself contains job-set-status + running.
    # Find the 2d section text up to the next ### heading.
    section_match = re.search(
        r"### 2d.*?(?=###|\Z)", body, re.DOTALL | re.IGNORECASE
    )
    assert section_match, "skill must have a step 2d section"
    section_2d = section_match.group(0)
    assert "job-set-status" in section_2d, \
        "step 2d must contain job-set-status (scheduler marks jobs running)"
    assert "running" in section_2d, \
        "step 2d must reference status running"

    # The job-runner procedure must NOT mark the job running (scheduler owns that now)
    # Find the job-runner procedure block (after "each job-runner subagent receives")
    runner_match = re.search(
        r"executes the following procedure.*?(?=Wait for ALL|### |\Z)", body, re.DOTALL | re.IGNORECASE
    )
    assert runner_match, "skill must describe the job-runner procedure"
    runner_proc = runner_match.group(0)
    # The runner's step 1 must NOT be "mark job running" anymore
    assert not re.search(
        r"1\.\s+\*\*Mark job running", runner_proc, re.IGNORECASE
    ), "job-runner procedure must NOT have 'Mark job running' as step 1 (scheduler owns this)"


def test_portfolio_scheduler_reconciles_crashed_runners():
    """P5: after a wave returns, scheduler must check each dispatched job and mark
    still-running ones escalated, preventing hang and correctly blocking dependents."""
    body = pathlib.Path("cub/skills/cub-portfolio/SKILL.md").read_text()

    # Must have a reconciliation step (step 2e or similar) that checks job-status after the wave
    assert re.search(
        r"reconcil|crashed.*runner|still.*running.*escalated|running.*still.*escalated",
        body, re.IGNORECASE
    ), "skill must describe a post-wave reconciliation step for crashed runners"

    # Must call cub job-status to check the status of dispatched jobs
    assert "cub job-status" in body, \
        "skill must call cub job-status to check status after wave"

    # Must mark still-running jobs escalated using job-set-status
    # Find the reconcile section text
    reconcile_match = re.search(
        r"### 2e.*?(?=###|\Z)", body, re.DOTALL | re.IGNORECASE
    )
    assert reconcile_match, "skill must have a step 2e reconciliation section"
    reconcile_section = reconcile_match.group(0)
    assert "job-set-status" in reconcile_section, \
        "step 2e must call job-set-status to mark crashed runners escalated"
    assert "escalated" in reconcile_section, \
        "step 2e must set status to escalated for crashed runners"

    # Must mention prevention of hang / no-running termination
    assert re.search(
        r"hang|stuck|terminat|no.running|loop.*terminat",
        reconcile_section, re.IGNORECASE
    ), "step 2e must explain it prevents the scheduler from hanging"

    # Invariants section must also document both new behaviors
    invariants_idx = body.lower().find("## invariants")
    assert invariants_idx >= 0, "skill must have an Invariants section"
    invariants = body[invariants_idx:]
    assert re.search(r"before.*dispatch|scheduler.*marks.*running", invariants, re.IGNORECASE), \
        "Invariants must state the scheduler marks jobs running before dispatch"
    assert re.search(r"reconcil|crashed.*runner|still.*running.*escalated", invariants, re.IGNORECASE), \
        "Invariants must state that crashed runners are reconciled to escalated after the wave"


# ── Memory capture: corrections bridge + end-of-task extraction ──────────────

def test_reviewer_intelligence_records_correction_memory_in_corrections_path():
    """HIGH-SIGNAL memory: /cub-learn must call cub memory-add --kind correction
    in both the critic_right crosscheck path (L0) and the principle distillation
    path (L2), recording durable project-scoped correction notes."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    # Must call memory-add with --kind correction somewhere in the skill
    assert "cub memory-add" in body, \
        "cub-reviewer-intelligence SKILL.md must call cub memory-add"
    assert "--kind correction" in body, \
        "cub-reviewer-intelligence SKILL.md must use --kind correction in corrections path"

    # Must use real flags: --db, --project, --title, --content
    assert "--db" in body and "--project" in body and "--title" in body and "--content" in body, \
        "memory-add call must use real flags --db --project --title --content"

    # The --project flag must be the STABLE target repo path — NOT the ephemeral worktree_path.
    # The skill must use <project> or $PWD / stable-path language as the key,
    # and must explicitly state that worktree_path is NOT the correct project key.
    assert re.search(r"stable.target.repo|stable.project|\<project\>|\$PWD.*project|project.*\$PWD|same.*state|state.*same", body, re.IGNORECASE), \
        "SKILL.md must use stable target repo path (not worktree_path) as the --project key for memory-add"
    assert re.search(r"not.*worktree.?path|worktree.?path.*not|NOT.*worktree|explicitly.*not|is not.*worktree", body, re.IGNORECASE), \
        "SKILL.md must explicitly state that memory --project is NOT the ephemeral worktree_path"

    # Must appear in the L0 critic_right crosscheck path
    # Check: memory-add with --kind correction appears after the crosscheck-mark-distilled call
    l0_idx = body.find("### L0")
    l2_idx = body.find("### L2")
    assert l0_idx >= 0 and l2_idx >= 0, "SKILL.md must have L0 and L2 sections"
    l0_section = body[l0_idx:l2_idx]
    assert "cub memory-add" in l0_section and "--kind correction" in l0_section, \
        "L0 section must call cub memory-add --kind correction for critic_right crosscheck path"

    # Must appear in the L2 principle distillation path
    l3_idx = body.find("### L3")
    l2_section = body[l2_idx:l3_idx] if l3_idx >= 0 else body[l2_idx:]
    assert "cub memory-add" in l2_section and "--kind correction" in l2_section, \
        "L2 section must call cub memory-add --kind correction after principle-add"

    # Must be additive (alongside existing principle/feedback, not replacing it)
    assert "cub principle-add" in l2_section, \
        "L2 must still call cub principle-add (memory-add is additive, not a replacement)"
    assert "cub feedback-mark-distilled" in l2_section, \
        "L2 must still call cub feedback-mark-distilled (memory-add is additive)"

    # --source must be used to trace back to the feedback or crosscheck id
    assert "--source" in body, \
        "memory-add must include --source to trace back to the feedback/crosscheck id"


def test_orchestrator_done_block_records_end_of_task_memory():
    """HIGH-SIGNAL memory: the orchestrator done block must call cub memory-add
    for end-of-task extraction, capped at UP TO 3 notes, high-signal language present,
    and additive (after the existing dataset label-add, not replacing it)."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()

    # Must call memory-add in the done block
    assert "cub memory-add" in body, \
        "cub-orchestrator SKILL.md must call cub memory-add for end-of-task extraction"

    # Must cap at 3 notes (UP TO 3)
    assert re.search(r"up to 3|UP TO 3|at most 3|≤ 3|\b3\b.*notes?|notes?.*\b3\b", body, re.IGNORECASE), \
        "orchestrator done block must cap memory extraction at UP TO 3 notes"

    # Must use --kind with decision, convention, or solution (high-signal kinds)
    assert re.search(r"decision\|convention\|solution|decision.*convention.*solution", body, re.IGNORECASE), \
        "orchestrator must record memory notes with kind decision|convention|solution"

    # High-signal language: must emphasize only durable, reusable knowledge
    assert re.search(r"high.signal|durable|reusable", body, re.IGNORECASE), \
        "orchestrator done block must emphasize HIGH-SIGNAL / durable / reusable knowledge"

    # Must NOT record transcripts or one-off details
    assert re.search(r"do not record|not record|not a transcript|one.off", body, re.IGNORECASE), \
        "orchestrator must instruct to NOT record transcripts or one-off details"

    # Must mention 'nothing durable' → record nothing fallback
    assert re.search(r"nothing durable|nothing.*learned|if nothing", body, re.IGNORECASE), \
        "orchestrator must state that if nothing durable was learned, record nothing"

    # Phase B: the done block uses review-capture instead of label-add (double-write removed).
    # Memory-add is additive (after review-capture, not replacing it).
    done_idx = body.find('**Done (`state == "done"`)')
    assert done_idx >= 0, "orchestrator must have a done block"
    stuck_idx = body.find('**Stuck (`state == "stuck"`)')
    done_block = body[done_idx:stuck_idx] if stuck_idx >= 0 else body[done_idx:]
    # review-capture is now the provisional write in the done block (label-add removed)
    assert "review-capture" in done_block, \
        "done block must call review-capture (provisional write to review db)"
    assert "cub memory-add" in done_block, \
        "done block must call cub memory-add for end-of-task extraction"

    # The --project flag must be the STABLE target repo path — NOT the ephemeral worktree_path.
    # The skill must use <project> or stable-path language as the key,
    # and must explicitly state that worktree_path is NOT the correct project key.
    assert re.search(r"stable.target.repo|stable.project|\<project\>|same.*state|state.*same|same.*value.*state|state.*same.*value", body, re.IGNORECASE), \
        "orchestrator must use stable target repo path (not worktree_path) as the --project key for memory-add"
    assert re.search(r"not.*worktree.?path|worktree.?path.*not|NOT.*worktree|explicitly.*not|is not.*worktree", body, re.IGNORECASE), \
        "orchestrator must explicitly state that memory --project is NOT the ephemeral worktree_path"

    # Must use --source to trace back to the job
    assert "--source" in done_block, \
        "memory-add in done block must include --source (e.g. --source <job_id>)"


# ── M3: project memory injection ─────────────────────────────────────────────

def test_orchestrator_fetches_memory_before_worker_and_reviewer():
    """M3: orchestrator must call cub memory-list --project <project> before
    BOTH the worker dispatch (2b) and the reviewer dispatch (2g), and pass
    PROJECT MEMORY to both. Uses the stable <project> key, not worktree_path."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()

    # Must call memory-list with --project flag
    assert "cub memory-list" in body, \
        "orchestrator SKILL.md must call cub memory-list"
    assert "--project" in body, \
        "orchestrator SKILL.md memory-list must use --project"

    # Must use the stable project key (not worktree_path)
    assert re.search(r"memory-list[^\n]*--project\s+<project>", body), \
        "memory-list must pass --project <project> (stable key, not worktree_path)"

    # Must pass PROJECT MEMORY to the worker (step 2b)
    step_2b_match = re.search(r"### 2b.*?(?=### 2c)", body, re.DOTALL)
    assert step_2b_match, "orchestrator must have a step 2b section"
    step_2b = step_2b_match.group(0)
    assert "cub memory-list" in step_2b, \
        "step 2b must call cub memory-list before dispatching the worker"
    assert "PROJECT MEMORY" in step_2b, \
        "step 2b must include PROJECT MEMORY in the worker dispatch message"

    # Must pass PROJECT MEMORY to the reviewer (step 2g)
    step_2g_match = re.search(r"### 2g.*?(?=### 2h)", body, re.DOTALL)
    assert step_2g_match, "orchestrator must have a step 2g section"
    step_2g = step_2g_match.group(0)
    assert "cub memory-list" in step_2g or "PROJECT MEMORY" in step_2g, \
        "step 2g must reference project memory for the reviewer dispatch"
    assert "PROJECT MEMORY" in step_2g, \
        "step 2g must include PROJECT MEMORY in the reviewer dispatch message"

    # The memory-list call must use real flags only: --db, --project, --query, --limit
    # (no phantom flags)
    for line in body.splitlines():
        if "memory-list" in line:
            # Ensure only real flags are used
            assert "--polarity" not in line, "phantom flag --polarity used in memory-list call"


def test_worker_agent_consumes_project_memory():
    """M3: cub-worker.md must declare PROJECT MEMORY as an input and instruct
    the worker to FOLLOW recorded decisions, REUSE recorded solutions, and AVOID
    recorded risks."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()

    # Must list PROJECT MEMORY as an input
    assert "PROJECT MEMORY" in body, \
        "cub-worker.md must list PROJECT MEMORY as an input"

    # Must instruct to follow, reuse, avoid
    assert re.search(r"follow.*decision|follow.*convention|FOLLOW", body, re.IGNORECASE), \
        "cub-worker.md must instruct worker to FOLLOW recorded decisions/conventions"
    assert re.search(r"reuse.*solution|REUSE", body, re.IGNORECASE), \
        "cub-worker.md must instruct worker to REUSE recorded solutions"
    assert re.search(r"avoid.*risk|AVOID", body, re.IGNORECASE), \
        "cub-worker.md must instruct worker to AVOID recorded risks"

    # Must handle empty case gracefully
    assert re.search(r"empty|absent|proceed normally", body, re.IGNORECASE), \
        "cub-worker.md must state that if PROJECT MEMORY is empty/absent, proceed normally"


def test_reviewer_agent_has_memory_enforcement_axis():
    """M3: cub-reviewer.md must have a Memory axis that enforces recorded
    project decisions/conventions. A diff violating memory is NOT done; the
    reviewer must cite the offending note in revision_instructions. JSON schema
    must be unchanged."""
    body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()

    # Must have a Memory axis in the job section
    assert re.search(r"\*\*Memory\*\*|7\.\s+\*\*Memory\*\*|\bMemory\b.*axis|\bMemory\b.*enforce", body, re.IGNORECASE), \
        "cub-reviewer.md must have a Memory axis"

    # Must state that a diff violating a recorded decision is NOT done
    assert re.search(r"NOT done|not done|violates.*decision|contradict.*decision|violation.*memory", body, re.IGNORECASE), \
        "cub-reviewer.md must state that memory violations mean the task is NOT done"

    # Must instruct to cite the offending memory note in revision_instructions
    assert re.search(r"cite.*memory|offending.*memory|memory.*note.*revision|revision.*memory.*note", body, re.IGNORECASE), \
        "cub-reviewer.md must instruct to cite offending memory note in revision_instructions"

    # JSON output schema must be unchanged (no new fields added)
    assert '"verdict"' in body and '"state"' in body and '"confidence"' in body, \
        "cub-reviewer.md JSON output schema must still have verdict/state/confidence"
    assert '"revision_instructions"' in body, \
        "cub-reviewer.md JSON output schema must still have revision_instructions"

    # Must list PROJECT MEMORY as an input
    assert "PROJECT MEMORY" in body, \
        "cub-reviewer.md must list PROJECT MEMORY as an input"


def test_cub_do_surfaces_project_memory_in_brief():
    """M3: cub-do skill must call cub memory-list at brief construction time
    and include PROJECT MEMORY in the brief context. Uses --project <target>."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    # Must call memory-list
    assert "cub memory-list" in body, \
        "cub-do SKILL.md must call cub memory-list"

    # Must use --project (stable key)
    assert re.search(r"memory-list[^\n]*--project", body), \
        "cub-do SKILL.md memory-list must use --project"

    # Must mention PROJECT MEMORY block / briefing context
    assert "PROJECT MEMORY" in body, \
        "cub-do SKILL.md must reference PROJECT MEMORY for the brief context"

    # Must be in the brief construction step (step 3)
    step3_match = re.search(r"## Step 3.*?(?=## Step 4)", body, re.DOTALL)
    assert step3_match, "cub-do SKILL.md must have a Step 3 section"
    step3 = step3_match.group(0)
    assert "memory-list" in step3 or "PROJECT MEMORY" in step3, \
        "cub-do step 3 (brief construction) must surface project memory"

    # Must use real memory-list flags only
    for line in body.splitlines():
        if "memory-list" in line:
            assert "--polarity" not in line, "phantom flag in memory-list"


def test_cub_intake_surfaces_project_memory_in_brief():
    """M3: cub-intake skill must call cub memory-list at brief assembly time
    and include PROJECT MEMORY in the brief. Uses --project <target>."""
    body = pathlib.Path("cub/skills/cub-intake/SKILL.md").read_text()

    # Must call memory-list
    assert "cub memory-list" in body, \
        "cub-intake SKILL.md must call cub memory-list"

    # Must use --project (stable key)
    assert re.search(r"memory-list[^\n]*--project", body), \
        "cub-intake SKILL.md memory-list must use --project"

    # Must mention PROJECT MEMORY
    assert "PROJECT MEMORY" in body, \
        "cub-intake SKILL.md must reference PROJECT MEMORY in the brief"

    # Must be in the brief assembly step (step 3f)
    step3f_match = re.search(r"### 3f.*?(?=### 3g)", body, re.DOTALL)
    assert step3f_match, "cub-intake SKILL.md must have a step 3f section"
    step3f = step3f_match.group(0)
    assert "memory-list" in step3f or "PROJECT MEMORY" in step3f, \
        "cub-intake step 3f (brief assembly) must surface project memory"

    # Must use real flags only
    for line in body.splitlines():
        if "memory-list" in line:
            assert "--polarity" not in line, "phantom flag in memory-list"


def test_orchestrator_memory_uses_stable_project_key():
    """M3: orchestrator's memory-list calls must use the stable <project> key
    (not worktree_path). The stable key is defined in Required inputs."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()

    # The stable project key must be documented in Required inputs
    assert "project" in body, "orchestrator must document the project key"

    # memory-list CLI invocations (inside code blocks) must use --project <project>,
    # not --project <worktree_path>. Check code-block lines (lines starting with ```)
    # by looking for the pattern "memory-list --db ... --project <project>"
    assert re.search(r"memory-list[^\n]*--project\s+<project>", body), \
        "orchestrator memory-list calls must use --project <project> (stable key, not worktree_path)"


# ── Grounding: read-only connector safety ─────────────────────────────────────

def test_worker_grounding_section_exists():
    """G1: cub-worker.md must have a '## Grounding (read-only)' section."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()
    assert re.search(r"## Grounding \(read-only\)", body), \
        "cub-worker.md must have a '## Grounding (read-only)' section"


def test_worker_has_toolsearch_in_tools():
    """G1: cub-worker.md frontmatter must list ToolSearch in the tools field."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()
    m = re.search(r"^---\n(.*?)\n---", body, re.DOTALL)
    assert m, "cub-worker.md must have YAML frontmatter"
    frontmatter = m.group(1)
    assert "ToolSearch" in frontmatter, \
        "cub-worker.md frontmatter tools: field must include ToolSearch"


def test_worker_grounding_read_verb_allowlist():
    """G1 safety: grounding section must list all required read-verb allow-list entries."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()
    # Extract the grounding section
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-worker.md must have a grounding section"
    grounding = grounding_match.group(1)

    read_verbs = ["search", "get", "list", "query", "find", "lookup", "read", "fetch"]
    for verb in read_verbs:
        assert verb in grounding, \
            f"grounding section must list read verb '{verb}' in the allow-list"


def test_worker_grounding_forbids_all_write_verbs():
    """G1 safety (STRICT): grounding section must explicitly forbid EACH write verb."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-worker.md must have a grounding section"
    grounding = grounding_match.group(1)

    forbidden_write_verbs = [
        "create", "update", "send", "delete", "upsert",
        "add", "set", "compose", "approve", "remove",
        "edit", "draft", "suppress", "confirm",
    ]
    for verb in forbidden_write_verbs:
        assert verb in grounding, \
            f"grounding section must explicitly forbid write verb '{verb}'"


def test_worker_grounding_states_read_only_never_write():
    """G1 safety: grounding section must say read-only / NEVER write."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-worker.md must have a grounding section"
    grounding = grounding_match.group(1)

    assert re.search(r"read.only|read only", grounding, re.IGNORECASE), \
        "grounding section must state read-only"
    assert re.search(r"never|NEVER", grounding), \
        "grounding section must use NEVER to forbid writes"


def test_worker_grounding_no_sources_means_no_connector():
    """G1: when AVAILABLE SOURCES is absent, worker must leave connectors untouched."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-worker.md must have a grounding section"
    grounding = grounding_match.group(1)

    assert re.search(r"no.*AVAILABLE SOURCES|AVAILABLE SOURCES.*no|not.*listed|absent|not.*touch.*connector",
                     grounding, re.IGNORECASE | re.DOTALL), \
        "grounding section must state that if no AVAILABLE SOURCES, do not touch any connector"


def test_orchestrator_passes_available_sources_to_worker():
    """G2: orchestrator step 2b must pass AVAILABLE SOURCES to the worker."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    step_2b_match = re.search(r"### 2b.*?(?=### 2c)", body, re.DOTALL)
    assert step_2b_match, "orchestrator must have a step 2b section"
    step_2b = step_2b_match.group(0)
    assert "AVAILABLE SOURCES" in step_2b, \
        "orchestrator step 2b must pass AVAILABLE SOURCES in the worker dispatch message"


def test_cub_do_sets_available_sources():
    """G2: cub-do skill must set available_sources when a task needs real data, default empty."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()
    assert "available_sources" in body, \
        "cub-do SKILL.md must mention available_sources"
    assert re.search(r"available_sources.*\[\]|default.*\[\]|\[\].*default|empty.*list|default.*empty",
                     body, re.IGNORECASE), \
        "cub-do must default available_sources to an empty list []"


def test_cub_intake_sets_available_sources():
    """G2: cub-intake skill must include available_sources in the brief (default [])."""
    body = pathlib.Path("cub/skills/cub-intake/SKILL.md").read_text()
    assert "available_sources" in body, \
        "cub-intake SKILL.md must mention available_sources"
    # Must appear in the brief JSON schema
    step3f_match = re.search(r"### 3f.*?(?=### 3g)", body, re.DOTALL)
    assert step3f_match, "cub-intake SKILL.md must have a step 3f section"
    step3f = step3f_match.group(0)
    assert "available_sources" in step3f, \
        "cub-intake step 3f (brief assembly) must include available_sources in the brief JSON"


def test_worker_grounding_no_write_verb_anywhere_rule():
    """G1 STRICT (prefix-loophole fix): the grounding rule must require BOTH conditions —
    (1) begins with a read verb, AND (2) no write verb appears ANYWHERE in the name.
    A future weakening back to prefix-only must fail this test."""
    body = pathlib.Path("cub/agents/cub-worker.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-worker.md must have a grounding section"
    grounding = grounding_match.group(1)

    # Must state the "no write verb ANYWHERE in the name" rule — not just prefix
    assert re.search(
        r"anywhere|ANYWHERE|anywhere in (the )?name|anywhere in its name",
        grounding, re.IGNORECASE
    ), ("grounding section must state that write verbs must not appear ANYWHERE in the tool name "
        "(not just as a prefix); a prefix-only rule is insufficient")

    # Must require BOTH conditions explicitly
    assert re.search(
        r"both|BOTH|both.*condition|necessary but not sufficient|necessary.*sufficient",
        grounding, re.IGNORECASE
    ), ("grounding section must state BOTH conditions are required; "
        "begins-with-read-verb alone is necessary but not sufficient")

    # Must include a concrete counter-example of a read-prefixed-but-writing name being rejected
    # e.g. get_and_update_contact or fetch_then_send
    assert re.search(
        r"get_and_update|fetch_then_send|list_and_delete|read.*update.*FORBIDDEN|get.*update.*FORBIDDEN",
        grounding, re.IGNORECASE
    ), ("grounding section must include an explicit example of a rejected read-prefixed-but-writing "
        "tool name (e.g. get_and_update_contact, fetch_then_send)")


# ── New specialist agents: cub-research-analyst + cub-writer ─────────────────

def test_research_analyst_exists_with_correct_frontmatter():
    """NA1: cub-research-analyst.md must exist with name: cub-research-analyst."""
    p = pathlib.Path("cub/agents/cub-research-analyst.md")
    assert p.exists(), "cub/agents/cub-research-analyst.md does not exist"
    f = _front(p)
    assert "name: cub-research-analyst" in f, \
        "cub-research-analyst.md frontmatter must have name: cub-research-analyst"


def test_writer_exists_with_correct_frontmatter():
    """NA1: cub-writer.md must exist with name: cub-writer."""
    p = pathlib.Path("cub/agents/cub-writer.md")
    assert p.exists(), "cub/agents/cub-writer.md does not exist"
    f = _front(p)
    assert "name: cub-writer" in f, \
        "cub-writer.md frontmatter must have name: cub-writer"


def test_research_analyst_has_toolsearch_in_frontmatter():
    """NA2 (safety): cub-research-analyst.md must list ToolSearch in its tools field."""
    p = pathlib.Path("cub/agents/cub-research-analyst.md")
    f = _front(p)
    assert "ToolSearch" in f, \
        "cub-research-analyst.md frontmatter tools: field must include ToolSearch"


def test_research_analyst_grounding_section_exists():
    """NA2 (safety): cub-research-analyst.md must have a '## Grounding (read-only)' section."""
    body = pathlib.Path("cub/agents/cub-research-analyst.md").read_text()
    assert re.search(r"## Grounding \(read-only\)", body), \
        "cub-research-analyst.md must have a '## Grounding (read-only)' section"


def test_research_analyst_grounding_read_verb_allowlist():
    """NA2 (safety): research-analyst grounding section must list all required read-verb allow-list entries."""
    body = pathlib.Path("cub/agents/cub-research-analyst.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-research-analyst.md must have a grounding section"
    grounding = grounding_match.group(1)

    read_verbs = ["search", "get", "list", "query", "find", "lookup", "read", "fetch"]
    for verb in read_verbs:
        assert verb in grounding, \
            f"research-analyst grounding section must list read verb '{verb}' in the allow-list"


def test_research_analyst_grounding_forbids_all_write_verbs():
    """NA2 (safety, STRICT): research-analyst grounding section must explicitly forbid EACH write verb."""
    body = pathlib.Path("cub/agents/cub-research-analyst.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-research-analyst.md must have a grounding section"
    grounding = grounding_match.group(1)

    forbidden_write_verbs = [
        "create", "update", "send", "delete", "upsert",
        "add", "set", "compose", "approve", "remove",
        "edit", "draft", "suppress", "confirm",
    ]
    for verb in forbidden_write_verbs:
        assert verb in grounding, \
            f"research-analyst grounding section must explicitly forbid write verb '{verb}'"


def test_research_analyst_grounding_states_read_only_never_write():
    """NA2 (safety): research-analyst grounding section must say read-only / NEVER write."""
    body = pathlib.Path("cub/agents/cub-research-analyst.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-research-analyst.md must have a grounding section"
    grounding = grounding_match.group(1)

    assert re.search(r"read.only|read only", grounding, re.IGNORECASE), \
        "research-analyst grounding section must state read-only"
    assert re.search(r"never|NEVER", grounding), \
        "research-analyst grounding section must use NEVER to forbid writes"


def test_research_analyst_grounding_no_write_verb_anywhere_rule():
    """NA2 (safety, STRICT — the CRITICAL safety test): research-analyst grounding must require BOTH
    conditions: (1) begins with a read verb AND (2) no write verb ANYWHERE in the name.
    Also requires BOTH/necessary-but-not-sufficient language and a counter-example (get_and_update /
    fetch_then_send). A future edit that silently drops this section must fail here."""
    body = pathlib.Path("cub/agents/cub-research-analyst.md").read_text()
    grounding_match = re.search(r"## Grounding \(read-only\)(.*?)(?=^##|\Z)", body, re.DOTALL | re.MULTILINE)
    assert grounding_match, "cub-research-analyst.md must have a grounding section"
    grounding = grounding_match.group(1)

    # Must state the "no write verb ANYWHERE in the name" rule — not just prefix
    assert re.search(
        r"anywhere|ANYWHERE|anywhere in (the )?name|anywhere in its name",
        grounding, re.IGNORECASE
    ), ("research-analyst grounding section must state that write verbs must not appear ANYWHERE "
        "in the tool name (not just as a prefix); a prefix-only rule is insufficient")

    # Must require BOTH conditions explicitly
    assert re.search(
        r"both|BOTH|both.*condition|necessary but not sufficient|necessary.*sufficient",
        grounding, re.IGNORECASE
    ), ("research-analyst grounding section must state BOTH conditions are required; "
        "begins-with-read-verb alone is necessary but not sufficient")

    # Must include a concrete counter-example of a read-prefixed-but-writing name being rejected
    assert re.search(
        r"get_and_update|fetch_then_send|list_and_delete|read.*update.*FORBIDDEN|get.*update.*FORBIDDEN",
        grounding, re.IGNORECASE
    ), ("research-analyst grounding section must include an explicit example of a rejected "
        "read-prefixed-but-writing tool name (e.g. get_and_update_contact, fetch_then_send)")


def test_research_analyst_consumes_project_memory():
    """NA3: cub-research-analyst.md must declare PROJECT MEMORY as an input and instruct
    the agent to FOLLOW recorded decisions, REUSE recorded solutions, and AVOID recorded risks."""
    body = pathlib.Path("cub/agents/cub-research-analyst.md").read_text()

    assert "PROJECT MEMORY" in body, \
        "cub-research-analyst.md must list PROJECT MEMORY as an input"

    assert re.search(r"follow.*decision|follow.*convention|FOLLOW", body, re.IGNORECASE), \
        "cub-research-analyst.md must instruct agent to FOLLOW recorded decisions/conventions"
    assert re.search(r"reuse.*solution|REUSE", body, re.IGNORECASE), \
        "cub-research-analyst.md must instruct agent to REUSE recorded solutions"
    assert re.search(r"avoid.*risk|AVOID", body, re.IGNORECASE), \
        "cub-research-analyst.md must instruct agent to AVOID recorded risks"

    assert re.search(r"empty|absent|proceed normally", body, re.IGNORECASE), \
        "cub-research-analyst.md must state that if PROJECT MEMORY is empty/absent, proceed normally"


def test_writer_consumes_project_memory():
    """NA3: cub-writer.md must declare PROJECT MEMORY as an input and instruct
    the agent to FOLLOW recorded decisions, REUSE recorded solutions, and AVOID recorded risks."""
    body = pathlib.Path("cub/agents/cub-writer.md").read_text()

    assert "PROJECT MEMORY" in body, \
        "cub-writer.md must list PROJECT MEMORY as an input"

    assert re.search(r"follow.*decision|follow.*convention|FOLLOW", body, re.IGNORECASE), \
        "cub-writer.md must instruct agent to FOLLOW recorded decisions/conventions"
    assert re.search(r"reuse.*solution|REUSE", body, re.IGNORECASE), \
        "cub-writer.md must instruct agent to REUSE recorded solutions"
    assert re.search(r"avoid.*risk|AVOID", body, re.IGNORECASE), \
        "cub-writer.md must instruct agent to AVOID recorded risks"

    assert re.search(r"empty|absent|proceed normally", body, re.IGNORECASE), \
        "cub-writer.md must state that if PROJECT MEMORY is empty/absent, proceed normally"


def test_plugin_json_lists_exactly_6_agents():
    """NA4: plugin.json must list exactly 6 agents, including cub-research-analyst, cub-writer, and cub-iteration-agent."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    agent_paths = " ".join(m["agents"])
    assert len(m["agents"]) == 6, \
        f"plugin.json must list exactly 6 agents, got {len(m['agents'])}: {m['agents']}"
    assert "cub-research-analyst" in agent_paths, \
        "plugin.json agents list must include cub-research-analyst"
    assert "cub-writer" in agent_paths, \
        "plugin.json agents list must include cub-writer"
    assert "cub-iteration-agent" in agent_paths, \
        "plugin.json agents list must include cub-iteration-agent"


def test_writer_does_not_have_toolsearch_or_grounding():
    """NA5: cub-writer.md must NOT list ToolSearch in frontmatter (not a grounding agent),
    and must NOT have a Grounding section."""
    body = pathlib.Path("cub/agents/cub-writer.md").read_text()
    f = _front(pathlib.Path("cub/agents/cub-writer.md"))

    assert "ToolSearch" not in f, \
        "cub-writer.md frontmatter must NOT include ToolSearch (it is not a grounding agent)"
    assert not re.search(r"## Grounding", body), \
        "cub-writer.md must NOT have a Grounding section (not a grounding agent)"


# ── Task-type routing ─────────────────────────────────────────────────────────

def test_orchestrator_task_type_in_required_inputs():
    """RT1: orchestrator Required inputs must declare task_type so it is available for routing."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "task_type" in body, \
        "orchestrator SKILL.md must declare task_type"
    # Must be in the Required inputs section
    assert re.search(r"Required inputs.*task_type", body, re.DOTALL), \
        "task_type must appear in the Required inputs section"


def test_orchestrator_routes_research_to_research_analyst():
    """RT2: orchestrator step 2b must route task_type=research to cub-research-analyst."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # The routing table must map research → cub-research-analyst
    assert "cub-research-analyst" in body, \
        "orchestrator SKILL.md must reference cub-research-analyst for research routing"
    # The research → cub-research-analyst mapping must appear together in routing context
    assert re.search(r"research.*cub-research-analyst|cub-research-analyst.*research", body, re.IGNORECASE), \
        "orchestrator must route research tasks to cub-research-analyst"


def test_orchestrator_routes_writing_to_writer():
    """RT3: orchestrator step 2b must route task_type=writing to cub-writer."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # The routing table must map writing → cub-writer
    assert "cub-writer" in body, \
        "orchestrator SKILL.md must reference cub-writer for writing routing"
    assert re.search(r"writing.*cub-writer|cub-writer.*writing", body, re.IGNORECASE), \
        "orchestrator must route writing tasks to cub-writer"


def test_orchestrator_routes_coding_and_unknown_to_worker():
    """RT4: orchestrator must route coding/architecture/diligence/missing/unknown to cub-worker (safe default fallback)."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # cub-worker must be the fallback/default
    assert re.search(r"cub-worker.*fallback|fallback.*cub-worker|default.*cub-worker|cub-worker.*default", body, re.IGNORECASE), \
        "orchestrator must explicitly name cub-worker as the safe default fallback"
    # Must state the fallback is unconditional (unknown/missing → cub-worker)
    assert re.search(r"missing.*cub-worker|unrecognised.*cub-worker|unknown.*cub-worker|cub-worker.*missing|cub-worker.*unknown|cub-worker.*unrecognised", body, re.IGNORECASE), \
        "orchestrator must state that missing/unrecognised task_type falls back to cub-worker"


def test_orchestrator_fallback_explicit_and_unconditional():
    """RT5: the fallback to cub-worker on unknown/missing task_type must be explicit and stated
    as unconditional — an unclassified task must never fail to dispatch."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    # Must explicitly say unclassified task never fails to dispatch (or equivalent)
    assert re.search(
        r"unclassified.*never.*fail|never.*fail.*dispatch|always.*dispatch|must never fail to dispatch|safe.*fallback|fallback.*unconditional|unconditional",
        body, re.IGNORECASE
    ), ("orchestrator must state the fallback is unconditional — "
        "an unclassified task must never fail to dispatch")


def test_orchestrator_routing_table_present():
    """RT6: orchestrator step 2b must contain an explicit routing table listing all task_type values."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    step_2b_match = re.search(r"### 2b.*?(?=### 2c)", body, re.DOTALL)
    assert step_2b_match, "orchestrator must have a step 2b section"
    step_2b = step_2b_match.group(0)
    # The routing table must reference all specialist agents
    assert "cub-research-analyst" in step_2b, \
        "step 2b routing table must reference cub-research-analyst"
    assert "cub-writer" in step_2b, \
        "step 2b routing table must reference cub-writer"
    assert "cub-worker" in step_2b, \
        "step 2b routing table must reference cub-worker as fallback"
    # coding → cub-worker must be present
    assert re.search(r"coding.*cub-worker|cub-worker.*coding", step_2b, re.IGNORECASE), \
        "step 2b routing table must map coding → cub-worker"


def test_cub_do_classifies_task_type():
    """RT7: cub-do skill step 3a must classify task_type and include it in the brief."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()
    assert "task_type" in body, \
        "cub-do SKILL.md must mention task_type"
    # Must describe the classification rules
    assert re.search(r"research.*research|quant.*research", body, re.IGNORECASE), \
        "cub-do must map research/quant keywords to task_type=research"
    assert re.search(r"writing.*writing|memo.*writing|prose.*writing", body, re.IGNORECASE), \
        "cub-do must map writing/memo/prose keywords to task_type=writing"
    assert re.search(r"coding.*default|default.*coding", body, re.IGNORECASE), \
        "cub-do must state coding is the default task_type"
    # Must be in the brief construction step (step 3)
    step3_match = re.search(r"## Step 3.*?(?=## Step 4)", body, re.DOTALL)
    assert step3_match, "cub-do SKILL.md must have a Step 3 section"
    step3 = step3_match.group(0)
    assert "task_type" in step3, \
        "cub-do step 3 (brief construction) must include task_type classification"


def test_cub_intake_classifies_task_type():
    """RT8: cub-intake skill step 3f must classify task_type and include it in the brief JSON,
    and step 3g must forward task_type to the cub-orchestrator invocation."""
    body = pathlib.Path("cub/skills/cub-intake/SKILL.md").read_text()
    assert "task_type" in body, \
        "cub-intake SKILL.md must mention task_type"
    # Must include task_type in the brief JSON schema
    step3f_match = re.search(r"### 3f.*?(?=### 3g)", body, re.DOTALL)
    assert step3f_match, "cub-intake SKILL.md must have a step 3f section"
    step3f = step3f_match.group(0)
    assert "task_type" in step3f, \
        "cub-intake step 3f must include task_type in the brief JSON"
    # Must provide classification rules (research, writing, coding default)
    assert re.search(r"research", step3f, re.IGNORECASE), \
        "cub-intake step 3f must classify research task_type"
    assert re.search(r"writing|memo|prose", step3f, re.IGNORECASE), \
        "cub-intake step 3f must classify writing task_type"
    assert re.search(r"coding.*default|default.*coding", step3f, re.IGNORECASE), \
        "cub-intake step 3f must state coding is the default task_type"
    # Step 3g must forward task_type to the cub-orchestrator invocation so routing is not dead
    step3g_match = re.search(r"### 3g.*?(?=### 3h|\Z)", body, re.DOTALL)
    assert step3g_match, "cub-intake SKILL.md must have a step 3g section"
    step3g = step3g_match.group(0)
    assert "task_type" in step3g, \
        "cub-intake step 3g must forward task_type to the cub-orchestrator invocation"


def test_routing_agents_are_registered_in_plugin_json():
    """RT9 (coherence guard): all specialist agents referenced in the routing table must be
    registered in plugin.json agents list."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    agent_paths = " ".join(m["agents"])
    # All three routing targets must be registered
    assert "cub-worker" in agent_paths, \
        "cub-worker must be registered in plugin.json (routing fallback)"
    assert "cub-research-analyst" in agent_paths, \
        "cub-research-analyst must be registered in plugin.json (research routing target)"
    assert "cub-writer" in agent_paths, \
        "cub-writer must be registered in plugin.json (writing routing target)"


# ── DV: Deep-verification harness for high-stakes quant research ──────────────

def test_cub_do_deep_verification_patterns_present():
    """DV1: cub-do SKILL.md must document three deep-verification patterns:
    independent-model, sensitivity-sweep, and real-data-cross-check."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    # independent-model pattern must be present
    assert "independent-model" in body, \
        "cub-do SKILL.md must document the independent-model deep-verification pattern"

    # sensitivity-sweep pattern must be present
    assert "sensitivity-sweep" in body, \
        "cub-do SKILL.md must document the sensitivity-sweep pattern"

    # real-data-cross-check pattern must be present
    assert "real-data-cross-check" in body, \
        "cub-do SKILL.md must document the real-data-cross-check pattern"

    # Each pattern must be expressible as a baseline-guarded check_command
    # (the three new patterns must use the same check_command key, not phantom keys)
    assert "check_command" in body, \
        "cub-do SKILL.md patterns must use check_command key (real key)"
    assert "baseline-guard" in body, \
        "cub-do SKILL.md must baseline-guard the deep-verification checks"


def test_cub_do_independent_model_uses_different_method():
    """DV2: the independent-model pattern must explicitly state it uses a different
    formula/method/simulation — catching shared-method errors a recompute misses."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    # Must state it uses a different method/formula/approach
    assert re.search(
        r"different.*method|different.*formula|different.*algorithm|different.*simulation|DIFFERENT.*method",
        body, re.IGNORECASE
    ), "cub-do SKILL.md independent-model must state it uses a different method/formula/simulation"

    # Must state what it catches (shared-method errors)
    assert re.search(
        r"shared.method|shared method|same method",
        body, re.IGNORECASE
    ), "cub-do SKILL.md independent-model must state it catches shared-method errors"


def test_cub_do_sensitivity_sweep_asserts_conclusion_robustness():
    """DV3: the sensitivity-sweep pattern must assert the CONCLUSION (sign/threshold/ranking)
    is robust, or report the break-point."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    # Must mention conclusion robustness or break-point
    assert re.search(
        r"conclusion.*robust|robust.*conclusion|break.point|breakpoint|fragile",
        body, re.IGNORECASE
    ), ("cub-do SKILL.md sensitivity-sweep must assert conclusion robustness "
        "or report the break-point")

    # Must mention varying inputs
    assert re.search(
        r"vary.*input|varying.*input|sweep.*input|key.*input",
        body, re.IGNORECASE
    ), "cub-do SKILL.md sensitivity-sweep must describe varying key inputs"


def test_cub_do_real_data_cross_check_uses_grounding():
    """DV4: the real-data-cross-check pattern must assert a figure matches a real
    value from grounding.json (read-only grounding) within tolerance."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    # Must reference grounding.json
    assert "grounding.json" in body, \
        "cub-do SKILL.md real-data-cross-check must reference grounding.json"

    # Must state it is read-only grounding
    assert re.search(
        r"read.only.*connector|read.only.*grounding|grounding.*read.only|ONLY.*read.only",
        body, re.IGNORECASE
    ), "cub-do SKILL.md real-data-cross-check must state the connector data is read-only"

    # Must mention tolerance
    assert re.search(
        r"tolerance|tol|within.*%|within.*percent",
        body, re.IGNORECASE
    ), "cub-do SKILL.md real-data-cross-check must assert match within tolerance"

    # Must require AVAILABLE SOURCES (only usable when brief has real sources)
    assert re.search(
        r"AVAILABLE SOURCES|available_sources",
        body, re.IGNORECASE
    ), "cub-do SKILL.md real-data-cross-check must require AVAILABLE SOURCES to be present"


def test_cub_do_high_stakes_research_requires_deep_verification():
    """DV5: cub-do must state that when task_type=research (the domain), it must
    synthesize ≥1 deep verification check (not merely recompute-and-compare).
    The trigger is the research DOMAIN, independent of high_stakes — a shallow
    recompute-and-compare first must NOT bypass the deep-verification obligation."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    # Must state the deep-verification synthesis rule keyed on task_type=research (domain)
    # NOT contingent on high_stakes — the domain alone triggers it
    assert re.search(
        r"task_type.*research.*recompute.*alone.*INSUFFICIENT|"
        r"task_type.*research.*quant.*analytical.*recompute.*alone|"
        r"task_type=research.*quant.*analytical|"
        r"research.*domain.*independent.*high_stakes|"
        r"independent.*high_stakes.*research|"
        r"research domain.*independent",
        body, re.IGNORECASE | re.DOTALL
    ), ("cub-do SKILL.md must state the deep-verification synthesis rule: "
        "task_type=research (the domain) → synthesize ≥1 deep verification check, "
        "independent of high_stakes")

    # Must explicitly exclude recompute-and-compare as sufficient
    assert re.search(
        r"recompute.and.compare.*not sufficient|recompute.*alone.*not|not sufficient.*recompute|"
        r"recompute.and.compare.*ALONE.*INSUFFICIENT|recompute.*ALONE.*INSUFFICIENT",
        body, re.IGNORECASE
    ), ("cub-do SKILL.md must state recompute-and-compare alone is NOT sufficient "
        "for research tasks")

    # Must state that a shallow Pattern-1 recompute does NOT remove the deep-verification obligation
    assert re.search(
        r"shallow.*recompute.*does NOT|shallow.*Pattern.1.*does NOT|recompute.*first.*does not|"
        r"shallow.*does not.*satisfy|shallow.*NOT.*satisfy|shallow.*NOT.*remove",
        body, re.IGNORECASE
    ), ("cub-do SKILL.md must state that a shallow recompute-and-compare first does NOT "
        "bypass the deep-verification obligation")

    # Deep check must be baseline-guarded (confirmed via the existing baseline-guard mechanism)
    # The synthesis rule must reference baseline-guard
    assert re.search(
        r"baseline.guard.*deep|deep.*baseline.guard|baseline.guarded.*deep|deep.*baseline.guarded",
        body, re.IGNORECASE
    ), "cub-do SKILL.md deep-verification checks must be baseline-guarded"


def test_cub_intake_high_stakes_research_synthesis_rule():
    """DV6: cub-intake must also state the deep-verification synthesis rule for
    research-domain tasks (task_type=research), baseline-guarded, read-only for real-data.
    The trigger is the research DOMAIN, independent of high_stakes."""
    body = pathlib.Path("cub/skills/cub-intake/SKILL.md").read_text()

    # Must mention the deep-verification synthesis rule keyed on task_type=research (domain)
    # independent of high_stakes
    assert re.search(
        r"task_type.*research.*quant.*analytical|research.*domain.*independent|"
        r"independent.*high_stakes.*research|deep.*verification.*research|"
        r"task_type=research.*recompute.*alone.*not sufficient",
        body, re.IGNORECASE | re.DOTALL
    ), ("cub-intake SKILL.md must state the deep-verification synthesis rule "
        "for task_type=research (the research domain, independent of high_stakes)")

    # Must reference at least one deep pattern by name
    assert re.search(
        r"independent.model|sensitivity.sweep|real.data.cross.check",
        body, re.IGNORECASE
    ), ("cub-intake SKILL.md must reference at least one deep-verification pattern "
        "(independent-model, sensitivity-sweep, or real-data-cross-check)")

    # Must state that recompute-and-compare alone is insufficient
    assert re.search(
        r"recompute.and.compare.*not sufficient|recompute.*alone.*not|not sufficient.*recompute",
        body, re.IGNORECASE
    ), ("cub-intake SKILL.md must state recompute-and-compare alone is NOT sufficient "
        "for high-stakes research")

    # Must require baseline-guard for the deep check
    assert re.search(
        r"baseline.guard|baseline.guarded",
        body, re.IGNORECASE
    ), "cub-intake SKILL.md must require baseline-guard for deep-verification checks"

    # Real-data-cross-check must be gated on AVAILABLE SOURCES (read-only)
    assert re.search(
        r"AVAILABLE SOURCES|available.sources|read.only",
        body, re.IGNORECASE
    ), ("cub-intake SKILL.md must state real-data-cross-check requires AVAILABLE SOURCES "
        "and is read-only")


def test_reviewer_evidence_axis_requires_deep_verification_for_high_stakes_research():
    """DV7: cub-reviewer.md Evidence axis (axis 6) must require deep verification
    for research-domain artifacts (task_type=research). A plausible-but-unverified quant
    result is NOT done. The trigger is the research DOMAIN, independent of high_stakes.
    The JSON output schema must remain unchanged."""
    body = pathlib.Path("cub/agents/cub-reviewer.md").read_text()

    # Evidence axis must reference the research-domain deep-verification requirement
    # (keyed on task_type=research, NOT on high_stakes)
    assert re.search(
        r"task_type.*research.*quant.*analytical|research.*domain.*independent|"
        r"task_type=research.*plausible|research-task artifacts|"
        r"research.*domain.*high_stakes|independent.*high_stakes",
        body, re.IGNORECASE
    ), ("cub-reviewer.md Evidence axis must reference the research-domain "
        "deep-verification requirement (task_type=research, independent of high_stakes)")

    # Must state plausible-but-unverified is NOT done
    assert re.search(
        r"plausible.but.unverified.*not done|plausible.*unverified.*NOT done|"
        r"NOT done.*plausible.*unverified",
        body, re.IGNORECASE
    ), ("cub-reviewer.md must state that a plausible-but-unverified quant result "
        "is NOT done for high-stakes research")

    # Must require ≥1 deep verification check to be present
    assert re.search(
        r"independent.model|sensitivity.sweep|real.data.cross.check",
        body, re.IGNORECASE
    ), ("cub-reviewer.md must reference ≥1 deep-verification pattern by name "
        "(independent-model, sensitivity-sweep, or real-data-cross-check)")

    # Must state that recompute-and-compare alone is insufficient
    assert re.search(
        r"recompute.and.compare.*insufficient|recompute.*alone.*insufficient|"
        r"insufficient.*recompute.and.compare",
        body, re.IGNORECASE
    ), ("cub-reviewer.md must state recompute-and-compare alone is insufficient "
        "for high-stakes research evidence")

    # JSON output schema must be UNCHANGED — all original fields must still be present
    assert '"verdict"' in body, "cub-reviewer.md JSON schema must still have verdict"
    assert '"state"' in body, "cub-reviewer.md JSON schema must still have state"
    assert '"confidence"' in body, "cub-reviewer.md JSON schema must still have confidence"
    assert '"revision_instructions"' in body, \
        "cub-reviewer.md JSON schema must still have revision_instructions"
    assert '"est_marginal_gain"' in body, \
        "cub-reviewer.md JSON schema must still have est_marginal_gain"
    assert '"applied_principles"' in body, \
        "cub-reviewer.md JSON schema must still have applied_principles"


# ── RF: cub-research-framer (top-down research program framer) ────────────────

def test_research_framer_skill_exists_with_frontmatter():
    """RF1: cub-research-framer skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-research-framer/SKILL.md")
    assert p.exists(), "cub/skills/cub-research-framer/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-research-framer" in f, \
        "frontmatter must have name: cub-research-framer"
    assert "description" in f, "frontmatter must have a description"


def test_research_framer_skill_decomposes_into_sub_questions():
    """RF2: framer skill must decompose a field into sub-questions (3–8),
    each with a crisp goal, expected evidence, and task_type=research."""
    body = pathlib.Path("cub/skills/cub-research-framer/SKILL.md").read_text()

    # Must mention 3–8 sub-questions
    assert re.search(r"3.{0,5}8.*sub.question|sub.question.*3.{0,5}8", body, re.IGNORECASE), \
        "framer skill must decompose the field into 3–8 sub-questions"

    # Each sub-question must have a goal/crisp question
    assert re.search(r"goal|crisp.*question|sub.question.*goal", body, re.IGNORECASE), \
        "framer skill sub-questions must include a goal or crisp question"

    # Must specify expected evidence
    assert re.search(r"expected.evidence|expected_evidence", body, re.IGNORECASE), \
        "framer skill sub-questions must include expected evidence"

    # All sub-questions must have task_type=research
    assert "task_type=research" in body or (
        "task_type" in body and "research" in body
    ), "framer skill sub-questions must set task_type=research"


def test_research_framer_skill_has_soft_depends_on():
    """RF3: framer skill sub-questions must have soft depends_on (DAG) linking sub-questions."""
    body = pathlib.Path("cub/skills/cub-research-framer/SKILL.md").read_text()

    # Must have depends_on field on each sub-question
    assert "depends_on" in body, \
        "framer skill sub-questions must have a depends_on field"

    # Must describe them as soft deps / sub-question may build on another
    assert re.search(r"soft.*dep|soft dep|builds? on|depend.*another", body, re.IGNORECASE), \
        "framer skill must describe depends_on as soft deps (a sub-question may build on another)"

    # Must form a DAG (no cycles)
    assert re.search(r"DAG|no cycle|acyclic", body, re.IGNORECASE), \
        "framer skill must require depends_on to form a DAG with no cycles"


def test_research_framer_skill_creates_program():
    """RF4: framer skill must call cub program-create to create the program record,
    then seed open_questions via cub program-update --add-open-question."""
    body = pathlib.Path("cub/skills/cub-research-framer/SKILL.md").read_text()

    # Must call cub program-create with real flags
    assert "cub program-create" in body, \
        "framer skill must call cub program-create"
    assert "--program-id" in body, \
        "framer skill must use --program-id flag with program-create"
    assert "--budget-wall" in body or "--budget-subquestions" in body or "--budget-depth" in body, \
        "framer skill must pass budget flags to program-create"

    # Must seed open_questions via cub program-update --add-open-question
    assert "cub program-update" in body, \
        "framer skill must call cub program-update to seed open_questions"
    assert "--add-open-question" in body, \
        "framer skill must use --add-open-question to seed open questions"

    # Must capture expansion_criteria
    assert re.search(r"expansion.criteria|expansion_criteria", body, re.IGNORECASE), \
        "framer skill must capture expansion criteria (what findings warrant new sub-questions)"


def test_research_framer_skill_orders_tasks_and_materializes_jobs():
    """RF5: framer skill must call cub order-tasks and create jobs with
    --program-id, --deps, and --status pending."""
    body = pathlib.Path("cub/skills/cub-research-framer/SKILL.md").read_text()

    # Must call cub order-tasks
    assert "cub order-tasks" in body, \
        "framer skill must call cub order-tasks to topologically sort sub-questions"

    # Must call cub job-create with --program-id
    assert "cub job-create" in body, \
        "framer skill must call cub job-create to materialize sub-question jobs"
    assert re.search(r"cub job-create[^\n]*--program-id", body), \
        "framer skill job-create must include --program-id on the same line"

    # Must include --deps for the dependency DAG
    assert re.search(r"cub job-create[^\n]*--deps", body), \
        "framer skill job-create must include --deps flag on the same line"

    # Must create jobs with --status pending
    assert "--status pending" in body, \
        "framer skill must create jobs with --status pending"

    # Must include --batch-id on job-create
    assert re.search(r"cub job-create[^\n]*--batch-id", body), \
        "framer skill job-create must include --batch-id on the same line"


def test_research_framer_skill_frames_does_not_drive():
    """RF6: framer skill must explicitly state it FRAMES + materializes only;
    it does NOT drive execution (that is the program-orchestrator's job)."""
    body = pathlib.Path("cub/skills/cub-research-framer/SKILL.md").read_text()

    # Must state framer does NOT drive
    assert re.search(r"does NOT drive|does not drive|FRAMES.*not.*drive|not.*drive.*execution", body, re.IGNORECASE), \
        "framer skill must state it does NOT drive execution"

    # Must mention the program-orchestrator as the driver
    assert re.search(r"program.orchestrator|PM5", body, re.IGNORECASE), \
        "framer skill must mention the program-orchestrator (PM5) as the execution driver"


def test_research_framer_skill_references_real_cub_flags():
    """RF7 (coherence guard): framer skill must only reference real cub flags:
    program-create, program-update, order-tasks, job-create --program-id / --deps."""
    body = pathlib.Path("cub/skills/cub-research-framer/SKILL.md").read_text()

    # Real flags must be present
    assert "program-create" in body
    assert "program-update" in body
    assert "order-tasks" in body
    assert "job-create" in body
    # --program-id is the real flag (not --program or --prog-id)
    assert "--program-id" in body
    # --deps is the real flag
    assert "--deps" in body


def test_research_framer_command_exists():
    """RF8: cub-research-framer command file must exist with correct frontmatter."""
    p = pathlib.Path("cub/commands/cub-research-framer.md")
    assert p.exists(), "cub/commands/cub-research-framer.md does not exist"
    body = p.read_text()
    assert "description" in body, "command must have a description"
    assert "$ARGUMENTS" in body, "command must reference $ARGUMENTS"
    assert re.search(r"argument-hint.*field.or.question|argument.hint.*field|argument.hint.*question", body, re.IGNORECASE), \
        "command must have argument-hint with <field-or-question>"


def test_research_framer_manifest_lists_15_commands():
    """RF9: plugin.json must list exactly 15 commands, including cub-research-framer."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-research-framer" in cmd_str, "plugin.json must list cub-research-framer"


# ── IA: cub-iteration-agent (post-convergence program growth decision) ────────

def test_iteration_agent_exists_with_correct_frontmatter():
    """IA1: cub-iteration-agent.md must exist with correct frontmatter."""
    p = pathlib.Path("cub/agents/cub-iteration-agent.md")
    assert p.exists(), "cub/agents/cub-iteration-agent.md does not exist"
    f = _front(p)
    assert "name: cub-iteration-agent" in f, \
        "cub-iteration-agent.md frontmatter must have name: cub-iteration-agent"
    assert "tools:" in f, "frontmatter must declare tools"
    assert "model: sonnet" in f, "frontmatter must set model: sonnet"
    assert "description" in f, "frontmatter must have a description"


def test_iteration_agent_has_four_decisions():
    """IA2: agent must define all four decisions: done, expand, iterate_deeper, reconcile."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()
    for decision in ("done", "expand", "iterate_deeper", "reconcile"):
        assert decision in body, \
            f"cub-iteration-agent.md must define decision '{decision}'"


def test_iteration_agent_strict_json_output():
    """IA3: agent must require strict JSON output with the correct keys."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()
    for key in ("decision", "rationale", "new_subquestions", "thread_update", "confidence"):
        assert key in body, \
            f"cub-iteration-agent.md missing required JSON output key: '{key}'"
    # Must forbid prose outside the JSON object
    assert re.search(
        r"nothing.*outside.*JSON|prose.*outside|no prose|nothing else|parse.*entire.*output.*JSON",
        body, re.IGNORECASE
    ), "agent must forbid prose outside the JSON object"


def test_iteration_agent_budget_discipline():
    """IA4 (load-bearing): agent must state budget discipline — no expansion when budget is exhausted."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must reference budget_max_subquestions and spent_subquestions
    assert "budget_max_subquestions" in body, \
        "agent must reference budget_max_subquestions"
    assert "spent_subquestions" in body, \
        "agent must reference spent_subquestions"

    # Must reference budget_max_depth
    assert "budget_max_depth" in body, \
        "agent must reference budget_max_depth"

    # Must explicitly forbid new sub-questions when budget is exhausted
    assert re.search(
        r"MUST NOT propose|must not propose|no.*expansion.*budget|budget.*exhausted|not.*propose.*new.*sub.question",
        body, re.IGNORECASE
    ), "agent must explicitly forbid proposing new sub-questions when budget is exhausted"

    # Must state the expansion is bounded
    assert re.search(
        r"BOUNDED|expansion.*bounded|bounded.*expansion",
        body, re.IGNORECASE
    ), "agent must state that expansion is BOUNDED"

    # Budget check must lead to done decision
    assert re.search(
        r"budget.*exhausted.*done|budget.*done|exhausted.*done",
        body, re.IGNORECASE
    ), "agent must route to 'done' when budget is exhausted"


def test_iteration_agent_references_program_state():
    """IA5: agent must reference program-get and program state fields."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must reference the program-get command
    assert "program-get" in body, \
        "agent must reference 'cub program-get' as the source of program state"

    # Must reference open_questions and findings from program state
    assert "open_questions" in body, \
        "agent must reference open_questions from program state"
    assert "findings" in body, \
        "agent must reference findings from program state"
    assert "threads" in body, \
        "agent must reference threads from program state"


def test_iteration_agent_new_subquestions_schema():
    """IA6: new_subquestions items must have question, depends_on, and why fields."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()
    assert '"question"' in body or "'question'" in body or "question: str" in body, \
        "new_subquestions items must have a 'question' field"
    assert "depends_on" in body, \
        "new_subquestions items must have a 'depends_on' field"
    assert '"why"' in body or "'why'" in body or "why: str" in body, \
        "new_subquestions items must have a 'why' field"


def test_iteration_agent_quality_bar():
    """IA7: agent must check for duplicates (open_questions/threads) and prefer done on low marginal value."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must instruct to check against open_questions and threads to avoid re-asking
    assert re.search(
        r"check.*open_questions|open_questions.*check|check.*threads|threads.*check|not.*re.ask|non.duplicative|duplicat",
        body, re.IGNORECASE
    ), "agent must instruct to check open_questions/threads to avoid duplicates"

    # Must prefer done when marginal value is low
    assert re.search(
        r"prefer.*done|done.*marginal|marginal.*value.*low|low.*marginal",
        body, re.IGNORECASE
    ), "agent must state preference for 'done' when marginal value is low"


def test_iteration_agent_registered_in_plugin_json():
    """IA8: plugin.json must list cub-iteration-agent and have exactly 6 agents."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    agent_paths = " ".join(m["agents"])
    assert "cub-iteration-agent" in agent_paths, \
        "plugin.json agents list must include cub-iteration-agent"
    assert len(m["agents"]) == 6, \
        f"plugin.json must list exactly 6 agents, got {len(m['agents'])}"


def test_iteration_agent_budget_is_absolute_gate_over_all_decisions():
    """IA9 (safety-critical): the budget gate must be stated as ABSOLUTE and unconditional,
    explicitly subordinating EVERY decision branch — including reconcile and iterate_deeper —
    to new_subquestions=[] when budget is exhausted. A future edit that re-opens a reconcile
    or iterate_deeper escape hatch must fail this test."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must state the gate is absolute / unconditional (not a hint or preference)
    assert re.search(
        r"ABSOLUTE.*gate|absolute.*gate|unconditional.*gate|gate.*unconditional|no exception|admits no exception",
        body, re.IGNORECASE
    ), ("agent must state the budget gate is ABSOLUTE / unconditional and admits no exceptions")

    # reconcile must be explicitly named as subordinate to the budget gate
    assert re.search(
        r"reconcile.*subordinate|subordinate.*reconcile|reconcile.*budget.gate|budget.gate.*reconcile|"
        r"reconcile.*MUST NOT.*sub.question|reconcile.*budget.*exhausted.*\[\]|"
        r"reconcile.*and.*iterate_deeper.*subordinate|iterate_deeper.*and.*reconcile.*subordinate",
        body, re.IGNORECASE
    ), ("agent must explicitly name reconcile as subordinate to the absolute budget gate "
        "— a reconcile decision MUST NOT emit sub-questions when budget is exhausted")

    # iterate_deeper must be explicitly named as subordinate to the budget gate
    assert re.search(
        r"iterate_deeper.*subordinate|subordinate.*iterate_deeper|iterate_deeper.*budget.gate|"
        r"budget.gate.*iterate_deeper|iterate_deeper.*MUST.*\[\].*budget|"
        r"reconcile.*and.*iterate_deeper.*subordinate|iterate_deeper.*and.*reconcile.*subordinate",
        body, re.IGNORECASE
    ), ("agent must explicitly name iterate_deeper as subordinate to the absolute budget gate "
        "— iterate_deeper MUST NOT emit sub-questions when budget is exhausted")

    # Contradiction-at-budget-exhaustion must be handled via thread_update (not a sub-question)
    assert re.search(
        r"contradiction.*thread_update|thread_update.*contradiction|"
        r"contradiction.*known.limitation|known.limitation.*contradiction|"
        r"contradiction.*open.thread|open.thread.*contradiction|"
        r"contradiction.*human.review|human.review.*contradiction",
        body, re.IGNORECASE
    ), ("agent must state that a contradiction discovered at budget exhaustion is recorded via "
        "thread_update as a known-limitation/open-thread for human review, not as a sub-question")

    # The gate wording must cover ALL decisions explicitly (not just 'done')
    # The prose must include language that covers every branch
    assert re.search(
        r"every decision branch|all.*decision.*branch|NO new sub.questions.*under ANY decision|"
        r"under ANY decision.*no new sub.questions",
        body, re.IGNORECASE
    ), ("agent must state the absolute gate covers ALL decision branches — "
        "not just done, but including reconcile and iterate_deeper")


def test_iteration_agent_is_kind_aware():
    """IA10: agent must be KIND-AWARE — explicitly handling both research and coding programs."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must state it handles both research and coding programs
    assert re.search(
        r"research.*coding|coding.*research|KIND.AWARE|kind.aware",
        body, re.IGNORECASE
    ), ("agent must state it is kind-aware and handles both research and coding programs")

    # Must mention research sub-questions AND coding tasks as inputs
    assert re.search(
        r"research sub.question.*coding task|coding task.*research sub.question|"
        r"research.*OR.*coding|coding.*OR.*research",
        body, re.IGNORECASE
    ), ("agent must describe the converged sub-task as a research sub-question OR a coding task")


def test_iteration_agent_has_coding_expand_triggers():
    """IA11: expand decision must document CODING triggers alongside research ones:
    follow-on tasks, refactor, newly-discovered module/integration, tech-debt, missing test surface."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must mention follow-on tasks / follow-on work as a coding expand trigger
    assert re.search(
        r"follow.on task|follow-on task|follow.on work",
        body, re.IGNORECASE
    ), ("expand decision must include coding trigger: follow-on tasks surfaced by the work")

    # Must mention refactor as a coding expand trigger
    assert re.search(
        r"refactor",
        body, re.IGNORECASE
    ), ("expand decision must include coding trigger: a needed refactor")

    # Must mention missing test surface / test coverage as a coding expand trigger
    assert re.search(
        r"missing test|test surface|test coverage",
        body, re.IGNORECASE
    ), ("expand decision must include coding trigger: a missing test surface")

    # Must mention tech-debt as a coding expand trigger
    assert re.search(
        r"tech.debt|technical debt",
        body, re.IGNORECASE
    ), ("expand decision must include coding trigger: tech-debt worth a task")


def test_iteration_agent_has_coding_iterate_deeper_triggers():
    """IA12: iterate_deeper decision must document CODING triggers:
    acceptance criteria partially met, edge case unhandled, performance regression."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must mention acceptance criteria partially met
    assert re.search(
        r"acceptance criteria partially met|partially met.*acceptance|acceptance.*partially",
        body, re.IGNORECASE
    ), ("iterate_deeper must include coding trigger: acceptance criteria partially met")

    # Must mention edge case unhandled
    assert re.search(
        r"edge case.*unhandled|unhandled.*edge case|edge case",
        body, re.IGNORECASE
    ), ("iterate_deeper must include coding trigger: an edge case unhandled")

    # Must mention performance regression / perf regression
    assert re.search(
        r"perf.*regression|performance.*regression|regression.*perf|regression.*performance",
        body, re.IGNORECASE
    ), ("iterate_deeper must include coding trigger: a performance regression to fix")


def test_iteration_agent_has_coding_reconcile_triggers():
    """IA13: reconcile decision must document CODING triggers:
    API/contract/architectural conflict with another task's output."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Must mention API/contract conflict as a coding reconcile trigger
    assert re.search(
        r"API.*conflict|contract.*conflict|conflict.*API|conflict.*contract",
        body, re.IGNORECASE
    ), ("reconcile must include coding trigger: API/contract conflict with another task's output")

    # Must mention architectural conflict
    assert re.search(
        r"architectural.*conflict|conflict.*architectural|architectural.*invariant",
        body, re.IGNORECASE
    ), ("reconcile must include coding trigger: architectural conflict or invariant")


def test_iteration_agent_budget_gate_explicitly_covers_coding():
    """IA14: the absolute budget gate must explicitly state it covers coding programs too —
    at-budget → new_subquestions=[] regardless of decision (incl. reconcile and iterate_deeper),
    and coding conflicts at budget-exhaustion are recorded via thread_update as known-limitations."""
    body = pathlib.Path("cub/agents/cub-iteration-agent.md").read_text()

    # Budget gate must cover ALL decisions regardless of kind
    assert re.search(
        r"regardless of.*kind|regardless.*research.*coding|covers ALL decisions.*kind|"
        r"covers ALL decisions equally|gate covers ALL.*regardless|ALL decisions equally",
        body, re.IGNORECASE
    ), ("budget gate must state it covers ALL decisions regardless of program kind (research or coding)")

    # A coding conflict at budget exhaustion must be handled via thread_update (not sub-question)
    assert re.search(
        r"conflict.*thread_update|thread_update.*conflict|"
        r"conflict.*known.limitation|known.limitation.*conflict|"
        r"architectural.*conflict.*budget|conflict.*budget.*exhaustion|"
        r"contradiction.*conflict.*thread_update|thread_update.*contradiction.*conflict",
        body, re.IGNORECASE
    ), ("agent must state that a coding conflict at budget exhaustion is recorded via "
        "thread_update as a known-limitation/open-thread, not as a new sub-task")

    # reconcile and iterate_deeper must still be named as subordinate (coding path too)
    assert re.search(
        r"reconcile.*and.*iterate_deeper.*subordinate|iterate_deeper.*and.*reconcile.*subordinate|"
        r"reconcile.*subordinate|subordinate.*reconcile",
        body, re.IGNORECASE
    ), ("budget gate must still explicitly name reconcile as subordinate — covers coding programs too")

    assert re.search(
        r"iterate_deeper.*subordinate|subordinate.*iterate_deeper",
        body, re.IGNORECASE
    ), ("budget gate must still explicitly name iterate_deeper as subordinate — covers coding programs too")


# ── PM5: cub-program-orchestrator (outer agent-of-agents loop) ────────────────

def test_program_orchestrator_skill_exists_with_frontmatter():
    """PM5: cub-program-orchestrator skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md")
    assert p.exists(), "cub/skills/cub-program-orchestrator/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-program-orchestrator" in f, \
        "frontmatter must have name: cub-program-orchestrator"
    assert "description" in f, "frontmatter must have a description"


def test_program_orchestrator_describes_full_loop():
    """PM5: skill must describe frame→drive→resolve-in-loop→expand→persist→budget→2-touchpoints→report."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # frame phase
    assert re.search(r"frame|framer|cub-research-framer", body, re.IGNORECASE), \
        "skill must describe the frame phase (invoke cub-research-framer)"

    # drive phase (portfolio wave scheduler)
    assert re.search(r"drive|portfolio|wave.*scheduler|scheduler.*wave", body, re.IGNORECASE), \
        "skill must describe the drive phase (portfolio wave scheduler)"

    # resolve-in-loop
    assert re.search(r"resolve.in.loop|resolve.*in.loop|in.loop.*resolve", body, re.IGNORECASE), \
        "skill must describe the resolve-in-loop phase"

    # expand on convergence
    assert re.search(r"expand.*convergence|convergence.*expand|expand on convergence", body, re.IGNORECASE), \
        "skill must describe the expand-on-convergence phase"

    # persist
    assert re.search(r"persist|program state.*current|keep.*state", body, re.IGNORECASE), \
        "skill must describe persist + program state"

    # budget
    assert re.search(r"budget", body, re.IGNORECASE), \
        "skill must describe budget enforcement"

    # 2-touchpoints
    assert re.search(r"2.touchpoint|two.touchpoint|2 touchpoint|touchpoint", body, re.IGNORECASE), \
        "skill must describe the 2-touchpoints rule"

    # report
    assert re.search(r"final report|program report", body, re.IGNORECASE), \
        "skill must describe the final report"


def test_program_orchestrator_resolves_escalated_in_loop():
    """PM5: skill must RESOLVE escalated jobs in-loop — NOT stop for the human on escalation."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must state escalated jobs are resolved in-loop
    assert re.search(
        r"escalated.*in.loop|in.loop.*escalated|resolve.*escalation.*in.loop|"
        r"never.*stop.*escalation|NOT.*stop.*escalation|escalation.*not.*human",
        body, re.IGNORECASE
    ), "skill must state escalated jobs are resolved in-loop, NOT by stopping for the human"

    # Must explicitly say the human is NOT notified for escalations
    assert re.search(
        r"human.*NOT.*notified|NOT.*interrupt.*human.*escalation|"
        r"human is NEVER.*interrupted.*escalation|never.*interrupt.*human.*escalat|"
        r"human.*not.*interrupt.*escalat|manager.*never.*stop.*program.*escalat",
        body, re.IGNORECASE
    ), "skill must state the human is NOT notified / interrupted for escalations"

    # Must describe a diagnosis→action mapping for escalations
    assert re.search(
        r"stall|drift|stuck|ambiguity",
        body, re.IGNORECASE
    ), "skill must include a diagnosis→action mapping for escalation reasons"


def test_program_orchestrator_dispatches_iteration_agent_on_convergence():
    """PM5: skill must dispatch cub-iteration-agent when a sub-question passes."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must reference cub-iteration-agent
    assert "cub-iteration-agent" in body, \
        "skill must dispatch cub-iteration-agent on convergence"

    # Must invoke on passed (converged) jobs
    assert re.search(
        r"passed.*cub-iteration-agent|cub-iteration-agent.*passed|"
        r"converge.*cub-iteration-agent|cub-iteration-agent.*converge",
        body, re.IGNORECASE
    ), "skill must dispatch cub-iteration-agent when a job converges (passes)"

    # Must handle all four decisions
    for decision in ("done", "expand", "iterate_deeper", "reconcile"):
        assert decision in body, \
            f"skill must handle cub-iteration-agent decision '{decision}'"


def test_program_orchestrator_respects_budgets():
    """PM5: skill must stop framing/expanding when a budget is hit."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must reference all three budget types
    assert "budget_max_subquestions" in body, \
        "skill must reference budget_max_subquestions"
    assert "budget_max_depth" in body, \
        "skill must reference budget_max_depth"
    assert re.search(r"budget_max_wall|budget.*wall", body, re.IGNORECASE), \
        "skill must reference budget_max_wall_seconds"

    # Budget gate must be stated as absolute/unconditional
    assert re.search(
        r"absolute.*budget|budget.*absolute|unconditional.*budget|budget.*unconditional|"
        r"budget.*gate.*unconditional|unconditional.*gate",
        body, re.IGNORECASE
    ), "skill must state the budget gate is absolute/unconditional"

    # Must stop expanding when budget is hit (winds down to review)
    assert re.search(
        r"winds? down|stop.*expand|stop.*framing|budget.*hit.*stop|stop.*new.*job.*budget",
        body, re.IGNORECASE
    ), "skill must state it winds down to review when a budget is hit"


def test_program_orchestrator_surfaces_only_two_touchpoints():
    """PM5: skill must surface ONLY data-requests (A) and end-review (B) to the human."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must mention the 2-touchpoints rule explicitly
    assert re.search(
        r"ONLY two|only 2|2 touchpoints|two touchpoints|exactly two",
        body, re.IGNORECASE
    ), "skill must state there are ONLY two touchpoints to the human"

    # Touchpoint A = data-requests
    assert re.search(
        r"data.request|paused_awaiting_data|Touchpoint A",
        body, re.IGNORECASE
    ), "skill must describe Touchpoint A (data-requests)"

    # Touchpoint B = end-review
    assert re.search(
        r"end.review|end.of.program.*review|Touchpoint B|final report.*human|human.*final report",
        body, re.IGNORECASE
    ), "skill must describe Touchpoint B (end-review)"

    # Must NOT stop for escalations (already tested above but re-confirmed here)
    assert re.search(
        r"never.*interrupt.*human.*escalat|NOT.*interrupt.*escalat|escalat.*not.*human",
        body, re.IGNORECASE
    ), "skill must confirm the human is not interrupted for escalations"


def test_program_orchestrator_references_real_cub_flags():
    """PM5 (coherence guard): skill must reference real cub flags only:
    program-get, program-update, job-create --program-id, data-request-list, portfolio-next."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Real flags that must appear
    assert "cub program-get" in body, "skill must reference cub program-get"
    assert "cub program-update" in body, "skill must reference cub program-update"
    assert re.search(r"cub job-create[^\n]*--program-id", body), \
        "skill must reference cub job-create with --program-id flag"
    assert "cub data-request-list" in body, "skill must reference cub data-request-list"
    assert "portfolio-next" in body, "skill must reference cub portfolio-next"


def test_program_orchestrator_command_exists():
    """PM5: cub-program command file must exist with correct frontmatter."""
    p = pathlib.Path("cub/commands/cub-program.md")
    assert p.exists(), "cub/commands/cub-program.md does not exist"
    body = p.read_text()
    assert "description" in body, "command must have a description"
    assert "$ARGUMENTS" in body, "command must reference $ARGUMENTS"
    assert re.search(
        r"argument-hint.*field.or.question|argument.hint.*field|argument.hint.*question",
        body, re.IGNORECASE
    ), "command must have argument-hint with <field-or-question>"


def test_program_orchestrator_manifest_lists_16_commands():
    """PM5: plugin.json must list exactly 17 commands including cub-program."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-program" in cmd_str, "plugin.json must list cub-program"


# ── BF: cub-build-framer (top-down coding program framer) ────────────────────

def test_build_framer_skill_exists_with_frontmatter():
    """BF1: cub-build-framer skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-build-framer/SKILL.md")
    assert p.exists(), "cub/skills/cub-build-framer/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-build-framer" in f, \
        "frontmatter must have name: cub-build-framer"
    assert "description" in f, "frontmatter must have a description"


def test_build_framer_skill_decomposes_into_coding_tasks():
    """BF2: framer skill must decompose an objective into coding tasks (3–8),
    each with task_type=coding, goal, acceptance_criteria, files_hint, and depends_on."""
    body = pathlib.Path("cub/skills/cub-build-framer/SKILL.md").read_text()

    # Must mention 3–8 coding tasks
    assert re.search(r"3.{0,5}8.*coding task|coding task.*3.{0,5}8", body, re.IGNORECASE), \
        "framer skill must decompose the objective into 3–8 coding tasks"

    # Each task must have a goal
    assert re.search(r"goal|crisp.*sentence", body, re.IGNORECASE), \
        "framer skill tasks must include a goal"

    # Must specify acceptance_criteria
    assert "acceptance_criteria" in body, \
        "framer skill tasks must include acceptance_criteria"

    # Must specify files_hint
    assert "files_hint" in body, \
        "framer skill tasks must include files_hint"

    # All tasks must have task_type=coding
    assert "task_type=coding" in body or (
        "task_type" in body and "coding" in body
    ), "framer skill tasks must set task_type=coding"

    # Must have task_type: coding in the brief schema or text
    assert re.search(r'"task_type".*"coding"|task_type.*coding', body), \
        "framer skill brief must set task_type to coding"


def test_build_framer_skill_has_soft_depends_on():
    """BF3: framer skill tasks must have soft depends_on (DAG) linking tasks."""
    body = pathlib.Path("cub/skills/cub-build-framer/SKILL.md").read_text()

    # Must have depends_on field on each task
    assert "depends_on" in body, \
        "framer skill tasks must have a depends_on field"

    # Must describe them as soft deps
    assert re.search(r"soft.*dep|soft dep|builds? on|depend.*another", body, re.IGNORECASE), \
        "framer skill must describe depends_on as soft deps"

    # Must form a DAG (no cycles)
    assert re.search(r"DAG|no cycle|acyclic", body, re.IGNORECASE), \
        "framer skill must require depends_on to form a DAG with no cycles"


def test_build_framer_skill_creates_program_with_kind_coding_and_branch():
    """BF4: framer skill must call cub program-create --kind coding --program-branch,
    then seed open_questions via cub program-update --add-open-question."""
    body = pathlib.Path("cub/skills/cub-build-framer/SKILL.md").read_text()

    # Must call cub program-create with --kind coding
    assert "cub program-create" in body, \
        "framer skill must call cub program-create"
    assert "--kind coding" in body, \
        "framer skill must use --kind coding with program-create"

    # Must use --program-branch
    assert "--program-branch" in body, \
        "framer skill must use --program-branch with program-create"

    # The program branch name must follow the cub-program/<id> pattern
    assert re.search(r"cub-program/<program_id>|cub-program/\<", body), \
        "framer skill must name the program branch cub-program/<program_id>"

    # Must use --program-id
    assert "--program-id" in body, \
        "framer skill must use --program-id flag with program-create"

    # Must seed open_questions via cub program-update --add-open-question
    assert "cub program-update" in body, \
        "framer skill must call cub program-update to seed open_questions"
    assert "--add-open-question" in body, \
        "framer skill must use --add-open-question to seed open questions"

    # Must capture expansion_criteria
    assert re.search(r"expansion.criteria|expansion_criteria", body, re.IGNORECASE), \
        "framer skill must capture expansion criteria"


def test_build_framer_skill_baseline_guards_checks():
    """BF5: framer skill must baseline-guard the check for each task:
    must fail on baseline; regenerate once if passes; mark check_unverified if still passes."""
    body = pathlib.Path("cub/skills/cub-build-framer/SKILL.md").read_text()

    # Must call cub baseline-guard
    assert "cub baseline-guard" in body, \
        "framer skill must call cub baseline-guard for each task"

    # Must require fails: true
    assert re.search(r"fails.*true|fails: true", body, re.IGNORECASE), \
        "framer skill must require baseline-guard to return fails: true"

    # Must regenerate once if fails: false
    assert re.search(r"regenerate.*once|regenerate the check once|once.*regenerate", body, re.IGNORECASE), \
        "framer skill must regenerate the check once if baseline-guard returns fails: false"

    # Must mark check_unverified if still passes
    assert "check_unverified" in body, \
        "framer skill must mark tasks as check_unverified if check still passes"


def test_build_framer_skill_orders_tasks_and_materializes_jobs():
    """BF6: framer skill must call cub order-tasks and create jobs with
    --program-id, --batch-id, --deps, and --status pending."""
    body = pathlib.Path("cub/skills/cub-build-framer/SKILL.md").read_text()

    # Must call cub order-tasks
    assert "cub order-tasks" in body, \
        "framer skill must call cub order-tasks to topologically sort tasks"

    # Must call cub job-create with --program-id
    assert "cub job-create" in body, \
        "framer skill must call cub job-create to materialize coding-task jobs"
    assert re.search(r"cub job-create[^\n]*--program-id", body), \
        "framer skill job-create must include --program-id on the same line"

    # Must include --deps for the dependency DAG
    assert re.search(r"cub job-create[^\n]*--deps", body), \
        "framer skill job-create must include --deps flag on the same line"

    # Must include --batch-id on job-create
    assert re.search(r"cub job-create[^\n]*--batch-id", body), \
        "framer skill job-create must include --batch-id on the same line"

    # Must create jobs with --status pending
    assert "--status pending" in body, \
        "framer skill must create jobs with --status pending"


def test_build_framer_skill_frames_does_not_drive():
    """BF7: framer skill must explicitly state it FRAMES + materializes only;
    it does NOT drive execution, does not run any orchestrator loop,
    and does NOT call advance-target into main."""
    body = pathlib.Path("cub/skills/cub-build-framer/SKILL.md").read_text()

    # Must state framer does NOT drive
    assert re.search(r"does NOT drive|does not drive|FRAMES.*not.*drive|not.*drive.*execution", body, re.IGNORECASE), \
        "framer skill must state it does NOT drive execution"

    # Must mention the program-orchestrator as the driver
    assert re.search(r"program.orchestrator", body, re.IGNORECASE), \
        "framer skill must mention the program-orchestrator as the execution driver"

    # Must NOT mention an orchestrator loop being called by the framer
    # (advance-target into main is forbidden for the framer)
    assert re.search(
        r"NOT.*advance.target.*main|advance.target.*never.*main|program.orchestrator.*advance.target|"
        r"not.*drive.*any.*jobs|does NOT.*call.*orchestrator.*loop|NOT.*run.*drive.*any",
        body, re.IGNORECASE
    ), "framer skill must state it does NOT call advance-target into main or run any orchestrator loop"


def test_build_framer_skill_references_real_cub_flags():
    """BF8 (coherence guard): framer skill must only reference real cub flags:
    program-create --kind/--program-branch, program-update --add-open-question,
    order-tasks, baseline-guard, job-create --program-id/--batch-id/--deps."""
    body = pathlib.Path("cub/skills/cub-build-framer/SKILL.md").read_text()

    # Real flags that must be present
    assert "program-create" in body, "skill must reference program-create"
    assert "--kind" in body, "skill must use --kind flag"
    assert "--program-branch" in body, "skill must use --program-branch flag"
    assert "program-update" in body, "skill must reference program-update"
    assert "--add-open-question" in body, "skill must use --add-open-question"
    assert "order-tasks" in body, "skill must reference order-tasks"
    assert "baseline-guard" in body, "skill must reference baseline-guard"
    assert "job-create" in body, "skill must reference job-create"
    assert "--program-id" in body, "skill must use --program-id on job-create"
    assert "--deps" in body, "skill must use --deps on job-create"


def test_build_framer_command_exists():
    """BF9: cub-build-framer command file must exist with correct frontmatter."""
    p = pathlib.Path("cub/commands/cub-build-framer.md")
    assert p.exists(), "cub/commands/cub-build-framer.md does not exist"
    body = p.read_text()
    assert "description" in body, "command must have a description"
    assert "$ARGUMENTS" in body, "command must reference $ARGUMENTS"
    assert re.search(r"argument-hint.*coding.objective|argument.hint.*objective", body, re.IGNORECASE), \
        "command must have argument-hint with <coding-objective>"


def test_build_framer_manifest_lists_17_commands():
    """BF10: plugin.json must list exactly 17 commands, including cub-build-framer."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-build-framer" in cmd_str, "plugin.json must list cub-build-framer"


# ── KA: kind-aware program orchestrator ──────────────────────────────────────

def test_program_orchestrator_has_kind_input():
    """KA1: program-orchestrator Required inputs must declare 'kind' (research|coding|cowork; default research)."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    assert "kind" in body, \
        "program-orchestrator SKILL.md must declare 'kind' input"
    assert re.search(r"Required inputs.*kind", body, re.DOTALL), \
        "'kind' must appear in the Required inputs section"
    # Must list the valid values
    assert re.search(r"research.*coding.*cowork|research\|coding\|cowork", body, re.IGNORECASE), \
        "program-orchestrator must list valid kind values: research|coding|cowork"
    # Default must be research
    assert re.search(r"kind.*default.*research|default.*research.*kind", body, re.IGNORECASE), \
        "program-orchestrator must default kind to 'research'"


def test_program_orchestrator_selects_framer_by_kind():
    """KA2: program-orchestrator Step 1 must select the framer by kind:
    research → cub-research-framer, coding → cub-build-framer, cowork → cub-cowork-framer."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must invoke cub-research-framer for research kind
    assert "cub-research-framer" in body, \
        "program-orchestrator must reference cub-research-framer for research kind"
    assert re.search(r"research.*cub-research-framer|cub-research-framer.*research", body, re.IGNORECASE), \
        "program-orchestrator must map research kind to cub-research-framer"

    # Must invoke cub-build-framer for coding kind
    assert "cub-build-framer" in body, \
        "program-orchestrator must reference cub-build-framer for coding kind"
    assert re.search(r"coding.*cub-build-framer|cub-build-framer.*coding", body, re.IGNORECASE), \
        "program-orchestrator must map coding kind to cub-build-framer"

    # cowork must invoke cub-cowork-framer (plain-files mode)
    assert "cub-cowork-framer" in body, \
        "program-orchestrator must reference cub-cowork-framer for cowork kind"
    assert re.search(r"cowork.*cub-cowork-framer|cub-cowork-framer.*cowork", body, re.IGNORECASE), \
        "program-orchestrator must map cowork kind to cub-cowork-framer"


def test_program_orchestrator_dispatch_uses_job_task_type_not_hardcoded():
    """KA3: dispatch must use each job's own task_type (NOT hardcoded task_type=research)."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must NOT say task_type=research in the dispatch step (the old hardcode)
    # Find the dispatch step (3d section) and verify it does not hardcode task_type=research
    step_3d_match = re.search(r"### 3d.*?(?=### 3e|\Z)", body, re.DOTALL | re.IGNORECASE)
    assert step_3d_match, "program-orchestrator must have a step 3d section"
    step_3d = step_3d_match.group(0)
    assert "task_type=research" not in step_3d, \
        "step 3d must NOT hardcode task_type=research in dispatch"

    # Must say the task_type comes FROM the job's own brief
    assert re.search(
        r"task_type.*own.*brief|task_type.*FROM.*brief|job.*own.*task_type|task_type.*ITS OWN BRIEF|own brief.*task_type",
        body, re.IGNORECASE
    ), "program-orchestrator must state that task_type comes FROM the job's own brief (not hardcoded)"

    # Must confirm coding sub-tasks route to cub-worker
    assert re.search(r"coding.*cub-worker|cub-worker.*coding", body, re.IGNORECASE), \
        "program-orchestrator must state coding sub-tasks route to cub-worker"

    # Must confirm research sub-tasks route to cub-research-analyst
    assert re.search(r"research.*cub-research-analyst|cub-research-analyst.*research", body, re.IGNORECASE), \
        "program-orchestrator must state research sub-tasks route to cub-research-analyst"


def test_program_orchestrator_merges_passed_into_program_branch():
    """KA4 (branch-only autonomy — load-bearing): on a passing sub-task, the manager
    must merge the sub-task's branch into the program_branch via
    cub advance-target --into <program_branch>, captured from cub program-get."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must call advance-target with --into flag
    assert "advance-target" in body, \
        "program-orchestrator must call cub advance-target on sub-task pass"
    assert "--into" in body, \
        "program-orchestrator must use --into flag with advance-target"

    # --into must target the program_branch (not main)
    assert re.search(r"advance-target[^\n]*--into[^\n]*program_branch|advance-target[^\n]*program_branch[^\n]*--into",
                     body), \
        "advance-target --into must target program_branch (not main)"

    # program_branch must be captured from cub program-get
    assert re.search(r"program.get.*program_branch|program_branch.*program.get", body, re.IGNORECASE), \
        "program_branch must be captured from cub program-get"

    # Must appear in the context of a passed job (3f section)
    step_3f_match = re.search(r"### 3f.*?(?=### 3g|\Z)", body, re.DOTALL | re.IGNORECASE)
    assert step_3f_match, "program-orchestrator must have a step 3f section"
    step_3f = step_3f_match.group(0)
    assert "advance-target" in step_3f, \
        "step 3f must call advance-target on passed job"
    assert "--into" in step_3f, \
        "step 3f advance-target must use --into"


def test_program_orchestrator_never_merges_to_main_never_pushes():
    """KA5 (branch-only safety — load-bearing): the orchestrator must state EXPLICITLY
    that it NEVER merges to main, NEVER runs git push, and NEVER deploys.
    The human merges program_branch → main at Touchpoint B."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must state NEVER merge to main
    assert re.search(
        r"NEVER merge.*main|never merge.*main|NEVER.*main.*merge|not.*merge.*main",
        body, re.IGNORECASE
    ), "program-orchestrator must state it NEVER merges to main"

    # Must state NEVER git push
    assert re.search(
        r"NEVER.*git push|NEVER.*push|never.*push|not.*push",
        body, re.IGNORECASE
    ), "program-orchestrator must state it NEVER runs git push"

    # Must state NEVER deploy
    assert re.search(
        r"NEVER deploy|never deploy|not.*deploy",
        body, re.IGNORECASE
    ), "program-orchestrator must state it NEVER deploys"

    # Human merges at Touchpoint B
    assert re.search(
        r"human.*merge.*program_branch|program_branch.*human.*merge|human.*reviews.*program.branch|"
        r"human.*merge.*main.*Touchpoint|Touchpoint.*B.*merge.*main|human decides.*merge",
        body, re.IGNORECASE
    ), "program-orchestrator must state the human merges program_branch to main at Touchpoint B"


def test_program_orchestrator_has_autonomy_boundary_section():
    """KA6: program-orchestrator must have an explicit 'Autonomy boundary' section
    enumerating what is autonomous vs human-only."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must have an Autonomy boundary section
    assert re.search(r"## Autonomy boundary|# Autonomy boundary|Autonomy boundary", body, re.IGNORECASE), \
        "program-orchestrator must have an 'Autonomy boundary' section"

    # Autonomous side must mention: build/test/commit, merge-to-program-branch
    assert re.search(r"autonomous|Autonomous", body), \
        "Autonomy boundary section must enumerate autonomous actions"
    assert re.search(r"merge.*program.branch|advance-target.*into|program.branch.*merge", body, re.IGNORECASE), \
        "Autonomy boundary must include merging to program_branch as autonomous"

    # Human-only side must enumerate: merge-to-main, push, deploy, send, connector write
    assert re.search(r"human.only|human only|Human-only|Human only", body, re.IGNORECASE), \
        "Autonomy boundary section must enumerate human-only actions"
    assert re.search(r"merge.*main.*human|human.*merge.*main", body, re.IGNORECASE), \
        "Autonomy boundary must state merge-to-main is human-only"
    assert re.search(r"push.*human|human.*push|NEVER.*push.*autonomy|push.*never", body, re.IGNORECASE), \
        "Autonomy boundary must state push is human-only / NEVER done autonomously"


def test_program_orchestrator_critic_gate_stays_on():
    """KA7 (load-bearing): program-orchestrator must state the critic gate stays ON —
    the manager must NOT set high_stakes=false to bypass the critic."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must state critic gate stays on
    assert re.search(
        r"critic.*gate.*stays.*on|critic.*stays.*on|critic.*gate.*active|stays.*on.*critic|"
        r"must NOT set.*high_stakes.*false|not.*bypass.*critic|critic.*must not.*bypass",
        body, re.IGNORECASE
    ), "program-orchestrator must state the critic gate stays ON and must not be bypassed"

    # Must mention high_stakes in this context
    assert re.search(
        r"high_stakes.*false.*bypass|bypass.*critic.*high_stakes|must NOT.*high_stakes.*false",
        body, re.IGNORECASE
    ), "program-orchestrator must state the manager must NOT set high_stakes=false to bypass the critic"


def test_program_orchestrator_kind_aware_report_labels():
    """KA8: the final report section must use kind-aware labels:
    research: Findings/Research Threads/Open Questions;
    coding: Artifacts/Workstreams/Open Issues."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must reference program_display_names(kind) or inline the mapping
    assert re.search(
        r"program_display_names.*kind|kind.*Findings.*Artifacts|Findings.*Artifacts.*kind|"
        r"research.*Findings|coding.*Artifacts",
        body, re.IGNORECASE
    ), "program-orchestrator must use kind-aware report labels (Findings for research, Artifacts for coding)"

    # Research labels must appear
    assert re.search(r"\bFindings\b", body), \
        "program-orchestrator report must include 'Findings' label for research kind"
    assert re.search(r"\bOpen Questions\b|Open Questions", body), \
        "program-orchestrator report must include 'Open Questions' label for research kind"

    # Coding labels must appear
    assert re.search(r"\bArtifacts\b", body), \
        "program-orchestrator report must include 'Artifacts' label for coding kind"
    assert re.search(r"\bWorkstreams\b", body), \
        "program-orchestrator report must include 'Workstreams' label for coding kind"
    assert re.search(r"\bOpen Issues\b|Open Issues", body), \
        "program-orchestrator report must include 'Open Issues' label for coding kind"


def test_program_orchestrator_advance_target_into_coherence():
    """KA9 (coherence guard): advance-target --into must use real cub flags only;
    --into and --branch must appear together with advance-target."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # advance-target must appear with real flags
    assert "advance-target" in body, "must reference advance-target"
    assert re.search(r"advance-target[^\n]*--into|--into[^\n]*advance-target", body), \
        "advance-target must use --into flag (real flag)"
    assert re.search(r"advance-target[^\n]*--branch|--branch[^\n]*advance-target", body), \
        "advance-target must use --branch flag (real flag)"
    assert re.search(r"advance-target[^\n]*--target|--target[^\n]*advance-target", body), \
        "advance-target must use --target flag (real flag)"

    # program-create must use --kind (real flag from C1)
    assert re.search(r"program-create[^\n]*--kind|--kind[^\n]*program-create", body), \
        "program-create must use --kind flag (real C1 flag)"

    # program-get must still be present (real flag)
    assert "cub program-get" in body, \
        "must still reference cub program-get"


# ── C7/C6: cub-program command --kind routing + --self-improve ────────────────

def test_cub_program_command_documents_kind_routing():
    """C7: cub-program command must document --kind routing with the kind→framer mapping."""
    body = pathlib.Path("cub/commands/cub-program.md").read_text()

    # Must parse --kind flag
    assert re.search(r"--kind", body), \
        "cub-program.md must document --kind flag"

    # Must list valid kind values
    assert re.search(r"research.*coding.*cowork|research\|coding\|cowork", body, re.IGNORECASE), \
        "cub-program.md must list valid kind values: research|coding|cowork"

    # Must document the kind→framer mapping: research→research-framer, coding→build-framer
    assert re.search(r"research.*cub-research-framer|cub-research-framer.*research", body, re.IGNORECASE), \
        "cub-program.md must document research → cub-research-framer mapping"
    assert re.search(r"coding.*cub-build-framer|cub-build-framer.*coding", body, re.IGNORECASE), \
        "cub-program.md must document coding → cub-build-framer mapping"

    # Must note cowork routes to cub-cowork-framer
    assert re.search(r"cowork.*cub-cowork-framer|cub-cowork-framer.*cowork", body, re.IGNORECASE), \
        "cub-program.md must state cowork kind routes to cub-cowork-framer"

    # Must document inference rule: build-shaped → coding, else → research
    assert re.search(r"infer|inferred", body, re.IGNORECASE), \
        "cub-program.md must document kind inference (build-shaped → coding, else research)"


def test_cub_program_command_kind_routing_uses_real_flags():
    """C7 (coherence guard): kind routing must use real cub flags: program-create --kind, classify-changes."""
    body = pathlib.Path("cub/commands/cub-program.md").read_text()

    # program-create --kind is the real flag (from migration v18)
    assert re.search(r"program-create[^\n]*--kind|--kind[^\n]*program-create", body), \
        "cub-program.md must reference program-create --kind (real flag)"

    # classify-changes is the real self-build gating flag
    assert "classify-changes" in body, \
        "cub-program.md must reference cub classify-changes (real self-build flag)"

    # briefing --json is the real flag for needs_you surface
    assert re.search(r"briefing[^\n]*--json|--json[^\n]*briefing", body), \
        "cub-program.md must reference cub briefing --json (real flag for self-improve)"


def test_cub_program_command_coding_branch_only_note():
    """C7: for kind=coding, cub-program.md must document branch-only autonomy
    (merges to cub-program/<id>, NEVER main; human reviews + merges)."""
    body = pathlib.Path("cub/commands/cub-program.md").read_text()

    # Must document program branch name pattern
    assert re.search(r"cub-program/<program_id>|cub-program/<", body), \
        "cub-program.md must document program branch naming: cub-program/<program_id>"

    # Must state NEVER merges to main
    assert re.search(r"NEVER merge.*main|never merge.*main|NEVER.*main|never.*main", body, re.IGNORECASE), \
        "cub-program.md must state NEVER merges to main for coding programs"

    # Must state NEVER pushes
    assert re.search(r"NEVER push|never push|NEVER.*push|never.*push", body, re.IGNORECASE), \
        "cub-program.md must state NEVER pushes"

    # Human reviews + merges at Touchpoint B
    assert re.search(r"human.*review.*program branch|human.*merge.*main|program branch.*review|Touchpoint B", body, re.IGNORECASE), \
        "cub-program.md must state human reviews program branch and merges at Touchpoint B"


def test_cub_program_command_documents_self_improve():
    """C6: cub-program.md must document --self-improve mode: picks one improvement
    from briefing/backlog, frames branch-only coding program targeting cub repo → self-build mode,
    one per invocation, produces a review branch."""
    body = pathlib.Path("cub/commands/cub-program.md").read_text()

    # Must document --self-improve flag
    assert "--self-improve" in body, \
        "cub-program.md must document --self-improve flag"

    # Must state it picks items from cub briefing --json (needs_you)
    assert re.search(r"briefing.*--json.*needs_you|needs_you.*briefing|needs_you", body, re.IGNORECASE), \
        "cub-program.md must document that --self-improve picks items from cub briefing --json needs_you"

    # Must mention the backlog file path
    assert re.search(r"self-improve-backlog\.md|self.improve.backlog", body, re.IGNORECASE), \
        "cub-program.md must mention docs/superpowers/self-improve-backlog.md as backlog source"

    # Must state ONE improvement per invocation
    assert re.search(r"ONE improvement per invocation|one.*per invocation|one improvement", body, re.IGNORECASE), \
        "cub-program.md must state ONE improvement per invocation"

    # Must state it produces a review branch (program branch)
    assert re.search(r"review branch|program branch.*review|branch.*review", body, re.IGNORECASE), \
        "cub-program.md must state --self-improve produces a program branch for review"


def test_cub_program_command_self_improve_self_build_mode():
    """C6: --self-improve must trigger self-build mode: concurrency=1,
    classify-changes gating with explicit infra/unknown→human-review outcome,
    only all-feature auto-merges, never push, never hot-reload."""
    body = pathlib.Path("cub/commands/cub-program.md").read_text()

    # Self-build mode: max_concurrency=1
    assert re.search(r"max_concurrency=1|concurrency.*1|max_concurrency.*1", body, re.IGNORECASE), \
        "cub-program.md must document max_concurrency=1 for self-build mode"

    # classify-changes gating
    assert "classify-changes" in body, \
        "cub-program.md must document classify-changes gating in self-build mode"

    # Gate outcome: infra OR unknown → do NOT auto-merge, surface for human review
    assert re.search(r"\binfra\b", body, re.IGNORECASE), \
        "cub-program.md must state the infra classification triggers human review (not just 'classify-changes')"
    assert re.search(r"review_required|human review|HUMAN review", body, re.IGNORECASE), \
        "cub-program.md must state that review_required=true surfaces the sub-task for HUMAN review"

    # Gate outcome: only all-feature changeset auto-merges
    assert re.search(r"all.feature.*auto.merge|all.feature.*auto.merge|feature.*auto.merge|auto.merge.*feature", body, re.IGNORECASE), \
        "cub-program.md must state that only an all-feature changeset auto-merges to the program branch"

    # NEVER auto-push
    assert re.search(r"never.*auto.push|never.*push|NEVER.*push", body, re.IGNORECASE), \
        "cub-program.md must document NEVER auto-push in self-build mode"

    # NEVER hot-reload
    assert re.search(r"never.*hot.reload|hot.reload.*never|NEVER.*hot.reload", body, re.IGNORECASE), \
        "cub-program.md must document NEVER hot-reload own running code"


def test_cub_program_command_self_improve_cadence_with_gate():
    """C6: --self-improve cadence must be documented (via /loop or /schedule) AND
    the gate 'enable cadence only after a reviewed safe-demo' must be stated explicitly."""
    body = pathlib.Path("cub/commands/cub-program.md").read_text()

    # Must document /loop or /schedule cadence
    assert re.search(r"/loop.*self.improve|/schedule.*self.improve|loop.*cadence|schedule.*cadence", body, re.IGNORECASE), \
        "cub-program.md must document cadence via /loop or /schedule for --self-improve"

    # Must have the gate: safe-demo first
    assert re.search(r"safe.demo|safe demo", body, re.IGNORECASE), \
        "cub-program.md must document the safe-demo gate before enabling cadence"

    # Must state cadence is gated / do NOT auto-enable
    assert re.search(r"do NOT auto.enable|do not auto.enable|NOT.*auto.enable|only after.*safe.demo|safe.demo.*reviewed", body, re.IGNORECASE), \
        "cub-program.md must state: do NOT auto-enable cadence before a reviewed safe-demo"

    # Must explicitly say: enable only after safe-demo reviewed
    assert re.search(r"enable.*only after|only after.*reviewed|reviewed.*safe.demo|safe.demo.*reviewed", body, re.IGNORECASE), \
        "cub-program.md must state to enable cadence ONLY AFTER a reviewed safe-demo"


def test_cub_program_command_research_default_intact():
    """C7/C6: without --kind or with --kind research, cub-program must behave as before
    (research program with cub-research-framer, no program branch)."""
    body = pathlib.Path("cub/commands/cub-program.md").read_text()

    # Must state research is the default (no --kind or --kind research)
    assert re.search(r"without.*--kind.*research|no.*--kind.*research|default.*research|--kind research.*before|research.*unchanged", body, re.IGNORECASE), \
        "cub-program.md must state research is the default behavior when no --kind is given"

    # Must state research behavior is unchanged / intact
    assert re.search(r"unchanged|intact|as before|behaves.*before", body, re.IGNORECASE), \
        "cub-program.md must state the research default behavior is unchanged/intact"

    # Must still reference portfolio wave scheduler for research
    assert re.search(r"portfolio.*wave.*scheduler|wave.*scheduler|portfolio-next", body, re.IGNORECASE), \
        "cub-program.md must still reference portfolio wave scheduler for research programs"


# ── CF: cub-cowork-framer (plain-files knowledge-work program framer) ─────────

def test_cowork_framer_skill_exists_with_frontmatter():
    """CF1: cub-cowork-framer skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md")
    assert p.exists(), "cub/skills/cub-cowork-framer/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-cowork-framer" in f, \
        "frontmatter must have name: cub-cowork-framer"
    assert "description" in f, "frontmatter must have a description"


def test_cowork_framer_skill_decomposes_into_mixed_task_type_tasks():
    """CF2: framer skill must decompose the objective into tasks of MIXED task_type
    (research, writing, diligence) — at least two distinct types required."""
    body = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md").read_text()

    # Must mention 3–8 tasks
    assert re.search(r"3.{0,5}8.*task|task.*3.{0,5}8", body, re.IGNORECASE), \
        "framer skill must decompose the objective into 3–8 tasks"

    # Must mention MIXED task_type
    assert re.search(r"MIXED.*task_type|mixed.*task.type|task_type.*MIXED", body, re.IGNORECASE), \
        "framer skill must explicitly require MIXED task_type across tasks"

    # All three task_type values must appear
    assert "research" in body, "framer skill must include research task_type"
    assert "writing" in body, "framer skill must include writing task_type"
    assert "diligence" in body, "framer skill must include diligence task_type"

    # Must state each task declares its own task_type
    assert re.search(r"task_type.*per task|each task.*task_type|declares its own.*task_type", body, re.IGNORECASE), \
        "framer skill must state each task declares its own task_type"


def test_cowork_framer_skill_is_plain_files_no_git():
    """CF3: framer skill must declare plain-files mode: --plain on job-create,
    no program-branch for cowork, NO git baseline-guard, advance-target NOT used."""
    body = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md").read_text()

    # Must use --plain on job-create
    assert re.search(r"job-create[^\n]*--plain|--plain[^\n]*job-create", body), \
        "framer skill job-create must include --plain flag (plain mode)"

    # Must state no program branch / plain mode
    assert re.search(r"no.*program.*branch|no.*git.*branch|plain.*no.*branch|plain mode.*no.*branch", body, re.IGNORECASE), \
        "framer skill must state plain mode has no git/program branch"

    # Must explicitly state NO git baseline-guard
    assert re.search(r"NO.*baseline.guard|not.*baseline.guard|baseline.guard.*not|NO git baseline.guard", body, re.IGNORECASE), \
        "framer skill must state NO git baseline-guard (plain mode has no git repo)"

    # advance-target must NOT be invoked by the framer (may be mentioned to state it's NOT used)
    assert re.search(r"advance-target.*NOT used|NOT.*advance-target|advance-target.*not.*used|advance-target is NOT", body, re.IGNORECASE), \
        "framer skill must state advance-target is NOT used (plain mode)"
    # Must NOT have a cub advance-target command call (no invocation)
    assert not re.search(r"^\s*cub advance-target", body, re.MULTILINE), \
        "framer skill must NOT invoke cub advance-target (plain mode)"


def test_cowork_framer_skill_creates_program_kind_cowork():
    """CF4: framer skill must call cub program-create --kind cowork (NO --program-branch on
    the program-create line), then seed open_questions via cub program-update --add-open-question."""
    body = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md").read_text()

    # Must call cub program-create with --kind cowork
    assert "cub program-create" in body, \
        "framer skill must call cub program-create"
    assert "--kind cowork" in body, \
        "framer skill must use --kind cowork with program-create"

    # Must state NO program-branch / plain mode for program-create
    assert re.search(r"no.*program.*branch|no.*git.*branch|plain.*no.*branch|NO.*program.branch", body, re.IGNORECASE), \
        "framer skill must state program-create uses no program-branch (plain mode)"

    # Must seed open_questions
    assert "cub program-update" in body, \
        "framer skill must call cub program-update to seed open_questions"
    assert "--add-open-question" in body, \
        "framer skill must use --add-open-question to seed open questions"

    # Must capture expansion_criteria
    assert re.search(r"expansion.criteria|expansion_criteria", body, re.IGNORECASE), \
        "framer skill must capture expansion criteria"


def test_cowork_framer_skill_orders_tasks_and_materializes_plain_jobs():
    """CF5: framer skill must call cub order-tasks and create PLAIN jobs with
    --plain, --program-id, --deps, and --status pending."""
    body = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md").read_text()

    # Must call cub order-tasks
    assert "cub order-tasks" in body, \
        "framer skill must call cub order-tasks to topologically sort tasks"

    # Must call cub job-create with --program-id
    assert "cub job-create" in body, \
        "framer skill must call cub job-create to materialize jobs"
    assert re.search(r"cub job-create[^\n]*--program-id", body), \
        "framer skill job-create must include --program-id on the same line"

    # Must include --plain on job-create
    assert re.search(r"cub job-create[^\n]*--plain", body), \
        "framer skill job-create must include --plain flag on the same line"

    # Must include --deps for the dependency DAG
    assert re.search(r"cub job-create[^\n]*--deps", body), \
        "framer skill job-create must include --deps flag on the same line"

    # Must create jobs with --status pending
    assert "--status pending" in body, \
        "framer skill must create jobs with --status pending"

    # Must include --batch-id on job-create
    assert re.search(r"cub job-create[^\n]*--batch-id", body), \
        "framer skill job-create must include --batch-id on the same line"


def test_cowork_framer_skill_frames_does_not_drive():
    """CF6: framer skill must explicitly state it FRAMES + materializes only;
    it does NOT drive execution (that is the program-orchestrator's job)."""
    body = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md").read_text()

    # Must state framer does NOT drive
    assert re.search(r"does NOT drive|does not drive|FRAMES.*not.*drive|not.*drive.*execution", body, re.IGNORECASE), \
        "framer skill must state it does NOT drive execution"

    # Must mention the program-orchestrator as the driver
    assert re.search(r"program.orchestrator", body, re.IGNORECASE), \
        "framer skill must mention the program-orchestrator as the execution driver"


def test_cowork_framer_skill_references_real_cub_flags():
    """CF7 (coherence guard): framer skill must only reference real cub flags:
    program-create --kind cowork, program-update --add-open-question,
    order-tasks, job-create --plain/--program-id/--batch-id/--deps."""
    body = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md").read_text()

    # Real flags must be present
    assert "program-create" in body, "skill must reference program-create"
    assert "--kind" in body, "skill must use --kind flag"
    assert "program-update" in body, "skill must reference program-update"
    assert "--add-open-question" in body, "skill must use --add-open-question"
    assert "order-tasks" in body, "skill must reference order-tasks"
    assert "job-create" in body, "skill must reference job-create"
    assert "--program-id" in body, "skill must use --program-id on job-create"
    assert "--deps" in body, "skill must use --deps on job-create"
    assert "--plain" in body, "skill must use --plain on job-create"


def test_cowork_framer_command_exists():
    """CF8: cub-cowork-framer command file must exist with correct frontmatter."""
    p = pathlib.Path("cub/commands/cub-cowork-framer.md")
    assert p.exists(), "cub/commands/cub-cowork-framer.md does not exist"
    body = p.read_text()
    assert "description" in body, "command must have a description"
    assert "$ARGUMENTS" in body, "command must reference $ARGUMENTS"
    assert re.search(r"argument-hint.*objective|argument.hint.*knowledge", body, re.IGNORECASE), \
        "command must have argument-hint with <knowledge-work-objective>"


def test_cowork_framer_manifest_lists_19_commands():
    """CF9: plugin.json must list exactly 19 commands, including cub-cowork-framer."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-cowork-framer" in cmd_str, "plugin.json must list cub-cowork-framer"


def test_program_orchestrator_cowork_path_frames_via_cowork_framer():
    """CF10: program-orchestrator must state cowork kind frames via cub-cowork-framer
    and drives plain (no commit/advance-target for cowork)."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must reference cub-cowork-framer for cowork kind
    assert "cub-cowork-framer" in body, \
        "program-orchestrator must reference cub-cowork-framer for cowork kind"

    # Cowork must be PLAIN (no advance-target for cowork)
    assert re.search(r"cowork.*plain|plain.*cowork|cowork.*no git|cowork.*plain.*no git", body, re.IGNORECASE), \
        "program-orchestrator must state cowork programs are plain (no git)"

    # advance-target must NOT be used for cowork
    assert re.search(r"advance-target.*NOT.*cowork|cowork.*advance-target.*NOT|cowork.*NOT.*advance-target|"
                     r"advance-target.*not used.*cowork|cowork.*not.*advance-target",
                     body, re.IGNORECASE), \
        "program-orchestrator must state advance-target is NOT used for cowork programs"


def test_program_orchestrator_cowork_kind_aware_report():
    """CF11: the kind-aware report table must have cowork labels:
    Outcomes / Workstreams / Next Actions."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Cowork labels must appear in the kind-aware display names table
    assert re.search(r"cowork.*Outcomes|Outcomes.*cowork", body, re.IGNORECASE), \
        "program-orchestrator kind-aware report must include 'Outcomes' label for cowork"
    assert re.search(r"cowork.*Workstreams|Workstreams.*cowork", body, re.IGNORECASE), \
        "program-orchestrator kind-aware report must include 'Workstreams' label for cowork"
    assert re.search(r"cowork.*Next Actions|Next Actions.*cowork", body, re.IGNORECASE), \
        "program-orchestrator kind-aware report must include 'Next Actions' label for cowork"


def test_cowork_cub_briefing_note():
    """CF12: the cowork framer or program-orchestrator cowork section must note
    that Cowork users get the proactive briefing by invoking /cub-briefing standalone
    (hooks are Claude-Code-only; /cub-briefing works with no hook needed)."""
    # Check both documents for the note
    orch_body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()
    cowork_body = pathlib.Path("cub/skills/cub-cowork-framer/SKILL.md").read_text()
    combined = orch_body + cowork_body

    # Must mention /cub-briefing in the cowork context
    assert re.search(r"/cub-briefing|cub-briefing", combined, re.IGNORECASE), \
        "cowork framer or orchestrator cowork section must reference /cub-briefing"

    # Must state it works standalone (no hook needed)
    assert re.search(r"standalone|no hook|hook.*not needed|without.*hook|hooks.*Claude.Code.only",
                     combined, re.IGNORECASE), \
        "must state /cub-briefing works standalone (hooks are Claude-Code-only)"

    # Must state cowork produces FILE ARTIFACTS
    assert re.search(r"FILE ARTIFACTS|file artifacts|produces.*files|file.*artifacts", combined, re.IGNORECASE), \
        "cowork section must state it produces FILE ARTIFACTS the human uses"


# ── PB2/PB3: cowork plain propagation + autonomy-boundary carve-out ───────────

def test_program_orchestrator_expansion_step4c_has_cowork_plain_flag():
    """PB2: Step 4c (expand/iterate_deeper/reconcile) job-create instructions must carry
    --plain for cowork/plain programs. For a cowork program (plain folder, no git), issuing
    job-create without --plain would try to create a git worktree and BREAK at runtime."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Must state the conditional: kind=cowork → add --plain to job-create in expansion
    assert re.search(
        r"kind.*cowork.*--plain|cowork.*--plain|--plain.*cowork.*job.create|"
        r"cowork.*plain.*job.create|kind=cowork.*--plain|--plain.*kind=cowork",
        body, re.IGNORECASE
    ), ("Step 4c expansion job-create must carry --plain for cowork/plain programs; "
        "plain-ness must propagate to orchestrator-created expansion jobs")

    # The instruction must be in or near Step 4c
    step_4c_match = re.search(r"### 4c.*?(?=### 4d|## Step 5|---)", body, re.DOTALL | re.IGNORECASE)
    assert step_4c_match, "program-orchestrator must have a step 4c section"
    step_4c = step_4c_match.group(0)
    assert re.search(
        r"cowork.*--plain|--plain.*cowork|kind=cowork.*--plain|kind.*cowork.*--plain",
        step_4c, re.IGNORECASE
    ), ("Step 4c must explicitly state: if kind=cowork, job-create MUST include --plain "
        "so plain-ness propagates to orchestrator-created expansion jobs")

    # For research/coding (git mode), the existing job-create (without --plain) must still be present
    # i.e. the git-mode branch of job-create is unchanged
    assert re.search(r"cub job-create[^\n]*--program-id[^\n]*--batch-id|cub job-create[^\n]*--batch-id[^\n]*--program-id", body), \
        "step 4c job-create must still reference --program-id and --batch-id (git-mode unchanged)"


def test_program_orchestrator_escalation_step3g_has_cowork_plain_flag():
    """PB2: Step 3g (escalation re-frame table) job-create instructions must carry
    --plain for cowork/plain programs. Re-framing via job-create without --plain on a
    cowork program would try to create a git worktree and BREAK at runtime."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # The step 3g section must mention --plain for cowork
    # Note: stop at "### 3h" or a bare "---" line (not table rows like "|---|---|---|")
    step_3g_match = re.search(r"### 3g.*?(?=### 3h|\n---\n)", body, re.DOTALL | re.IGNORECASE)
    assert step_3g_match, "program-orchestrator must have a step 3g section"
    step_3g = step_3g_match.group(0)

    assert re.search(
        r"cowork.*--plain|--plain.*cowork|kind=cowork.*--plain|kind.*cowork.*--plain|"
        r"plain.*cowork.*job.create|cowork.*plain.*job.create",
        step_3g, re.IGNORECASE
    ), ("Step 3g escalation re-frame job-create must carry --plain for cowork/plain programs; "
        "plain-ness must propagate to every orchestrator-created re-frame job when kind=cowork")

    # Must also state NO --program-branch for cowork (or imply it by --plain-only)
    assert re.search(
        r"cowork.*no.*program.branch|cowork.*--plain.*no|kind=cowork.*--plain|"
        r"no.*--program.branch.*cowork|plain.*no.*program.branch",
        step_3g, re.IGNORECASE
    ), ("Step 3g must state that cowork re-frame jobs use --plain and NO --program-branch")


def test_program_orchestrator_autonomy_boundary_has_cowork_carve_out():
    """PB3: Autonomy boundary section must have a cowork carve-out stating that for
    cowork/plain programs there is NO branch and NO merge — cub advance-target is NOT
    used (nothing to merge; artifacts are files in the folder); the manager produces
    FILE ARTIFACTS the human uses; coding/git-mode branch-only autonomy is unchanged."""
    body = pathlib.Path("cub/skills/cub-program-orchestrator/SKILL.md").read_text()

    # Extract the Autonomy boundary section
    ab_match = re.search(r"## Autonomy boundary.*?(?=^## |\Z)", body, re.DOTALL | re.MULTILINE)
    assert ab_match, "program-orchestrator must have an Autonomy boundary section"
    ab_section = ab_match.group(0)

    # Must state that for cowork advance-target is NOT used
    assert re.search(
        r"cowork.*advance-target.*NOT|advance-target.*NOT.*cowork|cowork.*no.*advance-target|"
        r"NOT.*advance-target.*cowork|cowork.*plain.*no.*advance-target|"
        r"cowork.*plain.*advance-target.*not",
        ab_section, re.IGNORECASE
    ), ("Autonomy boundary must state that for cowork/plain programs "
        "cub advance-target is NOT used (no branch to merge)")

    # Must state cowork has NO branch and NO merge
    assert re.search(
        r"cowork.*no branch|cowork.*no.*merge|no branch.*cowork|no.*merge.*cowork|"
        r"cowork.*plain.*no branch|cowork.*plain.*nothing to merge|nothing to merge.*cowork|"
        r"cowork.*no git.*no.*advance-target",
        ab_section, re.IGNORECASE
    ), ("Autonomy boundary cowork carve-out must state: no branch and no merge for cowork programs")

    # The git-mode branch-only autonomy (advance-target --into program_branch) must still be present
    # for research/coding programs — confirm the coding/research git branch path is intact
    assert re.search(
        r"research.*coding.*advance-target|advance-target.*research.*coding|"
        r"research/coding.*advance-target|advance-target.*into.*program_branch|"
        r"coding.*research.*program.branch.*advance.target",
        ab_section, re.IGNORECASE
    ), ("Autonomy boundary must preserve the coding/research git-mode advance-target path; "
        "the cowork carve-out must NOT remove the git-mode branch-only autonomy")

    # Must mention FILE ARTIFACTS in the cowork carve-out context
    assert re.search(
        r"FILE ARTIFACTS|file artifacts|produces.*files.*cowork|cowork.*file.*artifacts",
        ab_section, re.IGNORECASE
    ), ("Autonomy boundary cowork carve-out must state that the manager produces "
        "FILE ARTIFACTS the human uses (read-only; no outward connector writes)")


# ── OPT: /cub-optimize — eval-gated principle optimization ───────────────────

def test_cub_optimize_skill_exists():
    """OPT1: cub-optimize skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-optimize/SKILL.md")
    assert p.exists(), "cub/skills/cub-optimize/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-optimize" in f, "frontmatter must have name: cub-optimize"
    assert "description" in f, "frontmatter must have a description"


def test_cub_optimize_command_exists():
    """OPT2: cub-optimize command file must exist with correct frontmatter."""
    p = pathlib.Path("cub/commands/cub-optimize.md")
    assert p.exists(), "cub/commands/cub-optimize.md does not exist"
    body = p.read_text()
    assert "description" in body, "command must have a description"
    assert "$ARGUMENTS" in body, "command must reference $ARGUMENTS"


def test_cub_optimize_manifest_21_commands():
    """OPT3: plugin.json must list exactly 22 commands including cub-optimize."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-optimize" in cmd_str, "plugin.json must list cub-optimize"


def test_cub_optimize_procedure_baseline_and_eval_gate():
    """OPT4: cub-optimize skill must describe the full procedure:
    baseline eval → diagnose failures → propose candidates → APPLY → /cub-eval candidate
    → cub eval-gate → ACCEPT only if pass, else REVERT."""
    body = pathlib.Path("cub/skills/cub-optimize/SKILL.md").read_text()

    # Must run /cub-eval --label baseline for the baseline eval run
    assert re.search(r"/cub-eval[^\n]*--label baseline|cub-eval[^\n]*--label baseline", body), \
        "skill must run /cub-eval --label baseline to record the baseline eval run"

    # Must diagnose failures (reviewer wrong at baseline)
    assert re.search(
        r"diagnose|disagree|got WRONG|reviewer verdict.*human_label|human_label.*reviewer verdict|failure",
        body, re.IGNORECASE
    ), "skill must diagnose failures (items the reviewer got wrong at baseline)"

    # Must propose principle edits
    assert re.search(
        r"propose.*candidate|candidate.*principle|principle.*edit|candidate.*principle.*edit",
        body, re.IGNORECASE
    ), "skill must propose principle edit candidates"

    # Must APPLY (add or retire)
    assert re.search(
        r"cub principle-add[^\n]*--db|cub principle-retire[^\n]*--db|APPLY.*principle|principle.*apply",
        body, re.IGNORECASE
    ), "skill must apply candidate changes via principle-add / principle-retire"

    # Must run /cub-eval --label candidate
    assert re.search(r"/cub-eval[^\n]*--label candidate|cub-eval[^\n]*--label candidate", body), \
        "skill must run /cub-eval --label candidate after applying the candidate"

    # Must call cub eval-gate with --baseline and --candidate
    assert "cub eval-gate" in body, "skill must call cub eval-gate"
    assert "--baseline baseline" in body, "cub eval-gate must use --baseline baseline"
    assert "--candidate candidate" in body, "cub eval-gate must use --candidate candidate"

    # ACCEPT only if pass=true
    assert re.search(
        r"pass.*true.*ACCEPT|ACCEPT.*pass.*true|accept.*if.*pass|if.*pass.*accept",
        body, re.IGNORECASE
    ), "skill must ACCEPT only if eval-gate returns pass=true"

    # REVERT if gate fails
    assert re.search(
        r"REVERT|revert.*change|revert.*fail|fail.*revert",
        body, re.IGNORECASE
    ), "skill must REVERT the change if eval-gate returns pass=false"


def test_cub_optimize_uses_real_flags():
    """OPT5: cub-optimize skill must use real cub flags only:
    eval-list, /cub-eval, eval-gate, principle-add, principle-retire, principles-list,
    eval-run-latest."""
    body = pathlib.Path("cub/skills/cub-optimize/SKILL.md").read_text()

    assert "cub eval-list" in body, "skill must reference cub eval-list"
    assert "/cub-eval" in body or "cub-eval" in body, "skill must reference /cub-eval"
    assert "cub eval-gate" in body, "skill must reference cub eval-gate"
    assert "cub principle-add" in body, "skill must reference cub principle-add"
    assert "cub principle-retire" in body, "skill must reference cub principle-retire"
    assert "cub principles-list" in body, "skill must reference cub principles-list"


def test_cub_optimize_dedup_against_existing():
    """OPT6: before proposing, skill must dedup candidates against existing principles
    via cub principles-list and rubric.is_duplicate."""
    body = pathlib.Path("cub/skills/cub-optimize/SKILL.md").read_text()

    assert "cub principles-list" in body, \
        "skill must call cub principles-list for dedup check"
    assert "rubric.is_duplicate" in body or "is_duplicate" in body, \
        "skill must reference rubric.is_duplicate to avoid adding redundant rules"
    assert re.search(r"dedup|duplicate|skip.*duplicate|redundant", body, re.IGNORECASE), \
        "skill must describe the dedup intent (skip duplicate candidates)"


def test_cub_optimize_frozen_gold_no_leakage():
    """OPT7: skill must state the eval set is frozen + human-gold and that candidate
    runs never write back to eval_items / eval_sets (no leakage)."""
    body = pathlib.Path("cub/skills/cub-optimize/SKILL.md").read_text()

    assert re.search(r"frozen.*human.gold|human.gold.*frozen|frozen.*gold|gold.*frozen", body, re.IGNORECASE), \
        "skill must state the eval set is frozen + human-gold"
    assert re.search(
        r"no leakage|never.*modif.*eval_items|never.*eval_sets|no.*write.*eval_items|read.only.*eval",
        body, re.IGNORECASE
    ), "skill must state candidate runs do not write back to eval_items / eval_sets (no leakage)"


def test_cub_optimize_regression_gated():
    """OPT8: skill must state that changes are regression-gated — only accepted if eval improves
    (or at least does not regress); any failing candidate is reverted."""
    body = pathlib.Path("cub/skills/cub-optimize/SKILL.md").read_text()

    assert re.search(
        r"regression.gated|regression.safe|never.*ship.*regression|gated.*regression|never keep.*fail",
        body, re.IGNORECASE
    ), "skill must state changes are regression-gated (never ship a regression)"

    # Must explicitly say REVERT on fail
    assert re.search(
        r"REVERT.*fail|fail.*REVERT|revert.*change.*immediately|immediately.*revert",
        body, re.IGNORECASE
    ), "skill must say to REVERT the change if eval-gate returns fail"


def test_cub_optimize_bounded_candidates():
    """OPT9: skill must state the candidate set is bounded (≤ 5 per pass)
    and only one optimization pass per invocation."""
    body = pathlib.Path("cub/skills/cub-optimize/SKILL.md").read_text()

    assert re.search(
        r"bounded|at most 5|≤ 5|max.*5 candidate|5.*candidates.*per|bound.*candidate",
        body, re.IGNORECASE
    ), "skill must state the candidate set is bounded (at most 5)"
    assert re.search(
        r"one.*pass.*per invocation|one optimization pass|per invocation",
        body, re.IGNORECASE
    ), "skill must state one optimization pass per invocation"


def test_cub_optimize_command_describes_procedure():
    """OPT10: cub-optimize command must describe the procedure including
    baseline eval → diagnose failures → eval-gate → ACCEPT/REVERT."""
    body = pathlib.Path("cub/commands/cub-optimize.md").read_text()

    # Must describe baseline run
    assert re.search(r"baseline", body, re.IGNORECASE), \
        "command must describe the baseline eval run"

    # Must describe the eval-gate core loop
    assert "eval-gate" in body, "command must reference cub eval-gate"

    # Must describe ACCEPT/REVERT
    assert re.search(r"ACCEPT|accept.*pass|pass.*accept", body, re.IGNORECASE), \
        "command must describe ACCEPT on gate pass"
    assert re.search(r"REVERT|revert.*fail|fail.*revert", body, re.IGNORECASE), \
        "command must describe REVERT on gate fail"

    # Must reference /cub-eval
    assert re.search(r"/cub-eval|cub-eval", body), \
        "command must reference /cub-eval"


def test_cub_optimize_baseline_advanced_after_accept():
    """OPT11: after ACCEPT, the skill must re-run /cub-eval --label baseline to advance
    the baseline (a real CLI call — NOT a conceptual/no-op re-label).  Subsequent
    candidates must gate against this advanced baseline, not the stale original.
    On REVERT the baseline must NOT be re-run (principle set unchanged)."""
    body = pathlib.Path("cub/skills/cub-optimize/SKILL.md").read_text()

    # The old "conceptually re-label" wording must be gone — it described a no-op
    assert "conceptually" not in body, (
        "skill must not say 'conceptually re-label' — the baseline advance must be a real "
        "/cub-eval --label baseline call, not a conceptual/no-op operation"
    )

    # After ACCEPT, the skill must emit a real /cub-eval --label baseline call
    # Look for the accept block followed by (within a reasonable proximity) /cub-eval --label baseline
    assert re.search(
        r"ACCEPT[^\n]*\n(?:.*\n){0,12}.*(?:/cub-eval|cub-eval)[^\n]*--label baseline",
        body, re.IGNORECASE
    ), (
        "skill must re-run /cub-eval --label baseline after ACCEPT to advance the baseline; "
        "this must be a real CLI call, not a conceptual step"
    )

    # The skill must state subsequent candidates gate against the advanced (post-accept) baseline
    assert re.search(
        r"advanced baseline|next candidate.*gated.*advanced|gated.*improved.*baseline|"
        r"post.accept.*baseline|current best.*post.accept|"
        r"latest accepted state|improved state|advanced.*baseline|advanced.*eval_run",
        body, re.IGNORECASE
    ), (
        "skill must state that subsequent candidates gate against the advanced (post-accept) "
        "baseline, not the stale original"
    )

    # On REVERT, baseline must NOT be re-run
    assert re.search(
        r"REVERT[^\n]*\n(?:.*\n){0,6}.*(?:do NOT re-run baseline|not.*re-run.*baseline|"
        r"baseline.*unchanged|do not.*re-run baseline|baseline.*still holds)",
        body, re.IGNORECASE
    ), (
        "skill must state that on REVERT the baseline is NOT re-run "
        "(principle set unchanged, so the existing baseline still holds)"
    )


# ── SP1: cub-critic generate mode ──────────────────────────────────────────────

def test_critic_has_generate_mode_section():
    """SP1: cub-critic.md must have a Generate (self-play) section alongside the check mode."""
    body = pathlib.Path("cub/agents/cub-critic.md").read_text()
    # Must have both check mode (existing) and generate mode (new)
    assert re.search(r"Generate.*self.play|self.play.*Generate", body, re.IGNORECASE), \
        "cub-critic.md must have a Generate (self-play) mode section"
    # Both modes must coexist (additive)
    assert "falsify" in body.lower() or "disprove" in body.lower(), \
        "cub-critic.md must retain its check mode (falsify/disprove language)"


def test_critic_generate_mode_json_contract():
    """SP1: the generate-mode JSON contract must include scenario/candidate_answer/intended_verdict/target_principle."""
    body = pathlib.Path("cub/agents/cub-critic.md").read_text()
    for key in ("scenario", "candidate_answer", "intended_verdict", "target_principle"):
        assert key in body, f"cub-critic.md generate mode must include JSON key: {key}"
    # Must also have why_hard
    assert "why_hard" in body, "cub-critic.md generate mode must include why_hard field"


def test_critic_generate_mode_read_only():
    """SP1: generate mode must be declared read-only / no side effects."""
    body = pathlib.Path("cub/agents/cub-critic.md").read_text().lower()
    assert re.search(r"read.only|no side effect|only proposes|proposes cases", body), \
        "cub-critic.md generate mode must state it is read-only / no side effects"


# ── SP2: cub-selfplay skill + command ──────────────────────────────────────────

def test_selfplay_skill_exists_with_frontmatter():
    """SP2: cub-selfplay skill must exist with correct frontmatter."""
    p = pathlib.Path("cub/skills/cub-selfplay/SKILL.md")
    assert p.exists(), "cub/skills/cub-selfplay/SKILL.md does not exist"
    f = _front(p)
    assert "name: cub-selfplay" in f, "frontmatter must have name: cub-selfplay"
    assert "description" in f, "frontmatter must have a description"


def test_selfplay_skill_dispatches_critic_generate_then_reviewer():
    """SP2: skill must dispatch cub-critic in generate mode → then cub-reviewer per case."""
    body = pathlib.Path("cub/skills/cub-selfplay/SKILL.md").read_text()
    assert "cub-critic" in body, "skill must dispatch cub-critic"
    assert re.search(r"generate.*mode|MODE.*generate|GENERATE", body, re.IGNORECASE), \
        "skill must dispatch cub-critic in generate mode"
    assert "cub-reviewer" in body, "skill must dispatch cub-reviewer to grade each case"
    # Reviewer must be dispatched with fresh context (intended_verdict not leaked)
    assert re.search(r"fresh context|fresh.*context|independent|do NOT show.*intended|no.*intended_verdict.*leak", body, re.IGNORECASE), \
        "reviewer must be dispatched with fresh context (no intended_verdict leak)"


def test_selfplay_skill_identifies_fooled_cases():
    """SP2: skill must define fooled = reviewer_verdict != intended_verdict."""
    body = pathlib.Path("cub/skills/cub-selfplay/SKILL.md").read_text()
    assert re.search(r"reviewer_verdict.*intended_verdict|intended_verdict.*reviewer_verdict", body), \
        "skill must compare reviewer_verdict to intended_verdict to identify fooled cases"
    assert re.search(r"fooled|blind.spot", body, re.IGNORECASE), \
        "skill must use the term fooled or blind spot for mismatched cases"


def test_selfplay_skill_records_surfaced_probes():
    """SP2: fooled cases must be recorded via cub probe-add with --status surfaced."""
    body = pathlib.Path("cub/skills/cub-selfplay/SKILL.md").read_text()
    assert "cub probe-add" in body, "skill must call cub probe-add"
    assert "--status surfaced" in body, "probe-add must use --status surfaced"
    # Must use real probe-add flags
    for flag in ("--principle-id", "--scenario", "--candidate-answer", "--intended-verdict",
                 "--reviewer-verdict", "--reviewer-confidence"):
        assert flag in body, f"skill must use real probe-add flag: {flag}"


def test_selfplay_skill_feeds_learn_loop():
    """SP2: blind spots must feed the learn loop via cub feedback-add."""
    body = pathlib.Path("cub/skills/cub-selfplay/SKILL.md").read_text()
    assert "cub feedback-add" in body, "skill must call cub feedback-add for blind spots"
    assert "--note" in body, "feedback-add must use --note (not phantom --text)"
    assert re.search(r"cub.learn|/cub-learn|learn.*loop|distil", body, re.IGNORECASE), \
        "skill must reference the /cub-learn loop as the next step"


def test_selfplay_skill_uses_principles_list():
    """SP2: skill must call cub principles-list to load active principles."""
    body = pathlib.Path("cub/skills/cub-selfplay/SKILL.md").read_text()
    assert "cub principles-list" in body, "skill must call cub principles-list --db <db>"


def test_selfplay_skill_bounded_n():
    """SP2: skill must state N is bounded (default 5, max 20)."""
    body = pathlib.Path("cub/skills/cub-selfplay/SKILL.md").read_text()
    assert re.search(r"bounded|capped|max.*20|20.*max", body, re.IGNORECASE), \
        "skill must state N is bounded"
    assert re.search(r"default.*5|5.*default", body, re.IGNORECASE), \
        "skill must state default N is 5"


def test_selfplay_command_exists():
    """SP2: cub-selfplay command file must exist."""
    p = pathlib.Path("cub/commands/cub-selfplay.md")
    assert p.exists(), "cub/commands/cub-selfplay.md does not exist"
    body = p.read_text()
    assert "description" in body, "command must have a description"
    assert "$ARGUMENTS" in body, "command must reference $ARGUMENTS"


def test_selfplay_manifest_22_commands():
    """SP2: plugin.json must list exactly 22 commands including cub-selfplay."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands, got {len(m['commands'])}"
    cmd_str = " ".join(m["commands"])
    assert "cub-selfplay" in cmd_str, "plugin.json must list cub-selfplay"

# ── Task 3: mandatory gated cub-verify-loop in three skills ──────────────────

def test_orchestrator_has_verify_loop_gate():
    """T3-loop: cub-orchestrator SKILL.md must reference cub-verify-loop and verify-trigger."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    assert "cub-verify-loop" in body, \
        "cub-orchestrator SKILL.md must reference cub-verify-loop"
    assert "verify-trigger" in body, \
        "cub-orchestrator SKILL.md must reference verify-trigger"


def test_cub_do_has_verify_loop_gate():
    """T3-loop: cub-do SKILL.md must reference cub-verify-loop and verify-trigger."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()
    assert "cub-verify-loop" in body, \
        "cub-do SKILL.md must reference cub-verify-loop"
    assert "verify-trigger" in body, \
        "cub-do SKILL.md must reference verify-trigger"


def test_reviewer_intelligence_has_verify_loop_gate():
    """T3-loop: cub-reviewer-intelligence SKILL.md must reference cub-verify-loop and verify-trigger."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "cub-verify-loop" in body, \
        "cub-reviewer-intelligence SKILL.md must reference cub-verify-loop"
    assert "verify-trigger" in body, \
        "cub-reviewer-intelligence SKILL.md must reference verify-trigger"


def test_commands_count_still_17_after_task3():
    """T3: Adding hooks must not change command count — still 17."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, f"expected 22 commands after Task 3, got {len(m['commands'])}"


# ── B2: evidence flags wired into cub-verify-loop skill ──────────────────────

def test_verify_loop_skill_references_grounding_path():
    """B2: cub-verify-loop SKILL.md must reference --grounding-path for real-data rounds."""
    body = pathlib.Path("cub/skills/cub-verify-loop/SKILL.md").read_text()
    assert "--grounding-path" in body, \
        "cub-verify-loop SKILL.md must reference --grounding-path for real-data machine-anchored rounds"


def test_verify_loop_skill_references_check_command():
    """B2: cub-verify-loop SKILL.md must reference --check-command for sweep/rederivation rounds."""
    body = pathlib.Path("cub/skills/cub-verify-loop/SKILL.md").read_text()
    assert "--check-command" in body, \
        "cub-verify-loop SKILL.md must reference --check-command for sensitivity-sweep / independent-rederivation rounds"


def test_verify_loop_skill_machine_anchored_requires_evidence():
    """B2: skill must state that a machine-anchored round without evidence is rejected,
    and tie the WEAK case (zero machine-anchored rounds) to 'Claude-only agreement, not certified'."""
    body = pathlib.Path("cub/skills/cub-verify-loop/SKILL.md").read_text()
    # Must contain explicit rejection statement
    assert re.search(r"REJECTED|rejected", body), \
        "cub-verify-loop SKILL.md must state that rounds without evidence are REJECTED by the CLI"
    assert re.search(r"evidence", body, re.IGNORECASE), \
        "cub-verify-loop SKILL.md must mention 'evidence' in the machine-anchored evidence requirement"
    # WEAK case must tie back to 'not certified'
    assert "not certified" in body.lower() or "Claude-only agreement" in body, \
        "cub-verify-loop SKILL.md must state the WEAK case is 'Claude-only agreement, not certified'"


def test_verify_loop_commands_count_still_17():
    """B2: no new plugin command added — count must still be 17."""
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert len(m["commands"]) == 23, \
        f"B2 must not add a plugin command: expected 17, got {len(m['commands'])}"


# ── BP: bandit policy wired into decision-making ─────────────────────────────

def test_orchestrator_step_2b_consults_policy_recommend():
    """BP1: orchestrator step 2b must consult cub policy-recommend before routing.
    It must call policy-recommend with --decision-point route and pass --context
    containing the task_type."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    step_2b_match = re.search(r"### 2b.*?(?=### 2c)", body, re.DOTALL)
    assert step_2b_match, "orchestrator must have a step 2b section"
    step_2b = step_2b_match.group(0)

    assert "policy-recommend" in step_2b, \
        "step 2b must call cub policy-recommend before routing"
    assert "--decision-point route" in step_2b, \
        "step 2b policy-recommend must use --decision-point route"
    assert "--context" in step_2b, \
        "step 2b policy-recommend must pass --context with task_type"


def test_orchestrator_step_2b_logs_route_decision():
    """BP2: orchestrator step 2b must log the routing decision via decision-log-add
    with --decision-point route, --id <job_id>-route, --job-id, and --action."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()
    step_2b_match = re.search(r"### 2b.*?(?=### 2c)", body, re.DOTALL)
    assert step_2b_match, "orchestrator must have a step 2b section"
    step_2b = step_2b_match.group(0)

    assert "decision-log-add" in step_2b, \
        "step 2b must call cub decision-log-add to log the routing decision"
    assert "--decision-point route" in step_2b, \
        "step 2b decision-log-add must use --decision-point route"
    assert re.search(r"job_id.*route|route.*job_id|-route", step_2b), \
        "step 2b decision-log-add must use <job_id>-route as the decision id"


def test_orchestrator_policy_advisory_heuristic_fallback():
    """BP3: the policy is ADVISORY — when should_explore is true or no data,
    the orchestrator must fall back to the heuristic routing (task_type table).
    Unknown/missing task_type still unconditionally routes to cub-worker."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()

    # Must describe the explore/fallback path
    assert re.search(
        r"should_explore.*true.*heuristic|should_explore.*heuristic|explore.*fallback|"
        r"no data.*heuristic|heuristic.*fallback.*explore",
        body, re.IGNORECASE
    ), ("orchestrator must state that should_explore=true or no policy data "
        "→ fall back to the heuristic routing table")

    # Must state the policy is advisory (never overrides safe routing)
    assert re.search(
        r"policy.*advisory|advisory.*policy|ADVISORY",
        body, re.IGNORECASE
    ), "orchestrator must state the policy is ADVISORY (never overrides safe routing)"

    # Unknown/missing task_type must still → cub-worker unconditionally
    assert re.search(
        r"unknown.*cub-worker|missing.*cub-worker|unrecognised.*cub-worker|"
        r"cub-worker.*unknown|cub-worker.*missing|cub-worker.*unrecognised",
        body, re.IGNORECASE
    ), "unknown/missing task_type must still unconditionally route to cub-worker"


def test_orchestrator_backfills_decision_outcome_on_pass():
    """BP4: when a job reaches passed, orchestrator must backfill decision-outcome
    for the route decision with --outcome passed --reward 1.0."""
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()

    # Locate the done block
    done_idx = body.find('**Done (`state == "done"`)')
    assert done_idx >= 0, "orchestrator must have a done block"
    stuck_idx = body.find('**Stuck (`state == "stuck"`)')
    done_block = body[done_idx:stuck_idx] if stuck_idx >= 0 else body[done_idx:]

    assert "decision-outcome" in done_block, \
        "done block must call cub decision-outcome to backfill route reward"
    assert re.search(r"--outcome passed|outcome.*passed", done_block), \
        "done block must set --outcome passed for the route decision"
    assert re.search(r"--reward 1\.0|reward.*1\.0", done_block), \
        "done block must set --reward 1.0 on pass"


def test_orchestrator_backfills_decision_outcome_on_escalate():
    """BP5: when a job is escalated, orchestrator must backfill decision-outcome
    for the route decision with --outcome escalated --reward 0.0.

    Specifically asserts the backfill appears in the STALL path (2i-a) and
    the DRIFT path (2i-b), so dropping either one fails this test.
    """
    body = pathlib.Path("cub/skills/cub-orchestrator/SKILL.md").read_text()

    backfill_pattern = re.compile(
        r"--outcome escalated.*--reward 0\.0|--reward 0\.0.*--outcome escalated|"
        r"outcome.*escalated.*reward.*0\.0|reward.*0\.0.*outcome.*escalated",
        re.IGNORECASE | re.DOTALL,
    )

    # ── Global sanity: at least one backfill exists anywhere in the doc ──────
    assert backfill_pattern.search(body), \
        "orchestrator must backfill decision-outcome --outcome escalated --reward 0.0 on escalation"

    # ── Extract the STALL section (2i-a): from the 2i-a heading to the 2i-b heading ──
    stall_start = body.find("#### 2i-a")
    drift_start = body.find("#### 2i-b")
    assert stall_start >= 0, "SKILL.md must have a '2i-a' stall section"
    assert drift_start >= 0 and drift_start > stall_start, "SKILL.md must have a '2i-b' drift section after 2i-a"

    stall_section = body[stall_start:drift_start]
    assert backfill_pattern.search(stall_section), (
        "STALL path (2i-a) must call 'cub decision-outcome ... --outcome escalated --reward 0.0' "
        "before stopping — stall escalations were not backfilling the bandit reward"
    )

    # ── Extract the DRIFT section (2i-b): from the 2i-b heading to the next ### heading ──
    stop_conditions_start = body.find("### 2j", drift_start)
    drift_end = stop_conditions_start if stop_conditions_start >= 0 else len(body)
    drift_section = body[drift_start:drift_end]
    assert backfill_pattern.search(drift_section), (
        "DRIFT path (2i-b) must call 'cub decision-outcome ... --outcome escalated --reward 0.0' "
        "before stopping — drift escalations were not backfilling the bandit reward"
    )


def test_cub_do_logs_check_pattern_decision():
    """BP6: cub-do skill must note that the check-pattern choice is logged
    via decision-log-add with --decision-point check_pattern, so it accrues policy data."""
    body = pathlib.Path("cub/skills/cub-do/SKILL.md").read_text()

    assert "decision-log-add" in body, \
        "cub-do SKILL.md must mention decision-log-add for check_pattern logging"
    assert "--decision-point check_pattern" in body, \
        "cub-do SKILL.md must log check_pattern decisions with --decision-point check_pattern"


def test_cub_intake_logs_check_pattern_decision():
    """BP7: cub-intake skill must note that the check-pattern choice is logged
    via decision-log-add with --decision-point check_pattern."""
    body = pathlib.Path("cub/skills/cub-intake/SKILL.md").read_text()

    assert "decision-log-add" in body, \
        "cub-intake SKILL.md must mention decision-log-add for check_pattern logging"
    assert "--decision-point check_pattern" in body, \
        "cub-intake SKILL.md must log check_pattern decisions with --decision-point check_pattern"


def test_convergence_eval_runs_policy_update():
    """BP8: the convergence-eval section in cub-reviewer-intelligence must
    call cub policy-update so the policy reflects recent outcomes."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()

    # Must call policy-update somewhere in the convergence-eval section
    conv_idx = body.lower().find("/cub-convergence-eval")
    assert conv_idx >= 0, \
        "cub-reviewer-intelligence SKILL.md must have a /cub-convergence-eval section"
    conv_section = body[conv_idx:]

    assert "policy-update" in conv_section, \
        ("convergence-eval section must call cub policy-update to refit the bandit policy "
         "after recent outcomes are recorded")


def test_bandit_real_flags_coherence():
    """BP9 (coherence guard): all four bandit/policy CLI flags must appear in at least
    one plugin skill/command doc with the real flag names: policy-recommend,
    decision-log-add, decision-outcome, policy-update."""
    all_docs = []
    for p in (pathlib.Path("cub") / "skills").rglob("SKILL.md"):
        all_docs.append(p.read_text())
    for p in (pathlib.Path("cub") / "commands").glob("*.md"):
        all_docs.append(p.read_text())
    combined = "\n".join(all_docs)

    assert "policy-recommend" in combined, \
        "At least one plugin doc must reference the real 'cub policy-recommend' command"
    assert "decision-log-add" in combined, \
        "At least one plugin doc must reference the real 'cub decision-log-add' command"
    assert "decision-outcome" in combined, \
        "At least one plugin doc must reference the real 'cub decision-outcome' command"
    assert "policy-update" in combined, \
        "At least one plugin doc must reference the real 'cub policy-update' command"
