# tests/test_docs_distribution.py
"""PA4a, PA4b, PA5: marketplace.json description, INSTALL.md, COWORK-SMOKETEST.md."""
import json
import pathlib
import re


# ── PA4a: marketplace.json description ───────────────────────────────────────

def test_marketplace_json_valid():
    """marketplace.json must be valid JSON with name + source fields."""
    p = pathlib.Path(".claude-plugin/marketplace.json")
    assert p.exists(), ".claude-plugin/marketplace.json does not exist"
    data = json.loads(p.read_text())
    # Top-level name
    assert "name" in data, "marketplace.json missing top-level name"
    # At least one plugin with source
    plugins = data.get("plugins", [])
    assert len(plugins) >= 1, "marketplace.json must have at least one plugin"
    plugin = plugins[0]
    assert "source" in plugin, "marketplace.json plugin entry must have a source field"
    assert "version" in plugin, "marketplace.json plugin entry must have a version field"


def test_marketplace_description_mentions_cowork():
    """PA4a: marketplace.json plugin description must mention Claude Cowork."""
    data = json.loads(pathlib.Path(".claude-plugin/marketplace.json").read_text())
    desc = data["plugins"][0]["description"]
    assert re.search(r"Cowork|cowork|Claude Cowork", desc), \
        "marketplace.json plugin description must mention Claude Cowork"


def test_marketplace_description_mentions_cub_setup():
    """PA4a: marketplace.json description must reference /cub-setup, not 'pip install -e'."""
    data = json.loads(pathlib.Path(".claude-plugin/marketplace.json").read_text())
    desc = data["plugins"][0]["description"]
    assert "/cub-setup" in desc, \
        "marketplace.json description must reference /cub-setup"
    assert "pip install -e" not in desc, \
        "marketplace.json description must NOT reference 'pip install -e' (outdated)"


# ── PA4b: INSTALL.md ─────────────────────────────────────────────────────────

def test_install_md_exists():
    """PA4b: INSTALL.md must exist at the repo root."""
    assert pathlib.Path("INSTALL.md").exists(), "INSTALL.md does not exist at repo root"


def test_install_md_has_claude_code_section():
    """PA4b: INSTALL.md must have a Claude Code section."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert re.search(r"Claude Code", body), \
        "INSTALL.md must have a Claude Code section"


def test_install_md_has_claude_cowork_section():
    """PA4b: INSTALL.md must have a Claude Cowork section."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert re.search(r"Claude Cowork", body), \
        "INSTALL.md must have a Claude Cowork section"


def test_install_md_references_cub_setup():
    """PA4b: INSTALL.md must reference /cub-setup."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert "/cub-setup" in body, \
        "INSTALL.md must reference /cub-setup"


def test_install_md_references_remote_marketplace_add():
    """PA4b: INSTALL.md must reference the remote marketplace add command."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert re.search(r"plugin marketplace add npfluegel-star/cub", body), \
        "INSTALL.md must reference '/plugin marketplace add npfluegel-star/cub'"


def test_install_md_hooks_code_only_note():
    """PA4b: INSTALL.md must note that hooks are Claude-Code-only (not Cowork)."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert re.search(r"hook.*Claude Code|hook.*code.only|hook.*Cowork.*not|not.*auto.*Cowork|hooks.*do not.*Cowork|hooks.*not.*Cowork|Cowork.*hook.*not|hook.*code only", body, re.IGNORECASE), \
        "INSTALL.md must state that hooks are Claude Code-only (don't fire in Cowork)"


def test_install_md_cowork_uses_cub_briefing():
    """PA4b: INSTALL.md must state Cowork users invoke /cub-briefing manually."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert "/cub-briefing" in body, \
        "INSTALL.md must mention /cub-briefing for Cowork users"


def test_install_md_git_optional_note():
    """PA4b: INSTALL.md must note that git is optional (not required for knowledge work)."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert re.search(r"git.*optional|optional.*git|git.*OPTIONAL", body, re.IGNORECASE), \
        "INSTALL.md must note that git is optional"


def test_install_md_cub_doctor_mentioned():
    """PA4b: INSTALL.md must mention 'cub doctor'."""
    body = pathlib.Path("INSTALL.md").read_text()
    assert "cub doctor" in body, \
        "INSTALL.md must mention 'cub doctor' for environment health checks"


# ── PA5: docs/COWORK-SMOKETEST.md ────────────────────────────────────────────

def test_cowork_smoketest_exists():
    """PA5: docs/COWORK-SMOKETEST.md must exist."""
    assert pathlib.Path("docs/COWORK-SMOKETEST.md").exists(), \
        "docs/COWORK-SMOKETEST.md does not exist"


def test_cowork_smoketest_mentions_cub_setup():
    """PA5: smoke-test checklist must include /cub-setup step."""
    body = pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()
    assert "/cub-setup" in body or "cub-setup" in body, \
        "docs/COWORK-SMOKETEST.md must include /cub-setup step"


def test_cowork_smoketest_mentions_doctor():
    """PA5: smoke-test checklist must include cub doctor step."""
    body = pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()
    assert re.search(r"cub doctor|doctor", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must include cub doctor step"


def test_cowork_smoketest_mentions_cub_briefing():
    """PA5: smoke-test checklist must include /cub-briefing step."""
    body = pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()
    assert "/cub-briefing" in body, \
        "docs/COWORK-SMOKETEST.md must include /cub-briefing step"


def test_cowork_smoketest_mentions_git_availability():
    """PA5: smoke-test checklist must check git availability in the Cowork VM."""
    body = pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()
    assert re.search(r"git.*available|git.*version|git --version", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must check git availability"


def test_cowork_smoketest_has_expected_results():
    """PA5: each checklist step must have an expected result."""
    body = pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()
    assert re.search(r"Expected result", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must include 'Expected result' for steps"


def test_cowork_smoketest_requests_report_back():
    """PA5: smoke-test doc must ask the user to report results back."""
    body = pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()
    assert re.search(r"report.*back|report.*results|share.*results|findings", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must ask the user to report results back"


def test_cowork_smoketest_mentions_phase_b():
    """PA5: smoke-test doc must mention Phase B (git-decoupling)."""
    body = pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()
    assert re.search(r"Phase B|phase b|git.decoupling|plain.files", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must mention Phase B / git-decoupling"


# ── cub/README.md install section update ─────────────────────────────────────

def test_cub_readme_points_at_install_md():
    """PA4 (last point): cub/README.md install section must point at INSTALL.md."""
    body = pathlib.Path("cub/README.md").read_text()
    assert "INSTALL.md" in body, \
        "cub/README.md must reference INSTALL.md for non-author install instructions"


def test_cub_readme_references_cub_setup():
    """PA4 (last point): cub/README.md must reference /cub-setup for non-authors."""
    body = pathlib.Path("cub/README.md").read_text()
    assert "/cub-setup" in body, \
        "cub/README.md must reference /cub-setup for the CLI bootstrap"


def test_cub_readme_keeps_editable_install_note():
    """PA4 (last point): cub/README.md must keep the editable-install note for authors/dev."""
    body = pathlib.Path("cub/README.md").read_text()
    assert re.search(r"pip install -e|editable", body, re.IGNORECASE), \
        "cub/README.md must retain the editable-install note for authors/developers"
