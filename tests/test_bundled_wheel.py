# tests/test_bundled_wheel.py
"""
Acceptance tests for the self-contained bundled wheel and /cub-setup rewrite.

Covers:
  BW1 -- bundled wheel exists and is a valid zip/wheel
  BW2 -- /cub-setup SKILL.md installs from bundled wheel FIRST, then fallbacks
  BW3 -- base install is light (no [ml] in primary path; [ml] documented as optional)
  BW4 -- INSTALL.md mentions bundled-wheel primary path
"""
import pathlib
import re
import zipfile

PLUGIN_ROOT = pathlib.Path("cub")
SKILL_PATH = PLUGIN_ROOT / "skills" / "cub-setup" / "SKILL.md"
COMMAND_PATH = PLUGIN_ROOT / "commands" / "cub-setup.md"
DIST_DIR = PLUGIN_ROOT / "dist"
INSTALL_MD = pathlib.Path("INSTALL.md")


# ── BW1: bundled wheel exists and is a valid zip/wheel ───────────────────────

def test_bundled_wheel_exists():
    """BW1a: cub/dist/overseer-*.whl must exist."""
    wheels = list(DIST_DIR.glob("overseer-*.whl"))
    assert len(wheels) >= 1, (
        f"No overseer-*.whl found in {DIST_DIR}. "
        "Run scripts/make-wheel.sh to build and bundle the wheel."
    )


def test_bundled_wheel_is_valid_zip():
    """BW1b: the bundled wheel must be a valid zip file."""
    wheels = list(DIST_DIR.glob("overseer-*.whl"))
    assert len(wheels) >= 1, "No bundled wheel found."
    wheel = wheels[0]
    assert zipfile.is_zipfile(str(wheel)), f"{wheel} is not a valid zip/wheel file"


def test_bundled_wheel_contains_overseer_package():
    """BW1c: the wheel must contain the overseer/ package."""
    wheels = list(DIST_DIR.glob("overseer-*.whl"))
    assert len(wheels) >= 1, "No bundled wheel found."
    with zipfile.ZipFile(str(wheels[0])) as zf:
        names = zf.namelist()
    assert any(n.startswith("overseer/") for n in names), (
        "Wheel does not contain overseer/ package"
    )


def test_bundled_wheel_contains_dist_info():
    """BW1d: the wheel must contain a dist-info directory."""
    wheels = list(DIST_DIR.glob("overseer-*.whl"))
    assert len(wheels) >= 1, "No bundled wheel found."
    with zipfile.ZipFile(str(wheels[0])) as zf:
        names = zf.namelist()
    assert any(".dist-info/" in n for n in names), (
        "Wheel does not contain a dist-info directory"
    )


def test_bundled_wheel_version_matches():
    """BW1e: the bundled wheel filename must be overseer-0.1.0-py3-none-any.whl."""
    wheel = DIST_DIR / "overseer-0.1.0-py3-none-any.whl"
    assert wheel.exists(), (
        f"{wheel} does not exist. Expected overseer-0.1.0-py3-none-any.whl "
        "in cub/dist/."
    )


# ── BW2: /cub-setup installs from bundled wheel FIRST ────────────────────────

def test_cub_setup_skill_exists():
    """BW2a: cub/skills/cub-setup/SKILL.md must exist."""
    assert SKILL_PATH.exists(), f"{SKILL_PATH} does not exist"


def test_cub_setup_skill_installs_from_bundled_wheel_first():
    """BW2b: SKILL.md must install from the bundled wheel before trying git."""
    body = SKILL_PATH.read_text()
    # Must reference $CLAUDE_PLUGIN_ROOT/dist/*.whl as primary path
    assert "$CLAUDE_PLUGIN_ROOT" in body, (
        "SKILL.md must reference $CLAUDE_PLUGIN_ROOT for the bundled wheel path"
    )
    assert re.search(r'\$CLAUDE_PLUGIN_ROOT[^\n]*/dist/overseer', body), (
        "SKILL.md must reference $CLAUDE_PLUGIN_ROOT/dist/overseer-*.whl as primary install"
    )


