# tests/test_cli_crosscheck_round.py
"""Task 2: looped diversified crosscheck — crosscheck-round-record (write) +
crosscheck-rounds (read), with the machine-anchored integrity guard."""
import json
import sqlite3
import pathlib
from overseer.store import Store
from tests.test_cli_core import _run


def _record(db, **kw):
    argv = ["crosscheck-round-record", "--db", db]
    for k, v in kw.items():
        argv += ["--" + k.replace("_", "-"), str(v)]
    return _run(argv)


def test_round_record_writes_row(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="r1", item="item-A", round_n=1, method="falsify",
                      verdict="objection", confidence=0.4, machine_anchored=0)
    assert rc == 0
    res = json.loads(out)
    assert res["id"] == "r1"
    assert res["item"] == "item-A"
    assert res["round_n"] == 1
    assert res["method"] == "falsify"
    assert res["machine_anchored"] == 0

    rows = Store(db).list_crosscheck_rounds("item-A")
    assert len(rows) == 1
    assert rows[0]["method"] == "falsify"


def test_round_record_what_varied_persisted(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, _ = _record(db, id="r1", item="item-A", round_n=2, method="sensitivity-sweep",
                    verdict="holds", confidence=0.9, machine_anchored=1,
                    what_varied="growth rate +/- 20%", check_command="exit 0")
    assert rc == 0
    rows = Store(db).list_crosscheck_rounds("item-A")
    assert rows[0]["what_varied"] == "growth rate +/- 20%"


def test_integrity_guard_falsify_machine_anchored_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="bad1", item="item-A", round_n=1, method="falsify",
                      verdict="x", confidence=0.5, machine_anchored=1)
    assert rc == 1
    # No row written
    assert Store(db).list_crosscheck_rounds("item-A") == []


def test_integrity_guard_opposite_assumptions_machine_anchored_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="bad2", item="item-A", round_n=1, method="opposite-assumptions",
                      verdict="x", confidence=0.5, machine_anchored=1)
    assert rc == 1
    assert Store(db).list_crosscheck_rounds("item-A") == []


def test_machine_method_machine_anchored_succeeds(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="ok1", item="item-A", round_n=1, method="independent-rederivation",
                      verdict="agrees", confidence=0.95, machine_anchored=1,
                      check_command="exit 0")
    assert rc == 0
    res = json.loads(out)
    assert res["machine_anchored"] == 1
    assert res["evidence_ok"] == 1


def test_falsify_machine_anchored_zero_is_fine(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, _ = _record(db, id="ok2", item="item-A", round_n=1, method="falsify",
                    verdict="objection", confidence=0.3, machine_anchored=0)
    assert rc == 0


# ── crosscheck-rounds (read) ──────────────────────────────────────────────────

def test_rounds_distinct_method_credit(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    _record(db, id="r1", item="A", round_n=1, method="falsify",
            verdict="v", confidence=0.4, machine_anchored=0)
    _record(db, id="r2", item="A", round_n=2, method="sensitivity-sweep",
            verdict="v", confidence=0.9, machine_anchored=1, check_command="exit 0")
    _record(db, id="r3", item="A", round_n=3, method="independent-rederivation",
            verdict="v", confidence=0.9, machine_anchored=1, check_command="exit 0")

    rc, out = _run(["crosscheck-rounds", "--db", db, "--item", "A"])
    assert rc == 0
    res = json.loads(out)
    assert res["item"] == "A"
    assert len(res["rounds"]) == 3
    assert res["independent_n"] == 3
    assert sorted(res["distinct_methods"]) == ["falsify", "independent-rederivation", "sensitivity-sweep"]
    # falsify(0.5) + sensitivity-sweep(1.0) + independent-rederivation(1.0) = 2.5
    assert res["weighted_convergence"] == 2.5
    assert res["machine_anchored_rounds"] == 2


def test_rounds_repeated_method_does_not_raise_independence(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    _record(db, id="r1", item="A", round_n=1, method="falsify",
            verdict="v", confidence=0.4, machine_anchored=0)
    _record(db, id="r2", item="A", round_n=2, method="falsify",
            verdict="v", confidence=0.4, machine_anchored=0)

    rc, out = _run(["crosscheck-rounds", "--db", db, "--item", "A"])
    assert rc == 0
    res = json.loads(out)
    assert len(res["rounds"]) == 2
    assert res["independent_n"] == 1
    assert res["weighted_convergence"] == 0.5
    assert res["machine_anchored_rounds"] == 0


def test_rounds_machine_anchored_rounds_counts_stored_flag(tmp_path):
    """machine_anchored_rounds counts STORED per-round flags, not method-based credit."""
    db = str(tmp_path / "o.db")
    Store(db)
    _record(db, id="r1", item="A", round_n=1, method="falsify",
            verdict="v", confidence=0.4, machine_anchored=0)
    _record(db, id="r2", item="A", round_n=2, method="sensitivity-sweep",
            verdict="v", confidence=0.9, machine_anchored=1, check_command="exit 0")
    grounding = tmp_path / "grounding.json"
    grounding.write_text(json.dumps({"arr_usd": 1.0}))
    _record(db, id="r3", item="A", round_n=3, method="real-data",
            verdict="v", confidence=0.9, machine_anchored=1, grounding_path=str(grounding))

    rc, out = _run(["crosscheck-rounds", "--db", db, "--item", "A"])
    res = json.loads(out)
    assert res["machine_anchored_rounds"] == 2


def test_rounds_empty_item(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _run(["crosscheck-rounds", "--db", db, "--item", "none"])
    assert rc == 0
    res = json.loads(out)
    assert res["rounds"] == []
    assert res["independent_n"] == 0
    assert res["weighted_convergence"] == 0
    assert res["machine_anchored_rounds"] == 0


# ── B1: evidence gate for machine-anchored rounds ─────────────────────────────

def _git_repo(tmp_path):
    """Create a tmp git repo with one committed file. Returns its path (str)."""
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "f.txt").write_text("hello\n")
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@e"}
    import os
    e = {**os.environ, **env}
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True, env=e)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True, env=e)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, env=e)
    return str(repo)


