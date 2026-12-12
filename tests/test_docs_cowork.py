# tests/test_docs_cowork.py
"""H4 + H5: COWORK-QUICKSTART.md, COWORK-SMOKETEST.md, and INSTALL.md links."""
import pathlib
import re


# ── H4: docs/COWORK-QUICKSTART.md ────────────────────────────────────────────

def test_quickstart_exists():
    """H4: docs/COWORK-QUICKSTART.md must exist."""
    assert pathlib.Path("docs/COWORK-QUICKSTART.md").exists(), \
        "docs/COWORK-QUICKSTART.md does not exist"


def _quickstart():
    return pathlib.Path("docs/COWORK-QUICKSTART.md").read_text()


def test_quickstart_mentions_cub_setup():
    """H4: quickstart must reference /cub-setup."""
    assert "/cub-setup" in _quickstart(), \
        "COWORK-QUICKSTART.md must mention /cub-setup"


def test_quickstart_mentions_kind_cowork():
    """H4: quickstart must mention kind=cowork or --kind cowork."""
    body = _quickstart()
    assert re.search(r"kind=cowork|--kind cowork|kind cowork", body), \
        "COWORK-QUICKSTART.md must mention kind=cowork (knowledge-work programs)"


def test_quickstart_mentions_cub_briefing():
    """H4: quickstart must mention /cub-briefing."""
    assert "/cub-briefing" in _quickstart(), \
        "COWORK-QUICKSTART.md must mention /cub-briefing"


def test_quickstart_notes_briefing_is_manual():
    """H4: quickstart must note that /cub-briefing must be invoked manually in Cowork (hooks don't auto-fire)."""
    body = _quickstart()
    assert re.search(
        r"not.*auto|does not.*auto|invoke.*yourself|invoke.*manually|manually|hook.*not|not.*hook",
        body, re.IGNORECASE
    ), "COWORK-QUICKSTART.md must note that /cub-briefing must be invoked manually (hooks don't fire in Cowork)"


def test_quickstart_mentions_read_only_or_artifacts():
    """H4: quickstart must mention that CUB produces file artifacts and is read-only."""
    body = _quickstart()
    assert re.search(r"artifact|read.only|never sends|never writes", body, re.IGNORECASE), \
        "COWORK-QUICKSTART.md must mention file artifacts and read-only / non-destructive behavior"


def test_quickstart_mentions_cub_doctor():
    """H4: quickstart must mention 'cub doctor' for troubleshooting."""
    assert "cub doctor" in _quickstart(), \
        "COWORK-QUICKSTART.md must mention 'cub doctor' for troubleshooting"


def test_quickstart_mentions_bundled_or_offline():
    """H4: quickstart must mention that /cub-setup installs offline from the bundled wheel."""
    body = _quickstart()
    assert re.search(r"bundled|offline|no internet", body, re.IGNORECASE), \
        "COWORK-QUICKSTART.md must mention bundled-wheel / offline install"


def test_quickstart_is_numbered():
    """H4: quickstart must use numbered steps (written for non-technical audience)."""
    body = _quickstart()
    assert re.search(r"Step [123]|1\.|2\.|3\.", body), \
        "COWORK-QUICKSTART.md must use numbered steps"


# ── H5: docs/COWORK-SMOKETEST.md (refined) ───────────────────────────────────

def _smoketest():
    return pathlib.Path("docs/COWORK-SMOKETEST.md").read_text()


def test_smoketest_exists():
    """H5: docs/COWORK-SMOKETEST.md must exist."""
    assert pathlib.Path("docs/COWORK-SMOKETEST.md").exists(), \
        "docs/COWORK-SMOKETEST.md does not exist"