def test_cub_setup_skill_install_order_bundled_before_git():
    """BW2c: SKILL.md must document bundled wheel install BEFORE git-based installs.

    Order check: position of bundled-wheel reference must precede position of
    the git URL reference in the document.
    """
    body = SKILL_PATH.read_text()
    bundled_pos = body.find("$CLAUDE_PLUGIN_ROOT")
    git_pos = body.find("git+https://github.com")
    assert bundled_pos >= 0, "SKILL.md must reference $CLAUDE_PLUGIN_ROOT (bundled wheel)"
    assert git_pos >= 0, "SKILL.md must reference git+https://github.com (git fallback)"
    assert bundled_pos < git_pos, (
        "SKILL.md: bundled wheel install must appear BEFORE the git fallback. "
        f"bundled_pos={bundled_pos}, git_pos={git_pos}"
    )


def test_cub_setup_skill_has_git_fallback():
    """BW2d: SKILL.md must have a git fallback (pipx or pip from git)."""
    body = SKILL_PATH.read_text()
    assert "git+https://github.com/npfluegel-star/cub.git" in body, (
        "SKILL.md must include git fallback URL"
    )


def test_cub_setup_skill_has_clear_failure_message():
    """BW2e: SKILL.md must document a clear actionable failure message (no crash)."""
    body = SKILL_PATH.read_text()
    # Must mention fail-safe / no crash / clear message
    assert re.search(r"do not crash|do NOT crash|actionable|fail.safe|clear.*message|message.*clear",
                     body, re.IGNORECASE), (
        "SKILL.md must document a clear actionable failure message with no crash"
    )


def test_cub_setup_command_has_bundled_wheel_reference():
    """BW2f: cub/commands/cub-setup.md must reference the bundled wheel install."""
    body = COMMAND_PATH.read_text()
    assert "$CLAUDE_PLUGIN_ROOT" in body or "bundled wheel" in body.lower(), (
        "cub-setup.md command must reference the bundled wheel install path"
    )


def test_cub_setup_command_documents_fallback_chain():
    """BW2g: cub-setup.md command must document the fallback chain order."""
    body = COMMAND_PATH.read_text()
    assert "git+https://github.com" in body or "git fallback" in body.lower(), (
        "cub-setup.md command must document the git fallback"
    )


# ── BW3: base install is light, [ml] is optional ────────────────────────────

def test_cub_setup_base_install_has_no_ml_in_primary_path():
    """BW3a: the primary bundled-wheel install must NOT include [ml]."""
    body = SKILL_PATH.read_text()
    # Find the primary install line (2a / PREFERRED section)
    # The pip install line for the bundled wheel must NOT have [ml]
    # We check: the first occurrence of pip install ... dist/overseer-*.whl
    # must NOT have [ml] on the same line.
    primary_match = re.search(
        r'pip install[^\n]*\$CLAUDE_PLUGIN_ROOT[^\n]*/dist/overseer[^\n]*\.whl([^\n]*)',
        body
    )
    assert primary_match, (
        "SKILL.md must contain a pip install line using $CLAUDE_PLUGIN_ROOT/dist/overseer-*.whl"
    )
    primary_suffix = primary_match.group(1)
    assert "[ml]" not in primary_suffix, (
        f"Primary bundled-wheel install line must NOT include [ml]. Found: {primary_match.group(0)!r}"
    )


def test_cub_setup_ml_documented_as_optional():
    """BW3b: SKILL.md must document [ml] as optional/power-user."""
    body = SKILL_PATH.read_text()
    assert re.search(r"\[ml\].*optional|optional.*\[ml\]|OPTIONAL.*\[ml\]|\[ml\].*OPTIONAL|power.user.*\[ml\]|\[ml\].*power.user",
                     body, re.IGNORECASE), (
        "SKILL.md must document [ml] as optional / power-user"
    )


def test_cub_setup_skill_has_light_base_note():
    """BW3c: SKILL.md must explicitly state the base install is light (no [ml])."""
    body = SKILL_PATH.read_text()
    assert re.search(r"light|LIGHT|no \[ml\]|without \[ml\]", body, re.IGNORECASE), (
        "SKILL.md must state the base install is light (no [ml])"
    )


