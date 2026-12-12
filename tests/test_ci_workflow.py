# tests/test_ci_workflow.py
"""
Structural tests for .github/workflows/ci.yml.

Guards the CI configuration itself so it cannot silently break.
Uses pyyaml (already a project dependency) to parse the workflow.

Checks:
  CI1 -- file exists and is valid YAML
  CI2 -- defines the three required jobs: base, ml, wheel-freshness
  CI3 -- runs on push + pull_request triggers
  CI4 -- base job installs .[dev] and runs pytest
  CI5 -- ml job installs .[dev,ml] and runs pytest
  CI6 -- wheel-freshness job checks the COMMITTED wheel with BW8 (no rebuild first)
  CI7 -- uses current pinned action versions (checkout@v4, setup-python@v5)
"""
import pathlib
import yaml

WORKFLOW_PATH = pathlib.Path(".github/workflows/ci.yml")


def _load_workflow() -> dict:
    """Parse and return the CI workflow as a dict."""
    assert WORKFLOW_PATH.exists(), (
        f"{WORKFLOW_PATH} does not exist. "
        "Create .github/workflows/ci.yml per the project spec."
    )
    with WORKFLOW_PATH.open() as f:
        doc = yaml.safe_load(f)
    assert isinstance(doc, dict), "ci.yml did not parse to a YAML mapping"
    return doc


def _get_on_block(doc: dict) -> object:
    """Return the 'on' trigger block.

    pyyaml's safe_load parses the bare YAML key 'on' as Python True (boolean)
    because 'on' is a YAML 1.1 boolean.  GitHub Actions workflows use 'on:' as
    a plain mapping key.  We check both representations to be robust.
    """
    # pyyaml >= 6 with default loader maps bare 'on' -> True
    return doc.get(True, doc.get("on", {}))


# ── CI1: file exists and is valid YAML ───────────────────────────────────────

def test_ci_workflow_file_exists():
    """CI1a: .github/workflows/ci.yml must exist."""
    assert WORKFLOW_PATH.exists(), f"{WORKFLOW_PATH} does not exist"


def test_ci_workflow_is_valid_yaml():
    """CI1b: ci.yml must be parseable as valid YAML."""
    _load_workflow()  # raises if invalid


# ── CI2: required jobs present ───────────────────────────────────────────────

def test_ci_workflow_has_base_job():
    """CI2a: ci.yml must define a 'base' job."""
    doc = _load_workflow()
    jobs = doc.get("jobs", {})
    assert "base" in jobs, f"ci.yml missing 'base' job; found jobs: {list(jobs)}"


def test_ci_workflow_has_ml_job():
    """CI2b: ci.yml must define an 'ml' job."""
    doc = _load_workflow()
    jobs = doc.get("jobs", {})
    assert "ml" in jobs, f"ci.yml missing 'ml' job; found jobs: {list(jobs)}"


def test_ci_workflow_has_wheel_freshness_job():
    """CI2c: ci.yml must define a 'wheel-freshness' job."""
    doc = _load_workflow()
    jobs = doc.get("jobs", {})
    assert "wheel-freshness" in jobs, (
        f"ci.yml missing 'wheel-freshness' job; found jobs: {list(jobs)}"
    )


# ── CI3: triggers ─────────────────────────────────────────────────────────────

def test_ci_workflow_triggers_on_push():
    """CI3a: ci.yml must trigger on 'push'.

    Note: pyyaml parses bare 'on' as Python True; _get_on_block() handles both.
    """
    doc = _load_workflow()
    on = _get_on_block(doc)
    # 'on' can be a dict or a list (bare string form)
    if isinstance(on, dict):
        assert "push" in on, f"ci.yml 'on' block missing 'push'; got keys: {list(on)}"
    elif isinstance(on, list):
        assert "push" in on, f"ci.yml 'on' list missing 'push'; got: {on}"
    else:
        assert False, f"Unexpected 'on' value type: {type(on)}"


