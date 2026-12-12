from overseer.dashboard.view_models import job_row, iteration_row, probe_row, principle_summary


def test_job_row_needs_attention():
    j = {"job_id": "j1", "status": "running", "goal": "g", "heartbeat_at": 1.0}
    r = job_row(j, {"n": 2, "confidence": 0.9, "needs_review": 0})
    assert r["iteration_n"] == 2 and r["needs_attention"] is False
    assert job_row({**j, "status": "escalated"}, None)["needs_attention"] is True
    assert job_row(j, {"n": 0, "confidence": 0.3, "needs_review": 1})["needs_attention"] is True


def test_probe_row_disagreement():
    p = {"id": "pr1", "principle_id": "p1", "intended_verdict": "fail",
         "reviewer_verdict": "pass", "scenario": "s"}
    assert probe_row(p)["disagreement_flag"] is True


def test_principle_summary_split():
    ps = [{"id": "a", "calibrated": 1, "clean_streak": 3, "text": "x", "domain": "stop-gate"},
          {"id": "b", "calibrated": 0, "clean_streak": 1, "text": "y", "domain": "stop-gate"}]
    out = principle_summary(ps)
    assert [p["id"] for p in out["calibrated"]] == ["a"]
    assert [p["id"] for p in out["shaky"]] == ["b"]


def test_iteration_row_fields():
    r = iteration_row({"n": 1, "verdict": "fail", "confidence": 0.5, "needs_review": 1,
                       "verdict_detail": "d", "diff": "diff"})
    assert r["needs_review"] is True and r["diff"] == "diff"
