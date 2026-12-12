# tests/test_intake_check.py
import subprocess
from overseer.intake import baseline_fails, CheckPlan


def _repo(tmp_path):
    r = tmp_path / "repo"; r.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t.t"); g("config", "user.name", "t")
    (r / "README.md").write_text("x"); g("add", "-A"); g("commit", "-q", "-m", "seed")
    return str(r)


def test_baseline_fails_rejects_vacuous_check(tmp_path):
    repo = _repo(tmp_path)
    # a check that passes on the bare repo -> NOT a valid gate -> baseline_fails == False
    assert baseline_fails(CheckPlan("python3 -c \"import sys; sys.exit(0)\"", {}), repo) is False


def test_baseline_fails_accepts_discriminating_check(tmp_path):
    repo = _repo(tmp_path)
    # solution.py absent on the bare repo -> check fails -> baseline_fails == True
    assert baseline_fails(CheckPlan("test -f solution.py", {}), repo) is True


def test_baseline_fails_materializes_test_files(tmp_path):
    repo = _repo(tmp_path)
    cp = CheckPlan("python3 acc.py", {"acc.py": "import os,sys; sys.exit(0 if os.path.exists('solution.py') else 1)"})
    assert baseline_fails(cp, repo) is True  # acc.py present but solution.py absent -> fails -> True