def test_ci_workflow_triggers_on_pull_request():
    """CI3b: ci.yml must trigger on 'pull_request'.

    Note: pyyaml parses bare 'on' as Python True; _get_on_block() handles both.
    """
    doc = _load_workflow()
    on = _get_on_block(doc)
    if isinstance(on, dict):
        assert "pull_request" in on, (
            f"ci.yml 'on' block missing 'pull_request'; got keys: {list(on)}"
        )
    elif isinstance(on, list):
        assert "pull_request" in on, (
            f"ci.yml 'on' list missing 'pull_request'; got: {on}"
        )
    else:
        assert False, f"Unexpected 'on' value type: {type(on)}"


# ── CI4: base job correctness ─────────────────────────────────────────────────

def _steps_as_text(job: dict) -> str:
    """Return all step run + uses fields as a single string for pattern matching."""
    parts = []
    for step in job.get("steps", []):
        if "run" in step:
            parts.append(step["run"])
        if "uses" in step:
            parts.append(step["uses"])
        if "with" in step:
            parts.append(str(step["with"]))
    return "\n".join(parts)


def test_base_job_installs_dev_deps():
    """CI4a: base job must install .[dev] (pip install -e '.[dev]')."""
    doc = _load_workflow()
    text = _steps_as_text(doc["jobs"]["base"])
    assert ".[dev]" in text, (
        "base job must run 'pip install -e \".[dev]\"'; not found in steps"
    )


def test_base_job_runs_pytest():
    """CI4b: base job must run pytest."""
    doc = _load_workflow()
    text = _steps_as_text(doc["jobs"]["base"])
    assert "pytest" in text, "base job must invoke pytest; not found in steps"


def test_base_job_matrix_includes_python_311():
    """CI4c: base job matrix must include Python 3.11."""
    doc = _load_workflow()
    matrix = doc["jobs"]["base"].get("strategy", {}).get("matrix", {})
    versions = matrix.get("python-version", [])
    assert "3.11" in versions, (
        f"base job matrix missing Python 3.11; got: {versions}"
    )


def test_base_job_matrix_includes_python_312():
    """CI4d: base job matrix must include Python 3.12."""
    doc = _load_workflow()
    matrix = doc["jobs"]["base"].get("strategy", {}).get("matrix", {})
    versions = matrix.get("python-version", [])
    assert "3.12" in versions, (
        f"base job matrix missing Python 3.12; got: {versions}"
    )


def test_base_job_matrix_includes_python_313():
    """CI4e: base job matrix must include Python 3.13."""
    doc = _load_workflow()
    matrix = doc["jobs"]["base"].get("strategy", {}).get("matrix", {})
    versions = matrix.get("python-version", [])
    assert "3.13" in versions, (
        f"base job matrix missing Python 3.13; got: {versions}"
    )


# ── CI5: ml job correctness ───────────────────────────────────────────────────

def test_ml_job_installs_dev_ml_deps():
    """CI5a: ml job must install .[dev,ml]."""
    doc = _load_workflow()
    text = _steps_as_text(doc["jobs"]["ml"])
    assert ".[dev,ml]" in text, (
        "ml job must run 'pip install -e \".[dev,ml]\"'; not found in steps"
    )


def test_ml_job_runs_pytest():
    """CI5b: ml job must run pytest."""
    doc = _load_workflow()
    text = _steps_as_text(doc["jobs"]["ml"])
    assert "pytest" in text, "ml job must invoke pytest; not found in steps"


def test_ml_job_matrix_includes_python_311():
    """CI5c: ml job matrix must include Python 3.11."""
    doc = _load_workflow()
    matrix = doc["jobs"]["ml"].get("strategy", {}).get("matrix", {})
    versions = matrix.get("python-version", [])
    assert "3.11" in versions, (
        f"ml job matrix missing Python 3.11; got: {versions}"
    )


def test_ml_job_matrix_includes_python_312():
    """CI5d: ml job matrix must include Python 3.12."""
    doc = _load_workflow()
    matrix = doc["jobs"]["ml"].get("strategy", {}).get("matrix", {})
    versions = matrix.get("python-version", [])
    assert "3.12" in versions, (
        f"ml job matrix missing Python 3.12; got: {versions}"
    )


