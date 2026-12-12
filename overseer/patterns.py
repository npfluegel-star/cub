"""O3 — Workflow-pattern learner: temporal, sequential, velocity, content themes.

Derives patterns from the activity_events log in a purely local, deterministic way.
All public functions are side-effect-free (except persist_patterns which writes to
the learned_patterns table).

Pattern kinds
-------------
temporal:   (day_of_week, hour_bucket) → most-common event_type / task_type.
            e.g. "on Mondays in the morning, you usually do research".
sequential: frequent A→B event-type or task-type transitions within a session
            (or within a configurable time window when session_id is absent).
velocity:   median + mean duration_s per task_type.
theme:      (optional [ml]) K-means clusters of event summary/content embeddings.
            Gracefully skipped when sentence-transformers is absent.

All pattern emitters apply a minimum-support gate (default 3).  Thin data
→ empty list + "still learning" sentinel in the returned dict.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from overseer.store import Store

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_HOUR_BUCKETS: list[tuple[int, int, str]] = [
    (0, 6, "overnight"),
    (6, 9, "early morning"),
    (9, 12, "morning"),
    (12, 14, "midday"),
    (14, 17, "afternoon"),
    (17, 20, "evening"),
    (20, 24, "night"),
]

_DOW_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Within-session sequential window: if session_id present use it;
# otherwise group events within this many seconds of each other.
_SESSION_WINDOW_S = 3600  # 1 hour


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _hour_bucket(hour: int) -> str:
    for start, end, name in _HOUR_BUCKETS:
        if start <= hour < end:
            return name
    return "night"


def _ts_to_dow_hour(ts: float) -> tuple[str, str]:
    """Return (day_of_week_name, hour_bucket) from a Unix timestamp."""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    dow = _DOW_NAMES[dt.weekday()]
    bucket = _hour_bucket(dt.hour)
    return dow, bucket


def _pattern_id(*parts: str) -> str:
    """Deterministic short ID from concatenated key parts."""
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# O3 — Temporal patterns
# ---------------------------------------------------------------------------

def compute_temporal_patterns(
    events: list[dict],
    min_support: int = 3,
) -> list[dict]:
    """Compute per-(day_of_week, hour_bucket) most-common event_type / task_type.

    Returns a list of pattern dicts:
        {kind, key, day_of_week, hour_bucket, label, count, total, confidence}

    Only patterns with count >= min_support are returned.
    """
    # Build counts: (dow, bucket, label) → count
    # label = task_type if available, else event_type
    counts: Counter = Counter()
    totals: Counter = Counter()  # (dow, bucket) → total events

    for ev in events:
        ts = ev.get("ts")
        if ts is None:
            continue
        try:
            dow, bucket = _ts_to_dow_hour(float(ts))
        except (ValueError, TypeError, OSError):
            continue
        label = ev.get("task_type") or ev.get("event_type") or "unknown"
        counts[(dow, bucket, label)] += 1
        totals[(dow, bucket)] += 1

    # For each (dow, bucket), find the top label
    best: dict[tuple[str, str], tuple[str, int]] = {}
    for (dow, bucket, label), cnt in counts.items():
        if (dow, bucket) not in best or cnt > best[(dow, bucket)][1]:
            best[(dow, bucket)] = (label, cnt)

    results = []
    for (dow, bucket), (label, cnt) in best.items():
        if cnt < min_support:
            continue
        total = totals[(dow, bucket)]
        confidence = cnt / total if total > 0 else 0.0
        key = f"{dow}/{bucket}/{label}"
        results.append({
            "kind": "temporal",
            "id": _pattern_id("temporal", key),
            "key": key,
            "day_of_week": dow,
            "hour_bucket": bucket,
            "label": label,
            "count": cnt,
            "total": total,
            "support": cnt,
            "confidence": round(confidence, 4),
            "description": f"on {dow}s in the {bucket}, you usually do {label}",
        })

    # Sort by support desc
    results.sort(key=lambda r: (-r["support"], r["key"]))
    return results


# ---------------------------------------------------------------------------
# O3 — Sequential patterns
# ---------------------------------------------------------------------------

def compute_sequential_patterns(
    events: list[dict],
    min_support: int = 3,
    window_s: float = _SESSION_WINDOW_S,
) -> list[dict]:
    """Compute frequent A→B event/task-type transitions.

    Groups events by session_id (or by time proximity if absent).
    Within each group, counts consecutive (A, B) pairs.

    Returns a list of pattern dicts:
        {kind, key, from_label, to_label, count, confidence, support}
    """
    # Sort events by ts
    sorted_evs = sorted(
        (ev for ev in events if ev.get("ts") is not None),
        key=lambda e: float(e["ts"]),
    )

    # Assign session group: prefer session_id, else window grouping
    def _label(ev: dict) -> str:
        return ev.get("task_type") or ev.get("event_type") or "unknown"

    # Build sequences per session
    sessions: dict[str, list[str]] = defaultdict(list)
    prev_ts: dict[str, float] = {}

    for ev in sorted_evs:
        ts = float(ev["ts"])
        sid = ev.get("session_id")
        if sid:
            sessions[sid].append(_label(ev))
        else:
            # Window-based grouping: use a synthetic session key
            # Find the most recent group that ended within window_s of this event
            assigned = False
            for key in list(prev_ts.keys()):
                if ts - prev_ts[key] <= window_s:
                    sessions[key].append(_label(ev))
                    prev_ts[key] = ts
                    assigned = True
                    break
            if not assigned:
                new_key = f"window_{ts}"
                sessions[new_key].append(_label(ev))
                prev_ts[new_key] = ts

    # Count A→B pairs
    pair_counts: Counter = Counter()
    from_counts: Counter = Counter()

    for labels in sessions.values():
        for i in range(len(labels) - 1):
            a, b = labels[i], labels[i + 1]
            pair_counts[(a, b)] += 1
            from_counts[a] += 1

    results = []
    for (a, b), cnt in pair_counts.items():
        if cnt < min_support:
            continue
        confidence = cnt / from_counts[a] if from_counts[a] > 0 else 0.0
        key = f"{a}->{b}"
        results.append({
            "kind": "sequential",
            "id": _pattern_id("sequential", key),
            "key": key,
            "from_label": a,
            "to_label": b,
            "count": cnt,
            "support": cnt,
            "confidence": round(confidence, 4),
            "description": f"after {a}, you usually do {b} ({cnt} times)",
        })

    results.sort(key=lambda r: (-r["support"], r["key"]))
    return results


# ---------------------------------------------------------------------------
# O3 — Velocity patterns
# ---------------------------------------------------------------------------

def compute_velocity_patterns(
    events: list[dict],
    min_support: int = 3,
) -> list[dict]:
    """Compute median + mean duration_s per task_type.

    Returns a list of pattern dicts:
        {kind, key, task_type, median_s, mean_s, count, support, confidence}
    """
    durations: dict[str, list[float]] = defaultdict(list)
    for ev in events:
        tt = ev.get("task_type")
        dur = ev.get("duration_s")
        if tt and dur is not None:
            try:
                durations[tt].append(float(dur))
            except (ValueError, TypeError):
                pass

    results = []
    for task_type, durs in durations.items():
        if len(durs) < min_support:
            continue
        med = statistics.median(durs)
        mean = statistics.mean(durs)
        cnt = len(durs)
        key = f"velocity/{task_type}"
        results.append({
            "kind": "velocity",
            "id": _pattern_id("velocity", task_type),
            "key": key,
            "task_type": task_type,
            "median_s": round(med, 2),
            "mean_s": round(mean, 2),
            "count": cnt,
            "support": cnt,
            "confidence": 1.0,  # velocity is always certain given the data
            "description": (
                f"{task_type} tasks take ~{_fmt_seconds(med)} "
                f"(median; mean {_fmt_seconds(mean)}, n={cnt})"
            ),
        })

    results.sort(key=lambda r: (-r["support"], r["key"]))
    return results


def _fmt_seconds(s: float) -> str:
    """Human-readable duration string."""
    if s < 60:
        return f"{s:.0f}s"
    elif s < 3600:
        return f"{s/60:.1f}min"
    else:
        return f"{s/3600:.1f}h"


# ---------------------------------------------------------------------------
# O3 — Content theme clustering (optional [ml])
# ---------------------------------------------------------------------------

def compute_theme_patterns(
    events: list[dict],
    min_support: int = 3,
    n_clusters: int | None = None,
    seed: int = 42,
    encoder=None,
) -> list[dict]:
    """Cluster event summary/content embeddings into recurring themes.

    Requires the [ml] extra (numpy + sentence-transformers + sklearn).
    Returns [] when [ml] is unavailable or there is insufficient data.

    Args:
        events:      activity_events rows.
        min_support: minimum cluster size to include.
        n_clusters:  override auto-k (default: ceil(sqrt(n/2)), capped at 8).
        seed:        random seed for deterministic clustering.
        encoder:     optional injected callable (for tests).
    """
    from .embed import ml_available, embed as _embed

    if not ml_available() and encoder is None:
        return []

    # Gather texts (prefer summary, fallback to content)
    texts = []
    indices = []
    for i, ev in enumerate(events):
        text = ev.get("summary") or ev.get("content")
        if text and isinstance(text, str) and text.strip():
            texts.append(text.strip())
            indices.append(i)

    if len(texts) < min_support:
        return []

    vecs = _embed(texts, encoder=encoder)
    if vecs is None or len(vecs) == 0:
        return []

    try:
        import numpy as np
        from sklearn.cluster import KMeans  # type: ignore
    except ImportError:
        return []

    n = len(vecs)
    k = n_clusters or min(8, max(2, math.ceil(math.sqrt(n / 2))))
    k = min(k, n)  # cannot have more clusters than points

    X = np.array(vecs)
    km = KMeans(n_clusters=k, random_state=seed, n_init="auto")
    labels = km.fit_predict(X)

    # Build clusters
    cluster_texts: dict[int, list[str]] = defaultdict(list)
    for idx_in_texts, cluster_id in enumerate(labels):
        cluster_texts[int(cluster_id)].append(texts[idx_in_texts])

    results = []
    for cid, members in cluster_texts.items():
        cnt = len(members)
        if cnt < min_support:
            continue
        # Representative = shortest member (proxy for most-general phrasing)
        rep = min(members, key=len)
        key = f"theme/{cid}"
        results.append({
            "kind": "theme",
            "id": _pattern_id("theme", str(cid), rep),
            "key": key,
            "cluster_id": cid,
            "representative_text": rep,
            "size": cnt,
            "members": members,
            "count": cnt,
            "support": cnt,
            "confidence": round(cnt / n, 4),
            "description": f"recurring theme: {rep[:80]} ({cnt} events)",
        })

    results.sort(key=lambda r: (-r["support"], r["key"]))
    return results


# ---------------------------------------------------------------------------
# O3 — Top-level compute_patterns
# ---------------------------------------------------------------------------

def compute_patterns(
    events: list[dict],
    min_support: int = 3,
    include_themes: bool = True,
    encoder=None,
) -> dict:
    """Compute all pattern kinds from a list of activity_events rows.

    Args:
        events:        activity_events rows (list of dicts).
        min_support:   minimum observation count to emit a pattern.
        include_themes: whether to attempt theme clustering (requires [ml]).
        encoder:       optional injected embedding callable (for tests).

    Returns:
        {
            temporal:   list[dict],
            sequential: list[dict],
            velocity:   list[dict],
            themes:     list[dict],
            status:     "ok" | "still learning",
            event_count: int,
        }
    """
    temporal = compute_temporal_patterns(events, min_support=min_support)
    sequential = compute_sequential_patterns(events, min_support=min_support)
    velocity = compute_velocity_patterns(events, min_support=min_support)

    themes: list[dict] = []
    if include_themes:
        try:
            themes = compute_theme_patterns(events, min_support=min_support, encoder=encoder)
        except Exception:
            themes = []

    # Status heuristic: if no patterns at all and low event count → "still learning"
    total_patterns = len(temporal) + len(sequential) + len(velocity) + len(themes)
    if total_patterns == 0:
        status = "still learning"
    else:
        status = "ok"

    return {
        "temporal": temporal,
        "sequential": sequential,
        "velocity": velocity,
        "themes": themes,
        "status": status,
        "event_count": len(events),
    }


# ---------------------------------------------------------------------------
# O3 — Persist patterns to learned_patterns table
# ---------------------------------------------------------------------------

def persist_patterns(store: "Store", patterns: dict) -> int:
    """Write computed patterns to the learned_patterns table.

    Returns the number of rows upserted.
    """
    count = 0
    for kind in ("temporal", "sequential", "velocity", "themes"):
        for p in patterns.get(kind, []):
            pid = p.get("id") or _pattern_id(kind, p.get("key", ""))
            value_str = json.dumps({k: v for k, v in p.items()
                                    if k not in ("id", "kind", "key", "support", "confidence")})
            store.upsert_learned_pattern(
                id=pid,
                kind=p.get("kind", kind),
                key=p.get("key", ""),
                value=value_str,
                support=int(p.get("support", 0)),
                confidence=float(p.get("confidence", 0.0)),
            )
            count += 1
    return count


# ---------------------------------------------------------------------------
# O4 — Surface the most-relevant temporal pattern for "now"
# ---------------------------------------------------------------------------

def top_temporal_for_now(
    patterns: dict,
    now_dow: str | None = None,
    now_bucket: str | None = None,
) -> dict | None:
    """Return the single most-relevant temporal pattern for the current moment.

    Args:
        patterns:   output of compute_patterns().
        now_dow:    day-of-week name (e.g. "Monday"); default = UTC now.
        now_bucket: hour-bucket name (e.g. "morning"); default = UTC now.

    Returns:
        A single temporal pattern dict, or None if no match.
    """
    if now_dow is None or now_bucket is None:
        from datetime import datetime, timezone as _tz
        dt = datetime.now(tz=_tz.utc)
        now_dow = _DOW_NAMES[dt.weekday()]
        now_bucket = _hour_bucket(dt.hour)

    candidates = [
        p for p in patterns.get("temporal", [])
        if p.get("day_of_week") == now_dow and p.get("hour_bucket") == now_bucket
    ]
    if not candidates:
        return None
    # Return highest confidence (already sorted by support)
    return candidates[0]


def top_velocity_hint(patterns: dict) -> dict | None:
    """Return the velocity pattern with the most observations."""
    vel = patterns.get("velocity", [])
    if not vel:
        return None
    return vel[0]  # already sorted by support desc
