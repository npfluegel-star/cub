import uuid


def gold_from_feedback(feedback, store) -> str:
    gid = "g_" + uuid.uuid4().hex[:10]
    store.add_gold_item(gid, feedback["job_id"], feedback["n"], feedback["human_verdict"], feedback["id"])
    return gid