# ── CI6: wheel-freshness job correctness ─────────────────────────────────────
#
# The wheel-freshness job must check the COMMITTED wheel against repo source
# WITHOUT rebuilding first.  Rebuilding before the check overwrites cub/dist/
# with a fresh wheel, making BW8 trivially pass and defeating the staleness
# gate.  The correct pattern: checkout → install dev deps → run BW8.

def test_wheel_freshness_job_runs_bw8_test():
    """CI6a: wheel-freshness job must run pytest on tests/test_bundled_wheel.py (BW8)."""
    doc = _load_workflow()
    text = _steps_as_text(doc["jobs"]["wheel-freshness"])
    assert "test_bundled_wheel.py" in text, (
        "wheel-freshness job must run 'pytest tests/test_bundled_wheel.py' (BW8 byte-match); "
        "not found in steps"
    )


def test_wheel_freshness_job_installs_dev_deps():
    """CI6b: wheel-freshness job must install .[dev]."""
    doc = _load_workflow()
    text = _steps_as_text(doc["jobs"]["wheel-freshness"])
    assert ".[dev]" in text, (
        "wheel-freshness job must run 'pip install -e \".[dev]\"'; not found in steps"
    )


def test_wheel_freshness_job_does_not_rebuild_wheel():
    """CI6c: wheel-freshness job must NOT run make-wheel.sh before the BW8 check.

    Running make-wheel.sh before the byte-match test overwrites cub/dist/ with
    a freshly built wheel, so BW8 trivially passes regardless of whether the
    COMMITTED wheel was stale.  This is the self-defeating anti-pattern that
    CI6c guards against.  If this test fails, remove the make-wheel.sh step
    from the wheel-freshness job.
    """
    doc = _load_workflow()
    job = doc["jobs"]["wheel-freshness"]
    steps = job.get("steps", [])

    # Find the position of the BW8 pytest step
    bw8_index = None
    make_wheel_index = None
    for i, step in enumerate(steps):
        run_text = step.get("run", "")
        if "test_bundled_wheel.py" in run_text:
            bw8_index = i
        if "make-wheel.sh" in run_text:
            make_wheel_index = i

    assert bw8_index is not None, (
        "wheel-freshness job must run 'pytest tests/test_bundled_wheel.py'; "
        "not found in steps (CI6a already checks this)"
    )

    # make-wheel.sh must not appear at all in the job (not before, not after)
    assert make_wheel_index is None, (
        "wheel-freshness job MUST NOT call scripts/make-wheel.sh. "
        "Rebuilding the wheel before the BW8 check overwrites cub/dist/ with a "
        "fresh wheel, making the staleness gate trivially pass even when the "
        "committed wheel is stale.  Remove the make-wheel.sh step from this job. "
        f"Found make-wheel.sh at step index {make_wheel_index}, "
        f"pytest/BW8 at step index {bw8_index}."
    )


# ── CI7: pinned action versions ───────────────────────────────────────────────

def _all_uses(doc: dict) -> list:
    """Collect all 'uses' strings from all job steps."""
    uses_list = []
    for job in doc.get("jobs", {}).values():
        for step in job.get("steps", []):
            if "uses" in step:
                uses_list.append(step["uses"])
    return uses_list


def test_uses_checkout_v4():
    """CI7a: all checkout steps must use actions/checkout@v4."""
    doc = _load_workflow()
    uses = _all_uses(doc)
    checkout_uses = [u for u in uses if "actions/checkout" in u]
    assert checkout_uses, "ci.yml must use actions/checkout"
    for u in checkout_uses:
        assert u == "actions/checkout@v4", (
            f"Expected actions/checkout@v4, got: {u!r}"
        )


def test_uses_setup_python_v5():
    """CI7b: all setup-python steps must use actions/setup-python@v5."""
    doc = _load_workflow()
    uses = _all_uses(doc)
    setup_uses = [u for u in uses if "actions/setup-python" in u]
    assert setup_uses, "ci.yml must use actions/setup-python"
    for u in setup_uses:
        assert u == "actions/setup-python@v5", (
            f"Expected actions/setup-python@v5, got: {u!r}"
        )