def test_machine_anchored_no_evidence_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="ne1", item="A", round_n=1, method="independent-rederivation",
                      verdict="agrees", confidence=0.9, machine_anchored=1)
    assert rc == 1
    assert Store(db).list_crosscheck_rounds("A") == []


def test_grounding_path_valid_writes_row(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    g = tmp_path / "grounding.json"
    g.write_text(json.dumps({"arr_usd": 1.0}))
    rc, out = _record(db, id="g1", item="A", round_n=1, method="real-data",
                      verdict="agrees", confidence=0.9, machine_anchored=1,
                      grounding_path=str(g))
    assert rc == 0
    res = json.loads(out)
    assert res["evidence_ok"] == 1
    rows = Store(db).list_crosscheck_rounds("A")
    assert len(rows) == 1
    assert rows[0]["grounding_path"] == str(g)
    assert rows[0]["evidence_ok"] == 1


def test_grounding_path_missing_file_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, _ = _record(db, id="g2", item="A", round_n=1, method="real-data",
                    verdict="agrees", confidence=0.9, machine_anchored=1,
                    grounding_path=str(tmp_path / "nope.json"))
    assert rc == 1
    assert Store(db).list_crosscheck_rounds("A") == []


def test_grounding_path_invalid_json_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    g = tmp_path / "bad.json"
    g.write_text("{not json")
    rc, _ = _record(db, id="g3", item="A", round_n=1, method="real-data",
                    verdict="agrees", confidence=0.9, machine_anchored=1,
                    grounding_path=str(g))
    assert rc == 1
    assert Store(db).list_crosscheck_rounds("A") == []


def test_grounding_path_empty_object_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    g = tmp_path / "empty.json"
    g.write_text(json.dumps({}))
    rc, _ = _record(db, id="g4", item="A", round_n=1, method="real-data",
                    verdict="agrees", confidence=0.9, machine_anchored=1,
                    grounding_path=str(g))
    assert rc == 1
    assert Store(db).list_crosscheck_rounds("A") == []


def test_grounding_path_metadata_only_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    g = tmp_path / "meta.json"
    g.write_text(json.dumps({"_metadata": {"source": "x"}}))
    rc, _ = _record(db, id="g5", item="A", round_n=1, method="real-data",
                    verdict="agrees", confidence=0.9, machine_anchored=1,
                    grounding_path=str(g))
    assert rc == 1
    assert Store(db).list_crosscheck_rounds("A") == []


def test_check_command_exit_zero_writes_row(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="c1", item="A", round_n=1, method="sensitivity-sweep",
                      verdict="holds", confidence=0.9, machine_anchored=1,
                      check_command="exit 0")
    assert rc == 0
    res = json.loads(out)
    assert res["evidence_ok"] == 1
    rows = Store(db).list_crosscheck_rounds("A")
    assert rows[0]["check_exit"] == 0
    assert rows[0]["evidence_ok"] == 1
    assert "exit=0" in rows[0]["check_output"]


def test_check_command_nonzero_exit_still_evidence(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="c2", item="A", round_n=1, method="sensitivity-sweep",
                      verdict="diverges", confidence=0.9, machine_anchored=1,
                      check_command="sh -c 'exit 3'")
    assert rc == 0
    res = json.loads(out)
    assert res["evidence_ok"] == 1
    rows = Store(db).list_crosscheck_rounds("A")
    assert rows[0]["check_exit"] == 3
    assert rows[0]["evidence_ok"] == 1


def test_check_command_vacuous_with_target_rejected(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    repo = _git_repo(tmp_path)
    # "true" passes on the clean baseline → vacuous → rejected.
    rc, _ = _record(db, id="v1", item="A", round_n=1, method="independent-rederivation",
                    verdict="agrees", confidence=0.9, machine_anchored=1,
                    check_command="true", target=repo)
    assert rc == 1
    assert Store(db).list_crosscheck_rounds("A") == []


def test_check_command_non_vacuous_with_target_writes_row(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    repo = _git_repo(tmp_path)
    # "false" fails on the clean baseline → non-vacuous → accepted.
    rc, out = _record(db, id="v2", item="A", round_n=1, method="independent-rederivation",
                      verdict="agrees", confidence=0.9, machine_anchored=1,
                      check_command="false", target=repo)
    assert rc == 0
    res = json.loads(out)
    assert res["evidence_ok"] == 1
    rows = Store(db).list_crosscheck_rounds("A")
    assert rows[0]["baseline_failed"] == 1
    assert rows[0]["evidence_ok"] == 1


def test_machine_anchored_zero_needs_no_evidence(tmp_path):
    db = str(tmp_path / "o.db")
    Store(db)
    rc, out = _record(db, id="z1", item="A", round_n=1, method="falsify",
                      verdict="objection", confidence=0.3, machine_anchored=0)
    assert rc == 0
    res = json.loads(out)
    assert res["evidence_ok"] is None
    rows = Store(db).list_crosscheck_rounds("A")
    assert rows[0]["evidence_ok"] is None
    assert rows[0]["check_command"] is None