# ── BW4: INSTALL.md documents bundled-wheel primary path ─────────────────────

def test_install_md_mentions_bundled_wheel():
    """BW4a: INSTALL.md must mention the bundled wheel as the primary install path."""
    body = INSTALL_MD.read_text()
    assert re.search(r"bundled wheel|bundled.wheel", body, re.IGNORECASE), (
        "INSTALL.md must mention the bundled wheel as the primary install method"
    )


def test_install_md_mentions_offline_install():
    """BW4b: INSTALL.md must state the bundled-wheel install works offline."""
    body = INSTALL_MD.read_text()
    assert re.search(r"offline", body, re.IGNORECASE), (
        "INSTALL.md must state the bundled-wheel install works offline"
    )


def test_install_md_documents_ml_as_optional():
    """BW4c: INSTALL.md must document [ml] as optional."""
    body = INSTALL_MD.read_text()
    assert re.search(r"\[ml\].*optional|optional.*\[ml\]|OPTIONAL.*\[ml\]", body, re.IGNORECASE), (
        "INSTALL.md must document [ml] as optional"
    )


def test_install_md_mentions_make_wheel_script():
    """BW4d: INSTALL.md must mention scripts/make-wheel.sh for rebuilding the wheel."""
    body = INSTALL_MD.read_text()
    assert re.search(r"make-wheel|make_wheel", body, re.IGNORECASE), (
        "INSTALL.md must mention scripts/make-wheel.sh for rebuilding the bundled wheel"
    )


def test_install_md_states_wheel_must_be_rebuilt_on_change():
    """BW4e: INSTALL.md must state the bundled wheel must be rebuilt when overseer changes."""
    body = INSTALL_MD.read_text()
    assert re.search(r"rebuild|rebuilt|refresh", body, re.IGNORECASE), (
        "INSTALL.md must state the bundled wheel must be rebuilt when overseer changes"
    )


# ── BW5: gitignore does not suppress cub/dist/ ───────────────────────────────

def test_gitignore_does_not_suppress_cub_dist():
    """BW5: .gitignore must not blanket-ignore cub/dist/ (the bundled wheel is committed)."""
    gitignore_path = pathlib.Path(".gitignore")
    if not gitignore_path.exists():
        return  # no .gitignore — nothing to check
    body = gitignore_path.read_text()
    # If there is a dist/ rule, there must also be a !cub/dist/ negation
    has_dist_rule = re.search(r"^/dist/|^dist/$|^\*\*/dist/", body, re.MULTILINE)
    has_negation = "!cub/dist/" in body
    if has_dist_rule:
        assert has_negation, (
            ".gitignore has a dist/ ignore rule but is missing the '!cub/dist/' negation "
            "that allows the bundled wheel to be committed."
        )


# ── BW6: scripts/make-wheel.sh exists ────────────────────────────────────────

def test_make_wheel_script_exists():
    """BW6: scripts/make-wheel.sh must exist."""
    p = pathlib.Path("scripts/make-wheel.sh")
    assert p.exists(), "scripts/make-wheel.sh does not exist"


def test_make_wheel_script_copies_to_cub_dist():
    """BW6b: scripts/make-wheel.sh must copy the wheel to cub/dist/."""
    body = pathlib.Path("scripts/make-wheel.sh").read_text()
    assert "cub/dist" in body, "scripts/make-wheel.sh must copy the wheel to cub/dist/"


def test_make_wheel_script_runs_python_m_build():
    """BW6c: scripts/make-wheel.sh must invoke python -m build --wheel."""
    body = pathlib.Path("scripts/make-wheel.sh").read_text()
    assert re.search(r"python.*-m build|m build.*--wheel", body), (
        "scripts/make-wheel.sh must invoke python -m build --wheel"
    )


# ── BW7: wheel freshness — bundled wheel must contain current key commands ────

_REQUIRED_COMMANDS = [
    "review-capture",
    "review-grade",
    "review-next",
    "maintain",
    "patterns",
    "activity-add",
    "review-db-path",
]


