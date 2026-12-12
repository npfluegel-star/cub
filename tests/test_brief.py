import pytest
from overseer.brief import load_brief


def _write(tmp_path, text):
    p = tmp_path / "brief.yaml"
    p.write_text(text)
    return str(p)


def test_load_full_brief(tmp_path):
    path = _write(tmp_path, """
goal: Build a thing
check_command: pytest -q
target_dir: /repo
acceptance_criteria:
  - tests pass
  - has a README
constraints:
  - do not edit tests/
max_iterations: 3
""")
    b = load_brief(path)
    assert b.goal == "Build a thing"
    assert b.check_command == "pytest -q"
    assert b.acceptance_criteria == ["tests pass", "has a README"]
    assert b.max_iterations == 3


def test_defaults_applied(tmp_path):
    path = _write(tmp_path, "goal: G\ncheck_command: 'true'\ntarget_dir: /r\n")
    b = load_brief(path)
    assert b.acceptance_criteria == []
    assert b.constraints == []
    assert b.max_iterations == 5


def test_missing_required_key_raises(tmp_path):
    path = _write(tmp_path, "goal: G\ntarget_dir: /r\n")
    with pytest.raises(ValueError, match="check_command"):
        load_brief(path)


def test_durability_fields_default_none(tmp_path):
    from overseer.brief import load_brief
    p = tmp_path / "b.yaml"; p.write_text("goal: G\ncheck_command: 'true'\ntarget_dir: /r\n")
    b = load_brief(str(p))
    assert b.max_wall_seconds_per_iteration is None and b.max_turns_per_iteration is None


def test_durability_fields_parsed(tmp_path):
    from overseer.brief import load_brief
    p = tmp_path / "b.yaml"
    p.write_text("goal: G\ncheck_command: 'true'\ntarget_dir: /r\nmax_turns_per_iteration: 12\nmax_wall_seconds_total: 60\n")
    b = load_brief(str(p))
    assert b.max_turns_per_iteration == 12 and b.max_wall_seconds_total == 60
