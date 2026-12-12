# tests/test_plugin_cli_coherence.py
"""
Guard test: none of the plugin skill/command docs may reference known-phantom
CLI flags that don't exist in the real `cub` CLI.
"""
import pathlib
import pytest

PLUGIN_ROOT = pathlib.Path("cub")

# Collect all SKILL.md and command/*.md files
def _plugin_docs():
    docs = []
    for p in (PLUGIN_ROOT / "skills").rglob("SKILL.md"):
        docs.append(p)
    for p in (PLUGIN_ROOT / "commands").glob("*.md"):
        docs.append(p)
    return docs

# Known phantom flags — these must never appear in the plugin docs in the
# context of a cub CLI call.  A simple substring scan is sufficient since
# none of these strings appear legitimately in prose outside of CLI examples.
#
# NOTE: "--correct" is checked as an exact word-boundary match to avoid false
# positives on "--correctness-disposition" (a real flag added in G2).
PHANTOM_FLAGS = [
    "--polarity",
    "--expected-verdict",
    "--autograded-verdict",
    "--autograded-confidence",
    "--needs-review",
]

# Phantom flags requiring word-boundary checks (not plain substring).
# Format: (flag, real_prefix_to_exclude) — the flag is phantom ONLY when
# the line contains the flag NOT followed by a longer known-real suffix.
import re as _re
PHANTOM_FLAGS_WORD = [
    # "--correct" is phantom; but "--correctness-disposition" is real (G2).
    (_re.compile(r"--correct(?!ness-)"), "--correct"),
]

# Context-specific phantom combinations:
#   (context_keyword, phantom_flag) — flag is phantom only when the line also
#   contains the context keyword (i.e., wrong flag for that subcommand).
PHANTOM_COMBINATIONS = [
    # feedback-add uses --human-verdict (real); but --text on feedback-add is phantom
    ("feedback-add", "--text"),
    # probe-grade uses --verdict, NOT --human-verdict
    ("probe-grade", "--human-verdict"),
    # principle-add uses --text (real), not --id-less variant; just check feedback-add above
    # baseline-guard --check-json uses key "check_command", NOT "command"
    ("baseline-guard", '"command"'),
]


def test_ri_skill_has_convergence_amplification_and_eval():
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "practice_batch" in body and "cub label-add" in body
    assert "dataset-list" in body and "score-tally" in body and "held-out" in body


def test_ri_skill_review_queue_uses_pending_audit():
    """The /cub-review section must surface dataset examples via dataset-list --audit-status pending_audit."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "dataset-list --db <db> --audit-status pending_audit" in body


def test_ri_skill_review_queue_label_add_human_confirmed():
    """When a human grades an audited example the skill must record it with graded-by human + human_confirmed + held-out 1."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "--graded-by human" in body
    assert "--audit-status human_confirmed" in body
    assert "--held-out 1" in body


def test_ri_skill_review_queue_excludes_self_accepted():
    """self_accepted examples must NOT appear in the /cub-review queue — the skill must say so explicitly."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "self_accepted" in body  # must be mentioned...
    # ...but only to say it is excluded/not surfaced
    assert "NOT" in body or "never" in body.lower() or "not surfaced" in body.lower() or "must not" in body.lower()


def test_ri_skill_review_queue_surfaces_escalated_jobs():
    """The /cub-review section must surface escalated jobs via job-list --status escalated."""
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    assert "cub job-list --db <db> --status escalated" in body


def test_ri_skill_r2b_adjudication_queue_uses_both_flags():
    """R2b adjudication queue command must use both --disagreements AND --unadjudicated.

    Using only --unadjudicated wrongly includes agreeing crosschecks (agree=1 rows have
    outcome=NULL forever, so --unadjudicated alone matches them). Both flags must be AND-combined.
    """
    body = pathlib.Path("cub/skills/cub-reviewer-intelligence/SKILL.md").read_text()
    # The exact combined form must appear (in both the inline command and the summary table)
    assert body.count("--disagreements --unadjudicated") >= 2


@pytest.mark.parametrize("doc_path", _plugin_docs(), ids=lambda p: str(p))
def test_no_phantom_flags(doc_path):
    content = doc_path.read_text()
    lines = content.splitlines()

    violations = []

    for flag in PHANTOM_FLAGS:
        for lineno, line in enumerate(lines, start=1):
            if flag in line:
                violations.append(f"  line {lineno}: phantom flag '{flag}' found: {line.strip()}")

    for pattern, label in PHANTOM_FLAGS_WORD:
        for lineno, line in enumerate(lines, start=1):
            if pattern.search(line):
                violations.append(f"  line {lineno}: phantom flag '{label}' found: {line.strip()}")

    # Check combinations: --text on a feedback-add line
    for context_kw, flag in PHANTOM_COMBINATIONS:
        for lineno, line in enumerate(lines, start=1):
            if context_kw in line and flag in line:
                violations.append(
                    f"  line {lineno}: phantom flag '{flag}' used with '{context_kw}': {line.strip()}"
                )

    assert not violations, (
        f"Phantom flags found in {doc_path}:\n" + "\n".join(violations)
    )
