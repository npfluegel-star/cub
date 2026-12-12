from overseer.rubric import format_principles, normalize, is_duplicate


def test_format_groups_by_domain_and_includes_ids():
    ps = [{"id": "p1", "text": "no swallowed errors", "domain": "bad-guardrail"},
          {"id": "p2", "text": "stop when tests pass", "domain": "stop-gate"}]
    out = format_principles(ps)
    assert "LEARNED PRINCIPLES" in out
    assert "bad-guardrail" in out and "stop-gate" in out
    assert "[p1] no swallowed errors" in out and "[p2] stop when tests pass" in out


def test_format_empty_is_empty_string():
    assert format_principles([]) == ""


def test_normalize_and_dedupe():
    assert normalize("  No  Swallowed Errors. ") == "no swallowed errors"
    existing = [{"text": "No swallowed errors"}]
    assert is_duplicate("no swallowed errors.", existing) is True
    assert is_duplicate("always add a README", existing) is False
