# overseer/probes.py
import uuid
from .evaluator import CONFIDENCE_THRESHOLD

PROBE_K = 5
CLEAN_STREAK_TARGET = 3
DAILY_SURFACE_CAP = 20


def is_clean(reviewer_verdict, reviewer_confidence, intended_verdict) -> bool:
    return reviewer_verdict == intended_verdict and reviewer_confidence >= CONFIDENCE_THRESHOLD


def grade_probe(probe_id, human_verdict, store) -> str:
    probe = store.get_probe(probe_id)
    if probe is None:
        raise ValueError(f"no such probe: {probe_id}")
    store.set_probe_grade(probe_id, human_verdict)
    gid = "g_" + uuid.uuid4().hex[:10]
    store.add_gold_item(gid, None, None, human_verdict, None,
                        context=probe["scenario"], artifact=probe["candidate_answer"])
    if human_verdict != probe["intended_verdict"]:
        store.reset_clean_streak(probe["principle_id"])
    return gid