def test_smoketest_marked_user_run():
    """H5: smoke-test must be clearly marked as USER-RUN."""
    body = _smoketest()
    assert re.search(r"USER.RUN|user.run|user run", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must be clearly marked as USER-RUN"


def test_smoketest_has_install_plugin_step():
    """H5: smoke-test must include plugin install step."""
    body = _smoketest()
    assert re.search(r"plugin|marketplace|install", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must have a plugin install step"


def test_smoketest_mentions_cub_setup_and_pip():
    """H5: smoke-test must have /cub-setup step and ask whether pip is available."""
    body = _smoketest()
    assert "/cub-setup" in body or "cub-setup" in body, \
        "docs/COWORK-SMOKETEST.md must include /cub-setup step"
    assert re.search(r"pip", body), \
        "docs/COWORK-SMOKETEST.md must ask whether pip is available in the Cowork VM"


def test_smoketest_has_doctor_step():
    """H5: smoke-test must include cub doctor step recording python version, cub-on-PATH, git availability."""
    body = _smoketest()
    assert re.search(r"cub doctor|doctor", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must include cub doctor step"
    assert re.search(r"python_version|python version", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md doctor step must record python version"
    assert re.search(r"cub_on_path|cub on path|cub on PATH", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md doctor step must record cub_on_path"


def test_smoketest_has_briefing_step():
    """H5: smoke-test must include /cub-briefing step."""
    assert "/cub-briefing" in _smoketest(), \
        "docs/COWORK-SMOKETEST.md must include /cub-briefing step"


def test_smoketest_has_kind_cowork_plain_files_step():
    """H5: smoke-test must include a kind=cowork program on plain files and ask whether artifact is produced."""
    body = _smoketest()
    assert re.search(r"kind=cowork|--kind cowork", body), \
        "docs/COWORK-SMOKETEST.md must have a kind=cowork program step"
    assert re.search(r"plain.files|plain files|no git|artifact", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md kind=cowork step must address plain-files / artifact"


def test_smoketest_checks_git_availability():
    """H5: smoke-test must ask the user to check git --version."""
    body = _smoketest()
    assert re.search(r"git.*available|git.*version|git --version", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must check git availability"


def test_smoketest_has_expected_results():
    """H5: each step must have an expected result."""
    body = _smoketest()
    assert re.search(r"Expected result", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must include 'Expected result' for each step"


def test_smoketest_has_actual_result_boxes():
    """H5: each step must have an actual result box for the user to fill in."""
    body = _smoketest()
    assert re.search(r"Actual result", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must have 'Actual result' boxes for the user to fill in"


def test_smoketest_requests_report_back():
    """H5: smoke-test must ask the user to report results back."""
    body = _smoketest()
    assert re.search(r"report.*back|report.*results|share.*results|findings", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must ask the user to report results back"


def test_smoketest_mentions_phase_b_or_plain_files():
    """H5: smoke-test must mention Phase B or git-decoupling / plain-files context."""
    body = _smoketest()
    assert re.search(r"Phase B|phase b|git.decoupling|plain.files", body, re.IGNORECASE), \
        "docs/COWORK-SMOKETEST.md must mention Phase B / git-decoupling / plain-files"


# ── H3: INSTALL.md links both docs ───────────────────────────────────────────

def _install():
    return pathlib.Path("INSTALL.md").read_text()


def test_install_links_quickstart():
    """INSTALL.md must link or reference COWORK-QUICKSTART.md."""
    body = _install()
    assert re.search(r"COWORK-QUICKSTART", body), \
        "INSTALL.md must reference docs/COWORK-QUICKSTART.md"


def test_install_links_smoketest():
    """INSTALL.md must link or reference COWORK-SMOKETEST.md."""
    body = _install()
    assert re.search(r"COWORK-SMOKETEST", body), \
        "INSTALL.md must reference docs/COWORK-SMOKETEST.md"


def test_install_non_technical_pointer():
    """INSTALL.md must have a pointer for non-technical teammates."""
    body = _install()
    assert re.search(r"non.technical|Non.technical", body, re.IGNORECASE), \
        "INSTALL.md must have a 'non-technical teammates' pointer to COWORK-QUICKSTART.md"
