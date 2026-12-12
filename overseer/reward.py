"""Local learned-reviewer (reward model) — pure-local, ToS-clean.

This module trains a small sklearn LogisticRegression classifier on human-labelled
gold data to predict human verdict (pass/fail) and a calibrated confidence.
It is a LOCAL model, completely separate from Claude fine-tuning (ToS-clean).

Graceful degradation:
  - If numpy/sklearn are NOT installed → features() returns structured-only signals;
    train_reward_model() raises ImportError (caller should catch and return graceful dict).
  - If an embedder IS available → embedding is concatenated to the structured signals.
"""

import io
import math
import pickle


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

def features(row: dict, embedder=None) -> list[float]:
    """Extract a feature vector from a reward-export row.

    Args:
        row:      A reward-row dict (from store.reward_rows()). Keys include:
                  task_context, artifact, reviewer_confidence, independent_n,
                  weighted_convergence, provenance, label, verdict, certified.
        embedder: Optional callable that takes a list of texts and returns a list
                  of float vectors (matching the embed() signature). If provided
                  AND ml is available, the embedding of (task_context + artifact)
                  is prepended to the feature vector.

    Returns:
        list[float] — always non-empty; embedding prefix when embedder/ml is available.
    """
    # --- structured numeric signals ---
    reviewer_confidence = float(row.get("reviewer_confidence") or 0.0)
    independent_n = float(row.get("independent_n") or 0.0)
    weighted_convergence = float(row.get("weighted_convergence") or 0.0)

    # provenance one-hot: graded / adjudicated / corroborated (other → all-zeros)
    provenance = (row.get("provenance") or "").lower()
    prov_graded = 1.0 if provenance == "graded" else 0.0
    prov_adjudicated = 1.0 if provenance == "adjudicated" else 0.0
    prov_corroborated = 1.0 if provenance == "corroborated" else 0.0

    # len-based token stats
    ctx = row.get("task_context") or ""
    art = row.get("artifact") or ""
    ctx_len = math.log1p(len(ctx.split()))
    art_len = math.log1p(len(art.split()))
    combined_len = math.log1p(len((ctx + " " + art).split()))

    structured = [
        reviewer_confidence,
        independent_n,
        weighted_convergence,
        prov_graded,
        prov_adjudicated,
        prov_corroborated,
        ctx_len,
        art_len,
        combined_len,
    ]

    # --- embedding prefix (optional, requires ml + embedder) ---
    if embedder is not None:
        text = (ctx + " " + art).strip() or " "
        try:
            vecs = embedder([text])
            if vecs:
                return list(vecs[0]) + structured
        except Exception:
            pass

    return structured


# ---------------------------------------------------------------------------
# Training
# ---------------------------------------------------------------------------

def train_reward_model(rows: list[dict], embedder=None) -> dict:
    """Train a LogisticRegression reward model on labelled gold rows.

    Args:
        rows:     List of reward-row dicts (from store.reward_rows()).
                  Each must have 'label' key ('pass' or 'fail').
        embedder: Optional callable encoder (see features()).

    Returns:
        dict with keys:
          model   — pickled bytes of the trained sklearn model.
          n       — number of training examples used.
          feature_dim — dimensionality of the feature vector.
          train_accuracy — fraction correct on training set.

    Raises:
        ImportError if numpy/sklearn are not installed.
        ValueError  if rows is empty or has no valid labels.
    """
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    if not rows:
        raise ValueError("No rows to train on")

    X_list = []
    y_list = []
    for row in rows:
        label = row.get("label")
        if label not in ("pass", "fail"):
            continue
        feat = features(row, embedder=embedder)
        X_list.append(feat)
        y_list.append(1 if label == "pass" else 0)

    if not X_list:
        raise ValueError("No rows with valid labels (pass/fail)")

    X = np.array(X_list, dtype=float)
    y = np.array(y_list, dtype=int)

    # Deterministic; max_iter=500 to handle convergence on small datasets.
    # If only one class is present (e.g. all-pass or all-fail with --force on thin
    # data), fall back to a DummyClassifier so we return a valid model instead of
    # crashing. This only happens when the gate is bypassed with --force.
    unique_classes = set(y.tolist())
    if len(unique_classes) < 2:
        from sklearn.dummy import DummyClassifier
        model = DummyClassifier(strategy="most_frequent", random_state=42)
        model.fit(X, y)
    else:
        model = LogisticRegression(random_state=42, max_iter=500)
        model.fit(X, y)

    preds = model.predict(X)
    train_accuracy = float(np.mean(preds == y))
    feature_dim = X.shape[1]

    model_blob = pickle.dumps(model)

    return {
        "model": model_blob,
        "n": len(y_list),
        "feature_dim": feature_dim,
        "train_accuracy": train_accuracy,
    }


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------

def predict(model_blob: bytes, row: dict, embedder=None) -> dict:
    """Predict verdict and confidence for a single row.

    Args:
        model_blob: Pickled bytes of a trained sklearn model (from train_reward_model).
        row:        A reward-row dict.
        embedder:   Optional callable encoder (must match what was used at train time).

    Returns:
        dict: {verdict: "pass"|"fail", confidence: float in [0, 1]}
    """
    model = pickle.loads(model_blob)
    feat = features(row, embedder=embedder)

    try:
        import numpy as np
        X = np.array([feat], dtype=float)
        proba = model.predict_proba(X)[0]
        # classes_ order: [0=fail, 1=pass]
        classes = list(model.classes_)
        pass_idx = classes.index(1) if 1 in classes else -1
        if pass_idx >= 0:
            p_pass = float(proba[pass_idx])
        else:
            p_pass = 0.0
        verdict = "pass" if p_pass >= 0.5 else "fail"
        confidence = p_pass if verdict == "pass" else (1.0 - p_pass)
    except ImportError:
        # numpy/sklearn not available at predict time — fall back to pickle-only predict
        pred = model.predict([feat])
        verdict = "pass" if pred[0] == 1 else "fail"
        confidence = 0.5

    return {"verdict": verdict, "confidence": confidence}