def _wheel_cli_content() -> str:
    """Return the text of overseer/cli.py from the bundled wheel."""
    wheels = list(DIST_DIR.glob("overseer-*.whl"))
    assert len(wheels) >= 1, "No bundled wheel found in cub/dist/."
    with zipfile.ZipFile(str(wheels[0])) as zf:
        cli_entries = [n for n in zf.namelist() if n == "overseer/cli.py"]
        assert cli_entries, "Bundled wheel does not contain overseer/cli.py"
        return zf.read(cli_entries[0]).decode("utf-8")


def test_bundled_wheel_contains_review_capture():
    """BW7a: bundled wheel cli.py must contain 'review-capture' (freshness guard)."""
    content = _wheel_cli_content()
    assert "review-capture" in content, (
        "Bundled wheel is STALE: 'review-capture' not found in overseer/cli.py. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_contains_review_grade():
    """BW7b: bundled wheel cli.py must contain 'review-grade' (freshness guard)."""
    content = _wheel_cli_content()
    assert "review-grade" in content, (
        "Bundled wheel is STALE: 'review-grade' not found in overseer/cli.py. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_contains_review_next():
    """BW7c: bundled wheel cli.py must contain 'review-next' (freshness guard)."""
    content = _wheel_cli_content()
    assert "review-next" in content, (
        "Bundled wheel is STALE: 'review-next' not found in overseer/cli.py. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_contains_maintain():
    """BW7d: bundled wheel cli.py must contain 'maintain' command (freshness guard)."""
    content = _wheel_cli_content()
    assert "maintain" in content, (
        "Bundled wheel is STALE: 'maintain' not found in overseer/cli.py. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_contains_patterns():
    """BW7e: bundled wheel cli.py must contain 'patterns' command (freshness guard)."""
    content = _wheel_cli_content()
    assert "patterns" in content, (
        "Bundled wheel is STALE: 'patterns' not found in overseer/cli.py. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_contains_activity_add():
    """BW7f: bundled wheel cli.py must contain 'activity-add' (freshness guard)."""
    content = _wheel_cli_content()
    assert "activity-add" in content, (
        "Bundled wheel is STALE: 'activity-add' not found in overseer/cli.py. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_contains_review_db_path():
    """BW7g: bundled wheel cli.py must contain 'review-db-path' (freshness guard)."""
    content = _wheel_cli_content()
    assert "review-db-path" in content, (
        "Bundled wheel is STALE: 'review-db-path' not found in overseer/cli.py. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_all_required_commands_present():
    """BW7h: bundled wheel must contain ALL required learning-loop commands (combined guard)."""
    content = _wheel_cli_content()
    missing = [cmd for cmd in _REQUIRED_COMMANDS if cmd not in content]
    assert not missing, (
        f"Bundled wheel is STALE — missing commands: {missing}. "
        "Run scripts/make-wheel.sh and commit the result."
    )


def test_bundled_wheel_version_matches_pyproject():
    """BW7i: wheel's dist-info METADATA version must match pyproject.toml version."""
    # Read version from pyproject.toml
    pyproject_text = pathlib.Path("pyproject.toml").read_text()
    version_match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
    assert version_match, "Could not parse version from pyproject.toml"
    expected_version = version_match.group(1)

    # Read version from wheel METADATA
    wheels = list(DIST_DIR.glob("overseer-*.whl"))
    assert len(wheels) >= 1, "No bundled wheel found in cub/dist/."
    with zipfile.ZipFile(str(wheels[0])) as zf:
        metadata_entries = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA")]
        assert metadata_entries, "Bundled wheel has no dist-info/METADATA entry"
        metadata_text = zf.read(metadata_entries[0]).decode("utf-8")

    wheel_version_match = re.search(r"^Version:\s*(.+)$", metadata_text, re.MULTILINE)
    assert wheel_version_match, "Could not parse Version from wheel METADATA"
    wheel_version = wheel_version_match.group(1).strip()

    assert wheel_version == expected_version, (
        f"Wheel version '{wheel_version}' does not match pyproject.toml version '{expected_version}'. "
        "Run scripts/make-wheel.sh to rebuild with the correct version."
    )


# ── BW8: wheel source-match — byte-identical staleness gate ──────────────────

def _wheel_source_bytes(entry_name: str) -> bytes:
    """Return the raw bytes of `entry_name` from the bundled wheel."""
    wheels = list(DIST_DIR.glob("overseer-*.whl"))
    assert len(wheels) >= 1, "No bundled wheel found in cub/dist/."
    with zipfile.ZipFile(str(wheels[0])) as zf:
        entries = [n for n in zf.namelist() if n == entry_name]
        assert entries, f"Bundled wheel does not contain {entry_name}"
        return zf.read(entries[0])


def test_bundled_wheel_cli_py_byte_identical_to_repo_source():
    """BW8a: overseer/cli.py in the bundled wheel must be BYTE-IDENTICAL to the
    repo's current overseer/cli.py.

    This is a real staleness gate: the existing BW7 tests only check command-
    string presence, so a stale-but-has-commands wheel passes BW7.  This test
    catches any divergence between wheel and source.  If this fails, run
    `bash scripts/make-wheel.sh` and recommit the wheel.
    """
    wheel_bytes = _wheel_source_bytes("overseer/cli.py")
    repo_bytes = pathlib.Path("overseer/cli.py").read_bytes()
    assert wheel_bytes == repo_bytes, (
        "Bundled wheel is STALE: overseer/cli.py in the wheel differs from the "
        "repo source.  Run `bash scripts/make-wheel.sh` to rebuild and recommit."
    )


def test_bundled_wheel_store_py_byte_identical_to_repo_source():
    """BW8b: overseer/store.py in the bundled wheel must be BYTE-IDENTICAL to the
    repo's current overseer/store.py.

    guards: a stale store means new columns, migrations, or helpers added to
    store.py are absent from the installed wheel — silent runtime failures when
    CLI calls a method that doesn't exist yet.  Run `bash scripts/make-wheel.sh`
    if this fails.
    """
    wheel_bytes = _wheel_source_bytes("overseer/store.py")
    repo_bytes = pathlib.Path("overseer/store.py").read_bytes()
    assert wheel_bytes == repo_bytes, (
        "Bundled wheel is STALE: overseer/store.py in the wheel differs from the "
        "repo source.  Run `bash scripts/make-wheel.sh` to rebuild and recommit."
    )


# ── BW9: scripts/make-wheel.sh is CI-portable (no hardcoded .venv only) ─────

def test_make_wheel_script_has_system_python_fallback():
    """BW9: scripts/make-wheel.sh must NOT use .venv/bin as the sole interpreter path.

    The script must include a fallback to a system python (python3, python, or
    $VIRTUAL_ENV) so it works in CI environments where no .venv exists.
    A future regression that re-hardcodes .venv (breaking CI) is caught here.
    """
    import re
    body = pathlib.Path("scripts/make-wheel.sh").read_text()

    # Must reference at least one system-python fallback
    has_python3 = bool(re.search(r'\bpython3\b', body))
    has_bare_python = bool(re.search(r'command -v python\b|"\bpython\b"|\bpython\b\s', body))
    has_virtual_env = bool(re.search(r'\$VIRTUAL_ENV', body))

    has_fallback = has_python3 or has_bare_python or has_virtual_env
    assert has_fallback, (
        "scripts/make-wheel.sh must include a fallback interpreter path "
        "(python3, $VIRTUAL_ENV, or bare python) so it works in CI without a .venv. "
        "Do not hardcode .venv/bin as the only interpreter."
    )

    # The .venv path must NOT be used as the sole/unconditional invocation;
    # there must be a conditional (if/elif/else) guarding its use.
    # Check: every occurrence of '.venv/bin/python' must be inside an if-block,
    # not a bare unconditional command.
    unconditional = re.findall(r'^\s*\.venv/bin/(?:pip|python)', body, re.MULTILINE)
    assert not unconditional, (
        "scripts/make-wheel.sh has unconditional '.venv/bin/' invocations. "
        f"Found: {unconditional}. "
        "Wrap them in an 'if [[ -x .venv/bin/python ]]' guard with a system-python fallback."
    )
