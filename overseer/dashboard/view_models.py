from ..probes import CLEAN_STREAK_TARGET


def job_row(job, latest_iter):
    nr = bool(latest_iter and latest_iter.get("needs_review"))
    return {
        "job_id": job["job_id"], "status": job["status"], "goal": job["goal"],
        "iteration_n": latest_iter["n"] if latest_iter else -1,
        "confidence": latest_iter["confidence"] if latest_iter else None,
        "heartbeat_at": job.get("heartbeat_at"),
        "needs_attention": job["status"] in ("interrupted", "escalated") or nr,
    }


def iteration_row(it):
    return {"n": it["n"], "verdict": it["verdict"], "confidence": it.get("confidence"),
            "needs_review": bool(it.get("needs_review")), "verdict_detail": it.get("verdict_detail", ""),
            "diff": it.get("diff", "")}


def probe_row(p):
    return {"id": p["id"], "principle_id": p["principle_id"], "intended_verdict": p["intended_verdict"],
            "reviewer_verdict": p.get("reviewer_verdict"), "scenario": p["scenario"],
            "disagreement_flag": p.get("reviewer_verdict") != p["intended_verdict"]}


def principle_summary(principles):
    cal = [p for p in principles if p.get("calibrated") == 1]
    shaky = [p for p in principles if p.get("calibrated") == 0 and p.get("clean_streak", 0) < CLEAN_STREAK_TARGET]
    return {"calibrated": cal, "shaky": shaky}
