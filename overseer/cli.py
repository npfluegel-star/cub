import argparse
import json
import os
import random
import subprocess
import sys
from .brief import load_brief
from .store import Store, CALIBRATION_MIN_N
from .worktree import create_worktree, commit_all, get_diff
from .plainmode import snapshot_dir, plain_diff
from .evaluator import CONFIDENCE_THRESHOLD, _run_check
from .intake import TaskSpec, CheckPlan, order_tasks, baseline_fails, _materialize, _oracle_checksums
from .probes import grade_probe


def _p(obj):
    print(json.dumps(obj))


# ── Integrity-aware path classifier (shared by classify-changes + advance-target) ──
import fnmatch as _fnmatch
import os.path as _osp

# Infra patterns (first-match wins; infra beats feature).
_INFRA_PREFIXES = ("overseer/", "tests/")
_INFRA_SUFFIXES = ("/store.py",)
_INFRA_GLOBS = ("*.cfg",)
# Exact infra files — includes build metadata + integrity-contract agent files.
# Editing the reviewer/critic/worker contracts can remove oracle-tamper checks,
# so they are treated as integrity-critical (require human review).
_INFRA_EXACT = {
    "pyproject.toml",
    "setup.py",
    # Integrity-contract agent files (gate/oracle contracts):
    "cub/agents/cub-reviewer.md",
    "cub/agents/cub-critic.md",
    "cub/agents/cub-worker.md",
}
# Feature prefixes — everything under cub/agents/ that isn't an exact infra file.
_FEATURE_PREFIXES = (
    "cub/skills/",
    "cub/agents/",
    "cub/commands/",
    "cub/.claude-plugin/",
    "docs/",
)

# ── Gate-blocking path set: GRADER / ORACLE / INTEGRITY paths ─────────────────
# These paths are blocked by advance-target on ANY target repo (not just cub
# self-build). The logic: we protect the GRADER (the oracle / test suite that
# determines pass/fail), not the gradee (the code being built). Edits to these
# paths must always have a human sign-off via --human-approved.
#
# CUB integrity/infra (protect the evaluation machinery):
_GRADER_PREFIXES = ("overseer/", "tests/")
_GRADER_SUFFIXES = ("/store.py",)
_GRADER_EXACT = {
    "pyproject.toml",
    "setup.py",
    "cub/agents/cub-reviewer.md",
    "cub/agents/cub-critic.md",
    "cub/agents/cub-worker.md",
}
_GRADER_BASENAME_GLOBS = ("*.cfg",)
# Universal oracle/test/golden/fixture/snapshot/conformance globs (protect any
# repo's oracle — the incident class: a worker must not edit test expectations
# to make tests pass artificially).
# Patterns cover both top-level dirs (golden/*) and nested dirs (*/golden/*).
_ORACLE_PATH_GLOBS = (
    # test directories — top-level and nested
    "test/*",
    "*/test/*",
    "tests/*",
    "*/tests/*",
    # test-named files (e.g. foo_test.go, foo.test.js) — SUFFIX patterns
    "*_test.*",
    "*.test.*",
    # golden-file oracles — top-level and nested
    "golden/*",
    "*/golden/*",
    "*.golden",
    # fixture directories — top-level and nested
    "fixtures/*",
    "*/fixtures/*",
    # snapshot directories and files — top-level and nested
    "__snapshots__/*",
    "*/__snapshots__/*",
    "*.snap",
    # conformance test suites
    "conform*",
    "conformance/*",
    "*/conformance/*",
    # spec test files and directories
    "*_spec.*",
    "*.spec.*",
    "spec/*",
    "*/spec/*",
    "specs/*",
    "*/specs/*",
    # Jest-style __tests__ directories — nested (top-level rare but covered)
    "__tests__/*",
    "*/__tests__/*",
)

# Basename-only globs for test-file PREFIX conventions and conftest.
# These are applied to os.path.basename(path) so that depth doesn't matter:
# src/test_models.py, a/b/test_auth.py, test_foo.py all match test_*.py.
# Must be anchored prefix globs — NOT substrings — so attest.py / latest.py
# / contest.py do NOT match (fnmatch anchors the full string, so test_* only
# fires when the basename actually STARTS with "test_").
_ORACLE_BASENAME_GLOBS = (
    # pytest-style prefix (most common Python/Go convention)
    "test_*.py",
    "test_*.go",
    "test_*",       # generic prefix — covers test_*.ts, test_*.js, etc.
    # suffix / dot patterns already in _ORACLE_PATH_GLOBS but repeated here
    # for basename-level certainty (catches any depth)
    "*_test.*",
    "*.test.*",
    "*.spec.*",
    "*.golden",
    "*.snap",
    # JUnit/Kotlin: capitalized Test prefix / suffix conventions (case-sensitive).
    # FooTest.java, TestFoo.java, BarTests.java, FooTest.kt, TestFoo.kt, BarTests.kt
    "Test*.java",
    "*Test.java",
    "*Tests.java",
    "Test*.kt",
    "*Test.kt",
    "*Tests.kt",
    # ApprovalTests convention (*.approved.*)
    "*.approved.*",
    # Expected-file convention (x.expected)
    "*.expected",
)
# Exact basenames that are always oracle/integrity paths, regardless of depth.
_ORACLE_EXACT_BASENAMES = frozenset({
    "conftest.py",   # pytest conftest — defines fixtures used by test suite
})
# Path SEGMENTS that, when present anywhere in the path, indicate an oracle
# directory tree.  E.g. src/golden/expected.json → segment "golden" matches.
_ORACLE_SEGMENTS = frozenset({
    "test",
    "tests",
    "golden",
    "fixtures",
    "__tests__",
    "__snapshots__",
    "spec",
    "specs",
    "conformance",
    # Go oracle/fixture directory
    "testdata",
    # VCR cassettes (recorded HTTP interactions — test oracle)
    "cassettes",
    # Baseline directories (reference outputs / approval baselines)
    "baseline",
})


def _is_protected_oracle_path(path: str) -> bool:
    """Return True if *path* touches a GRADER / ORACLE / INTEGRITY path.

    This is the gate-blocking test used by advance-target. It fires on:
      1. CUB integrity/infra paths (overseer/, tests/, store.py, pyproject.toml, etc.)
      2. Universal oracle/test/golden/fixture/snapshot/conformance paths on ANY repo
         (protects the ground-truth oracle that grades worker output).

    Detection uses THREE complementary approaches so nesting depth never matters:
      a. Full-path globs (_ORACLE_PATH_GLOBS) — catch well-known dir structures.
      b. Basename globs (_ORACLE_BASENAME_GLOBS) — catch test_*.py / *_test.go etc.
         at any depth (src/test_models.py, a/b/test_auth.py, …).  fnmatch anchors
         to the full string, so test_* ONLY fires on a real "test_" prefix — not
         on substrings like "attest.py" or "latest.py".
      c. Segment membership (_ORACLE_SEGMENTS) — catch any file inside a directory
         named "golden", "fixtures", "__snapshots__", etc. at any depth.

    Ordinary code (src/foo.js, lib/bar.py, etc.) that doesn't match any of these
    patterns is NOT blocked — it merges autonomously. This fixes the over-trigger
    that blocked all foreign-repo merges (all "unknown" paths blocked).
    """
    # 1. CUB exact infra files
    if path in _GRADER_EXACT:
        return True
    # 2. CUB infra prefixes (overseer/, tests/)
    for pfx in _GRADER_PREFIXES:
        if path.startswith(pfx):
            return True
    # 3. CUB infra suffixes (*/store.py)
    for sfx in _GRADER_SUFFIXES:
        if path.endswith(sfx):
            return True
    # 4. CUB infra basename globs (*.cfg)
    basename = _osp.basename(path)
    for pat in _GRADER_BASENAME_GLOBS:
        if _fnmatch.fnmatch(basename, pat):
            return True
    # 5. Universal oracle/test/golden/fixture/snapshot/conformance full-path globs
    for pat in _ORACLE_PATH_GLOBS:
        if _fnmatch.fnmatch(path, pat):
            return True
    # 6. Basename-level oracle globs (prefix test_*, conftest.py, etc.) — depth-agnostic.
    #    fnmatch on the basename is anchored, so "test_*.py" will NOT match "attest.py".
    if basename in _ORACLE_EXACT_BASENAMES:
        return True
    for pat in _ORACLE_BASENAME_GLOBS:
        if _fnmatch.fnmatch(basename, pat):
            return True
    # 7. Segment-membership check — fire if any directory component of the path is
    #    a known oracle directory name (e.g. src/golden/x.json → segment "golden").
    segments = set(path.replace("\\", "/").split("/"))
    if segments & _ORACLE_SEGMENTS:
        return True
    return False


def _is_infra(path: str) -> bool:
    """Return True if *path* is an infra/integrity-critical file."""
    if path in _INFRA_EXACT:
        return True
    for pfx in _INFRA_PREFIXES:
        if path.startswith(pfx):
            return True
    for sfx in _INFRA_SUFFIXES:
        if path.endswith(sfx):
            return True
    basename = _osp.basename(path)
    for pat in _INFRA_GLOBS:
        if _fnmatch.fnmatch(basename, pat):
            return True
    return False


def _is_feature(path: str) -> bool:
    """Return True if *path* is a feature file (not infra)."""
    # infra-exact beats feature prefix — checked first by callers
    for pfx in _FEATURE_PREFIXES:
        if path.startswith(pfx):
            return True
    return False


def _classify_paths(file_list: list) -> dict:
    """Classify a list of repo-relative paths into infra/feature/unknown.

    Returns {"infra": [...], "feature": [...], "unknown": [...], "review_required": bool}.
    infra wins over feature when a path matches both (e.g. an exact infra file whose
    prefix would also match a feature prefix).
    """
    infra: list = []
    feature: list = []
    unknown: list = []
    for path in file_list:
        if _is_infra(path):
            infra.append(path)
        elif _is_feature(path):
            feature.append(path)
        else:
            unknown.append(path)
    review_required = len(infra) > 0 or len(unknown) > 0
    return {"infra": infra, "feature": feature, "unknown": unknown,
            "review_required": review_required}


def _brier(pairs) -> float:
    """Compute Brier score over (predicted_prob, actual_correct) pairs.

    Brier = mean((p - actual)^2).
    Returns 0.0 for empty input.
    """
    if not pairs:
        return 0.0
    return sum((p - a) ** 2 for p, a in pairs) / len(pairs)


def _ece(pairs, bins: int = 10) -> float:
    """Compute Expected Calibration Error over (confidence, correct) pairs.

    Uses equal-width binning over [0, 1].
    ECE = sum_over_bins( |bin| / N * |avg_confidence_in_bin - accuracy_in_bin| ).
    Returns 0.0 for empty input.
    """
    if not pairs:
        return 0.0
    n = len(pairs)
    # Build bins of equal width over [0, 1]
    bin_confs: list[list[float]] = [[] for _ in range(bins)]
    bin_corrects: list[list[int]] = [[] for _ in range(bins)]
    for conf, correct in pairs:
        # Clamp to [0, 1] and assign to bin index
        idx = min(int(conf * bins), bins - 1)
        bin_confs[idx].append(conf)
        bin_corrects[idx].append(correct)
    ece_val = 0.0
    for b in range(bins):
        if not bin_confs[b]:
            continue
        nb = len(bin_confs[b])
        avg_conf = sum(bin_confs[b]) / nb
        accuracy = sum(bin_corrects[b]) / nb
        ece_val += (nb / n) * abs(avg_conf - accuracy)
    return ece_val


def _sigmoid(x: float) -> float:
    """Numerically-stable sigmoid: 1 / (1 + exp(-x))."""
    import math
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def _fit_platt(pairs) -> dict:
    """Fit a 1-D logistic (Platt) calibrator via gradient descent.

    Args:
        pairs: iterable of (confidence: float, correct: 0|1).

    Returns:
        {"a": float, "b": float} such that calibrated = sigmoid(a*conf + b).
        Identity mapping (a=1, b=0) is returned for empty or degenerate input.
    """
    if not pairs:
        return {"a": 1.0, "b": 0.0}
    data = [(float(c), int(y)) for c, y in pairs]
    if len(data) < 2:
        return {"a": 1.0, "b": 0.0}
    # Check for degenerate labels (all same)
    labels = [y for _, y in data]
    if all(y == labels[0] for y in labels):
        return {"a": 1.0, "b": 0.0}

    # Gradient descent on log-loss: L = -mean(y*log(p) + (1-y)*log(1-p))
    # p = sigmoid(a*x + b)
    # dL/da = mean((p - y) * x)
    # dL/db = mean(p - y)
    a = 1.0
    b = 0.0
    lr = 0.1
    n = len(data)
    for _ in range(300):
        grad_a = 0.0
        grad_b = 0.0
        for x, y in data:
            p = _sigmoid(a * x + b)
            err = p - y
            grad_a += err * x
            grad_b += err
        grad_a /= n
        grad_b /= n
        a -= lr * grad_a
        b -= lr * grad_b
    return {"a": float(a), "b": float(b)}


def _fit_isotonic(pairs) -> dict:
    """Fit a monotonic (pool-adjacent-violators) isotonic calibrator.

    Args:
        pairs: iterable of (confidence: float, correct: 0|1).

    Returns:
        {"x": [float, ...], "y": [float, ...]} representing a step function
        where x is the mean confidence in each block and y is the accuracy
        (monotonically non-decreasing).
        Identity mapping ({"x": [], "y": []}) for empty input.
    """
    if not pairs:
        return {"x": [], "y": []}
    data = sorted((float(c), int(y)) for c, y in pairs)
    if not data:
        return {"x": [], "y": []}

    # Pre-aggregate by x: group points with the same confidence together.
    # This ensures same-x points are in one block before PAV runs.
    from collections import OrderedDict
    agg: dict = {}  # x -> [sum_y, count]
    agg_order: list = []
    for x, y in data:
        if x not in agg:
            agg[x] = [0, 0]
            agg_order.append(x)
        agg[x][0] += y
        agg[x][1] += 1

    # Build initial blocks: [x_mean, sum_y, count]
    blocks = [[x, agg[x][0], agg[x][1]] for x in agg_order]

    # Pool-adjacent-violators: merge adjacent blocks that violate monotonicity.
    changed = True
    while changed:
        changed = False
        i = 0
        new_blocks = []
        while i < len(blocks):
            if (i + 1 < len(blocks) and
                    (blocks[i][1] / blocks[i][2]) > (blocks[i + 1][1] / blocks[i + 1][2])):
                # Merge blocks[i] and blocks[i+1]
                tot = blocks[i][2] + blocks[i + 1][2]
                merged_x = (blocks[i][0] * blocks[i][2] + blocks[i + 1][0] * blocks[i + 1][2]) / tot
                merged_sum = blocks[i][1] + blocks[i + 1][1]
                new_blocks.append([merged_x, merged_sum, tot])
                i += 2
                changed = True
            else:
                new_blocks.append(blocks[i])
                i += 1
        blocks = new_blocks

    # Build the step function: x = mean confidence in block, y = accuracy in block
    xs = [b[0] for b in blocks]
    ys = [b[1] / b[2] for b in blocks]
    return {"x": xs, "y": ys}


def _apply_calibration(method: str, params: dict, raw: float) -> float:
    """Apply a stored calibrator to a raw confidence value.

    Args:
        method: "platt" | "isotonic" | "identity" (or None/unknown → identity).
        params: dict returned by _fit_platt or _fit_isotonic.
        raw: raw confidence in [0, 1].

    Returns:
        Calibrated probability in [0, 1].
    """
    if not params or method not in ("platt", "isotonic"):
        return float(raw)
    raw = float(raw)
    if method == "platt":
        a = params.get("a", 1.0)
        b = params.get("b", 0.0)
        return _sigmoid(a * raw + b)
    # isotonic: step-function interpolation
    xs = params.get("x", [])
    ys = params.get("y", [])
    if not xs:
        return raw
    # Find nearest x breakpoint by proximity
    # For x <= first breakpoint → use first y; x >= last → use last y.
    if raw <= xs[0]:
        return float(ys[0])
    if raw >= xs[-1]:
        return float(ys[-1])
    # Find surrounding breakpoints and interpolate linearly
    for i in range(len(xs) - 1):
        if xs[i] <= raw <= xs[i + 1]:
            if xs[i + 1] == xs[i]:
                return float(ys[i])
            t = (raw - xs[i]) / (xs[i + 1] - xs[i])
            return float(ys[i] + t * (ys[i + 1] - ys[i]))
    return float(ys[-1])


MIN_PULLS = 3  # Minimum pulls per action before we trust its mean_reward


def _policy_pick(values: list[dict], epsilon: float, rng) -> dict:
    """Pure MAB policy pick helper — deterministic given a seeded rng.

    Args:
        values: list of dicts with keys {action, mean_reward, n}.
        epsilon: exploration probability (0..1).
        rng: a random.Random instance (or compatible) for determinism.

    Returns:
        dict with {recommended_action, mean_reward, n, should_explore, reason}.

    Rules:
      - If values is empty → {recommended_action: None, should_explore: True, reason: "no policy data"}.
      - should_explore = True if:
          * rng.random() < epsilon (random exploration), OR
          * any action has n < MIN_PULLS (under-sampled).
      - recommended_action = the action with the highest mean_reward (exploitation).
        If should_explore, we still return the best action but flag should_explore=True
        so the caller knows to consider alternatives.
    """
    if not values:
        return {
            "recommended_action": None,
            "mean_reward": None,
            "n": None,
            "should_explore": True,
            "reason": "no policy data",
        }

    # Sort by mean_reward descending to find best
    best = max(values, key=lambda v: v["mean_reward"])

    # Check explore conditions
    under_sampled = any(v["n"] < MIN_PULLS for v in values)
    random_explore = rng.random() < epsilon

    should_explore = under_sampled or random_explore

    if under_sampled:
        reason = f"under-sampled: some action has n < {MIN_PULLS}"
    elif random_explore:
        reason = f"epsilon-explore (epsilon={epsilon})"
    else:
        reason = f"exploit: best action '{best['action']}' (mean_reward={best['mean_reward']:.4f})"

    return {
        "recommended_action": best["action"],
        "mean_reward": best["mean_reward"],
        "n": best["n"],
        "should_explore": should_explore,
        "reason": reason,
    }


def _ensure_dir(dirpath):
    """Create dirpath (and parents) if non-empty and not yet present."""
    if dirpath:
        os.makedirs(dirpath, exist_ok=True)


def _resolve_db_path(explicit_db=None, env_var="CUB_STATE_DB"):
    """Resolve the state DB path with precedence:
    1. explicit_db (--db flag)
    2. $CUB_STATE_DB environment variable
    3. <cwd>/.cub/state.db if writable
    4. ~/.cub/state.db (fallback — shared-machine collision risk)

    When falling back to ~/.cub/state.db, a one-time warning is emitted to
    stderr so teammates on shared machines know to set $CUB_STATE_DB.
    """
    if explicit_db:
        _ensure_dir(os.path.dirname(explicit_db))
        return explicit_db

    env_val = os.environ.get(env_var)
    if env_val:
        _ensure_dir(os.path.dirname(env_val))
        return env_val

    cwd = os.getcwd()
    cub_dir = os.path.join(cwd, ".cub")
    try:
        os.makedirs(cub_dir, exist_ok=True)
        return os.path.join(cub_dir, "state.db")
    except OSError:
        pass

    fallback = os.path.expanduser("~/.cub/state.db")
    _ensure_dir(os.path.dirname(fallback))
    # Warn: shared-machine collision risk.  Fail-safe: never crash.
    try:
        print(
            "WARNING: cub is using the shared fallback DB at ~/.cub/state.db. "
            "On shared/multi-user infrastructure each teammate should set "
            "export CUB_STATE_DB=<their own path> to avoid state collisions.",
            file=sys.stderr,
        )
    except Exception:
        pass
    return fallback


def _is_shared_db_fallback(db_path: str) -> bool:
    """Return True when db_path is the shared ~/.cub/state.db fallback.

    Used by doctor and build_briefing to surface a multi-user caution.
    """
    try:
        return os.path.normpath(db_path) == os.path.normpath(
            os.path.expanduser("~/.cub/state.db")
        )
    except Exception:
        return False


def _resolve_activity_db(explicit_db=None) -> str:
    """Resolve the HOME-level activity DB path (spans all projects/sessions).

    Precedence:
    1. explicit_db argument (--db flag)
    2. $CUB_ACTIVITY_DB environment variable
    3. ~/.cub/activity.db (default home-level db — always home, never per-project)

    Creates ~/.cub/ if needed.  This is intentionally distinct from
    _resolve_db_path: activity always spans all sessions at the home level.
    """
    if explicit_db:
        _ensure_dir(os.path.dirname(explicit_db))
        return explicit_db

    env_val = os.environ.get("CUB_ACTIVITY_DB")
    if env_val:
        _ensure_dir(os.path.dirname(env_val))
        return env_val

    default = os.path.expanduser("~/.cub/activity.db")
    _ensure_dir(os.path.dirname(default))
    return default


def _resolve_review_db(explicit_db=None) -> str:
    """Resolve the HOME-level review DB path (spans all projects/sessions).

    Precedence:
    1. explicit_db argument (--db flag)
    2. $CUB_REVIEW_DB environment variable
    3. ~/.cub/review.db (default home-level db — always home, never per-project)

    Creates ~/.cub/ if needed.  This is intentionally distinct from
    _resolve_db_path (per-project state) and _resolve_activity_db (activity log):
    review.db is the SINGLE learning/grading db spanning all projects, holding
    provisional self-grades pending human audit.
    """
    if explicit_db:
        _ensure_dir(os.path.dirname(explicit_db))
        return explicit_db

    env_val = os.environ.get("CUB_REVIEW_DB")
    if env_val:
        _ensure_dir(os.path.dirname(env_val))
        return env_val

    default = os.path.expanduser("~/.cub/review.db")
    _ensure_dir(os.path.dirname(default))
    return default


import re as _re

# Regex patterns for secret detection used by _redact.
# Ordered from most specific to most general; all are applied in sequence.
_REDACT_PATTERNS = [
    # sk-... style API keys (Anthropic, OpenAI, etc.)  — 20+ alphanumeric after sk-
    _re.compile(r'\bsk-[A-Za-z0-9_\-]{20,}'),
    # GitHub PATs: ghp_, gho_, ghu_, ghs_, ghr_  — 36+ chars
    _re.compile(r'\bgh[pousr]_[A-Za-z0-9_]{36,}'),
    # AWS access key IDs: AKIA... or ASIA... — 16 trailing uppercase alphanum
    _re.compile(r'\b(?:AKIA|ASIA|AROA|ANPA|ANVA|AIPA)[A-Z0-9]{16}\b'),
    # Bearer tokens: "Bearer <token>" — token is 20+ non-space chars
    _re.compile(r'(?i)\bBearer\s+[A-Za-z0-9_\-\.=+/]{20,}'),
    # Email addresses (conservative: user@domain.tld)
    _re.compile(r'\b[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,}\b'),
    # Long opaque tokens: 40+ hex chars (sha-like) OR 40+ base64-ish chars
    # (only when they appear as standalone tokens, not embedded in prose words)
    _re.compile(r'(?<!\w)[A-Za-z0-9+/=]{40,}(?!\w)'),
]


def _redact(text: str) -> str:
    """Strip obvious secrets from text, replacing each match with [REDACTED].

    Conservative: does not over-redact normal prose words.  Deterministic.
    Patterns matched (in order):
      - sk-... API keys (20+ chars after sk-)
      - GitHub PATs (ghp_/gho_/ghu_/ghs_/ghr_ + 36 chars)
      - AWS key IDs (AKIA.../ASIA... + 16 uppercase alphanum)
      - Bearer <token> (20+ chars)
      - Email addresses (user@domain.tld)
      - Long opaque tokens (40+ contiguous base64/hex chars)
    """
    if not text:
        return text
    for pat in _REDACT_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


def _grounding_has_value(path) -> bool:
    """Valid grounding evidence: file exists, JSON-parses, and carries >=1 non-null
    grounded value (a dict with >=1 non-null value under a key other than '_metadata',
    or a non-empty list)."""
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    if isinstance(data, dict):
        return any(k != "_metadata" and v is not None for k, v in data.items())
    if isinstance(data, list):
        return len(data) > 0
    return False


def _doctor_report(db_path: str) -> dict:
    """Run all cub environment health checks and return a structured report dict.

    Both `cub doctor` and `build_briefing` call this helper so they can never
    drift from each other.

    Keys returned:
        python_version  (str)   — e.g. "3.12.1"
        python_ok       (bool)  — True if >= 3.11
        cub_on_path     (bool)
        git_available   (bool)
        db_path         (str)
        db_writable     (bool)
        db_is_shared_fallback (bool) — True when using ~/.cub/state.db fallback
        ok              (bool)  — False if any hard issue
        issues          (list[str])
        retired_modules (dict[str, bool])  — module → absent (True = ok)
    """
    import importlib.util as _ilu
    import shutil as _shutil

    issues: list[str] = []

    # --- python version ---
    py_version = sys.version.split()[0]
    python_ok = sys.version_info >= (3, 11)
    if not python_ok:
        issues.append(
            f"Python {py_version} is below the required 3.11 — please upgrade"
        )

    # --- retired module check ---
    retired_checks = []
    for mod in ("overseer.claude_backend", "overseer.worker", "overseer.learning"):
        absent = _ilu.find_spec(mod) is None
        retired_checks.append((mod, absent))
        if not absent:
            issues.append("retired module present: " + mod)

    # --- cub on PATH? ---
    cub_on_path = _shutil.which("cub") is not None

    # --- git available? (optional) ---
    git_available = _shutil.which("git") is not None

    # --- resolved DB path + writable? ---
    db_dir = os.path.dirname(db_path)
    db_writable = os.access(db_dir, os.W_OK) if os.path.isdir(db_dir) else False
    if not db_writable:
        issues.append("db directory not writable: " + db_dir)

    # --- shared fallback caution ---
    db_is_shared_fallback = _is_shared_db_fallback(db_path)

    all_ok = len(issues) == 0

    return {
        "python_version": py_version,
        "python_ok": python_ok,
        "cub_on_path": cub_on_path,
        "git_available": git_available,
        "db_path": db_path,
        "db_writable": db_writable,
        "db_is_shared_fallback": db_is_shared_fallback,
        "ok": all_ok,
        "issues": issues,
        "retired_modules": {m: absent for m, absent in retired_checks},
    }


# verify-trigger constants
VERIFY_CONFIDENCE_TRIGGER = 0.7   # CONFIDENCE_THRESHOLD == 0.6, so define separately
DAILY_SURFACE_CAP = 20
PER_ITEM_ROUND_CAP = 4
VERIFY_METHOD_SEQUENCE = ["falsify", "sensitivity-sweep", "independent-rederivation", "real-data"]

# finetune-readiness constants
FINETUNE_AGREEMENT_THRESHOLD = 0.85
FINETUNE_MIN_GOLD = 20



_PROGRAM_DISPLAY_NAMES: dict[str, dict[str, str]] = {
    "research": {"results": "findings", "groups": "threads", "open": "open_questions"},
    "coding":   {"results": "artifacts", "groups": "workstreams", "open": "open_issues"},
    "cowork":   {"results": "outcomes",  "groups": "workstreams", "open": "next_actions"},
}


def program_display_names(kind: str) -> dict[str, str]:
    """Return the display-label set for a program kind.

    Keys: results, groups, open.
    Raises KeyError for unknown kinds.
    """
    return dict(_PROGRAM_DISPLAY_NAMES[kind])


def _audit_rate(cal) -> tuple:
    """Compute the audit sampling rate and reason from a calibration dict.

    Ramp tiers:
      - cal is None or n_gold < 5  → 1/3  (bootstrap)
      - agreement < 0.70           → 1/3
      - 0.70 <= agreement < 0.85   → 1/8
      - agreement >= 0.85          → 1/20

    Drift bump: if prev_agreement is set and agreement dropped by >= 0.1,
    bump p up one tier (1/20→1/8, 1/8→1/3, 1/3 stays 1/3).

    Returns (rate: float, reason: str).
    """
    if cal is None:
        return (1 / 3, "bootstrap: no calibration data")

    agreement = cal.get("agreement")
    n_gold = cal.get("n_gold", 0)
    prev_agreement = cal.get("prev_agreement")

    if agreement is None or n_gold < 5:
        reason = "bootstrap: no agreement computed" if agreement is None else f"bootstrap: n_gold={n_gold} < 5"
        return (1 / 3, reason)

    # Base tier
    if agreement < 0.70:
        base_rate = 1 / 3
        reason = f"low agreement ({agreement:.3f} < 0.70)"
    elif agreement < 0.85:
        base_rate = 1 / 8
        reason = f"mid agreement ({agreement:.3f} in [0.70, 0.85))"
    else:
        base_rate = 1 / 20
        reason = f"high agreement ({agreement:.3f} >= 0.85)"

    # Drift bump (use round to avoid float precision issues like 0.90-0.80=0.0999...)
    if prev_agreement is not None and round(prev_agreement - agreement, 10) >= 0.1:
        drop = prev_agreement - agreement
        if base_rate == 1 / 20:
            rate = 1 / 8
            reason += f"; drift bump (drop={drop:.3f} >= 0.1): 1/20 → 1/8"
        elif base_rate == 1 / 8:
            rate = 1 / 3
            reason += f"; drift bump (drop={drop:.3f} >= 0.1): 1/8 → 1/3"
        else:
            rate = 1 / 3
            reason += f"; drift bump (drop={drop:.3f} >= 0.1): already at 1/3"
    else:
        rate = base_rate

    return (rate, reason)


def _info_gain(example: dict, has_disagreement: bool) -> float:
    """Compute an information-gain score for active-learning prioritisation.

    Combines three signals into a single 0..1 score:
      - uncertainty   (weight 0.5): highest when reviewer_confidence near 0.5
      - disagreement  (weight 0.3): bonus if reviewer-critic crosscheck disagrees
      - marginal_gain (weight 0.2): est_marginal_gain field, already 0..1 or None

    Formula:
        score = 0.5 * uncertainty + 0.3 * disagreement_bonus + 0.2 * marginal_gain

    Where:
        uncertainty      = 1 - 2 * abs(confidence - 0.5)    (0 when conf=0 or 1, 1 when conf=0.5)
        disagreement_bonus = 1.0 if has_disagreement else 0.0
        marginal_gain    = est_marginal_gain if present, else 0.0

    Null-safe: missing reviewer_confidence is treated as 0.5 (maximum uncertainty).
    Missing est_marginal_gain is treated as 0.0 (no marginal gain signal).
    """
    confidence = example.get("reviewer_confidence")
    if confidence is None:
        uncertainty = 1.0  # treat missing as maximum uncertainty
    else:
        uncertainty = 1.0 - 2.0 * abs(float(confidence) - 0.5)

    disagreement_bonus = 1.0 if has_disagreement else 0.0

    marginal_gain_raw = example.get("est_marginal_gain")
    marginal_gain = float(marginal_gain_raw) if marginal_gain_raw is not None else 0.0

    return 0.5 * uncertainty + 0.3 * disagreement_bonus + 0.2 * marginal_gain


# G3: recommended_action routing group ordinals — lower = higher priority
_ACTION_GROUP = {
    "grade-human-axes": 0,
    "your-correctness-call": 1,
    "verify-first": 2,
    "abstain-ok": 3,
}


def _recommend_action(verification: dict, example: dict) -> str:
    """Compute the recommended_action for a review card.

    Heuristic (honest + simple):

    1. correctness_machine_verified == True
       → "grade-human-axes"
         Machine covered correctness; the user judges relevance, addressed-ask,
         obvious-errors, style, completeness.

    2. NOT machine-verified AND user is plausibly able to judge correctness.
       Heuristic: artifact is "short/simple" OR has crosscheck evidence.
       Short/simple = artifact text <= 500 chars (fits in one glance).
       Has evidence = crosscheck_item present (some verification attempt exists,
       even if not machine-anchored — there's something to anchor judgment on).
       → "your-correctness-call"
         Human can make the call; no machine verification available.

    3. NOT machine-verified AND no evidence AND complex artifact (> 500 chars).
       → "verify-first"
         The item is too complex to grade correctness blind; run cub-verify-loop
         first to machine-anchor it, then come back.

    Rationale: the 500-char threshold is a pragmatic proxy for "fits in one glance."
    Short artifacts (short diffs, one-liners, single-file edits) are usually
    legible to a non-specialist user. Long, multi-file diffs are not — they
    require running the check command or independent verification. The crosscheck_item
    heuristic catches items that have ALREADY been through some verification attempt
    (even if not machine-anchored): those rounds give the human an anchoring point
    even without full machine verification.

    Degrade gracefully: if verification is None, treat as not-verified.
    """
    if verification is None:
        verification = {}

    machine_verified = bool(verification.get("correctness_machine_verified"))

    if machine_verified:
        return "grade-human-axes"

    # Not machine-verified — assess plausibility of human correctness judgment
    artifact = example.get("artifact") or ""
    crosscheck_item = example.get("crosscheck_item")

    short_artifact = len(artifact) <= 500
    has_evidence = crosscheck_item is not None

    if short_artifact or has_evidence:
        return "your-correctness-call"

    return "verify-first"


def _coverage_counts(cards: list[dict]) -> dict:
    """Compute verification coverage counts from a list of cards.

    Returns:
        {
            "grade_human_axes": M,   — correctness machine-verified; grade human axes
            "your_correctness_call": K, — user can plausibly judge correctness
            "verify_first": J,       — needs verification before grading
            "total": N,
        }
    """
    m = sum(1 for c in cards if c.get("recommended_action") == "grade-human-axes")
    k = sum(1 for c in cards if c.get("recommended_action") == "your-correctness-call")
    j = sum(1 for c in cards if c.get("recommended_action") in ("verify-first", "abstain-ok"))
    return {
        "grade_human_axes": m,
        "your_correctness_call": k,
        "verify_first": j,
        "total": len(cards),
    }


def _review_progress(store) -> dict:
    """Compute the gold-set progress block for review-next and review-grade.

    gold_n = finetune-slice count (graded/adjudicated, held_out=1, label != "").
    calibrator_ready: gold_n >= 10.
    reward_ready: gold_n >= FINETUNE_MIN_GOLD (20).
    """
    ft = store.agreement_finetune_slice()
    gold_n = ft["n"]
    calibrator_ready = gold_n >= 10
    reward_ready = gold_n >= FINETUNE_MIN_GOLD
    return {
        "gold_n": gold_n,
        "calibrator_at": f"{gold_n}/10",
        "reward_at": f"{gold_n}/{FINETUNE_MIN_GOLD}",
        "calibrator_ready": calibrator_ready,
        "reward_ready": reward_ready,
    }


def _drift(vals: list, min_drop: float) -> tuple:
    """Determine confidence drift from a list of valid confidence values.

    Args:
        vals: list of float confidence values (None already filtered out).
        min_drop: minimum drop from max to latest to flag as regression.

    Returns:
        (drifting: bool, reason: str)
    """
    if len(vals) < 2:
        return (False, "")
    if max(vals) - vals[-1] >= min_drop:
        drop = max(vals) - vals[-1]
        return (True, f"confidence regressed {max(vals):.2f}->{vals[-1]:.2f} (drop {drop:.2f} >= {min_drop})")
    if all(vals[i] < vals[i - 1] for i in range(1, len(vals))):
        return (True, f"confidence strictly declining over last {len(vals)} iterations")
    return (False, "")


def _embedding_for(store, source: str, source_id: str, text: str,
                   model_id: str, encoder=None) -> list[float] | None:
    """Return a cached embedding or compute+cache it.

    Args:
        store:     Store instance (may be None when caching is not needed).
        source:    embedding_cache source key (e.g. 'dataset_example').
        source_id: row id to use as the cache key.
        text:      raw text to embed if not cached.
        model_id:  model identifier for the cache key.
        encoder:   optional callable encoder (for tests / dependency injection).

    Returns:
        list[float] vector, or None if embedding failed.
    """
    from .embed import embed as _embed

    # Try cache first.
    if store is not None:
        cached = store.get_cached_embedding(source, source_id, model_id)
        if cached is not None:
            return cached

    # Compute.
    vecs = _embed([text], encoder=encoder)
    if not vecs:
        return None
    vec = vecs[0]

    # Persist.
    if store is not None:
        store.cache_embedding(source, source_id, model_id, vec)

    return vec


def _token_set(text: str) -> set:
    """Return the lowercased whitespace-token set for a string (empty if None/blank)."""
    if not text:
        return set()
    return set(text.lower().split())


def _token_overlap_count(a: str, b: str) -> int:
    """Number of shared tokens between two strings."""
    return len(_token_set(a) & _token_set(b))


def _select_demos(examples: list[dict], query: str | None, k: int,
                  diversity_threshold: float = 0.5,
                  vector: bool = False,
                  encoder=None,
                  store=None) -> list[dict]:
    """Select the best K demo examples from a gold pool using relevance + diversity + clarity.

    Scoring (per candidate, before diversity):
      - relevance_score: keyword-overlap of (task_context + artifact) with query tokens.
        If no query, relevance_score = 0 for all (rank by created_at recency, newest first).
      - clarity_score: 1.0 if reviewer_confidence is decisive (>= 0.8 or <= 0.2),
        0.5 if moderate (>= 0.65 or <= 0.35), else 0.0. Null confidence = 0.0.

    Combined score = relevance_score + 0.1 * clarity_score  (relevance dominates; clarity breaks ties).

    Diversity (greedy):
      After ranking, greedily add candidates. A candidate is skipped if its token overlap
      with ANY already-selected demo (on task_context+artifact) exceeds diversity_threshold
      (fraction of the candidate's own tokens that appear in an already-selected demo).
      Threshold is applied as: overlap_count / max(1, len(candidate_tokens)) >= diversity_threshold.

    Vector mode (opt-in):
      When vector=True AND (encoder is provided OR ml_available()), rank candidates by
      embedding cosine similarity to the query instead of keyword overlap. Diversity and
      clarity rules still apply.  Falls back to keyword when unavailable.

    Returns a list of at most k dicts, each containing:
      {id, task_context, artifact, human_label, score, mode}
    """
    from .embed import ml_available, embed as _embed, cosine as _cosine, EMBED_MODEL

    if not examples:
        return []

    # Determine effective mode.
    use_vector = vector and (encoder is not None or ml_available())
    mode = "vector" if use_vector else "keyword"
    model_id = EMBED_MODEL if encoder is None else "injected"

    query_tokens = _token_set(query) if query else set()

    # --- Vector scoring ---
    if use_vector and query:
        # Embed the query.
        q_vecs = _embed([query], encoder=encoder)
        if not q_vecs:
            use_vector = False
            mode = "keyword"
        else:
            q_vec = q_vecs[0]

    if use_vector and query:
        scored = []
        for ex in examples:
            ctx = ex.get("task_context") or ""
            art = ex.get("artifact") or ""
            combined = ctx + " " + art
            ex_id = ex.get("id") or ""

            # Get or compute embedding for this example.
            vec = _embedding_for(store, "dataset_example", ex_id, combined, model_id, encoder)
            sim = _cosine(q_vec, vec) if vec else 0.0

            # Clarity bonus (same rule as keyword mode).
            conf = ex.get("reviewer_confidence")
            if conf is not None:
                dist = abs(float(conf) - 0.5)
                if dist >= 0.3:
                    clarity = 1.0
                elif dist >= 0.15:
                    clarity = 0.5
                else:
                    clarity = 0.0
            else:
                clarity = 0.0

            score = sim + 0.001 * clarity  # similarity dominates; clarity breaks ties
            created_at = ex.get("created_at") or 0.0
            scored.append((score, created_at, ex))

        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)

        selected: list[dict] = []
        selected_texts: list[str] = []

        for _, _, ex in scored:
            if len(selected) >= k:
                break
            ctx = ex.get("task_context") or ""
            art = ex.get("artifact") or ""
            candidate_combined = ctx + " " + art
            candidate_tokens = _token_set(candidate_combined)
            n_candidate = max(1, len(candidate_tokens))

            # Diversity (same greedy token-overlap rule as keyword mode).
            too_similar = False
            for sel_text in selected_texts:
                overlap = len(candidate_tokens & _token_set(sel_text))
                if overlap / n_candidate >= diversity_threshold:
                    too_similar = True
                    break
            if too_similar:
                continue

            conf = ex.get("reviewer_confidence")
            if conf is not None:
                dist = abs(float(conf) - 0.5)
                if dist >= 0.3:
                    clarity = 1.0
                elif dist >= 0.15:
                    clarity = 0.5
                else:
                    clarity = 0.0
            else:
                clarity = 0.0

            # Recompute final score for output field.
            ex_id = ex.get("id") or ""
            combined = ctx + " " + art
            vec = _embedding_for(store, "dataset_example", ex_id, combined, model_id, encoder)
            sim = _cosine(q_vec, vec) if vec else 0.0
            final_score = sim + 0.001 * clarity

            selected.append({
                "id": ex["id"],
                "task_context": ex.get("task_context"),
                "artifact": ex.get("artifact"),
                "human_label": ex.get("human_label"),
                "score": final_score,
                "mode": mode,
            })
            selected_texts.append(candidate_combined)

        return selected

    # --- Keyword scoring (default) ---
    scored = []
    for ex in examples:
        ctx = ex.get("task_context") or ""
        art = ex.get("artifact") or ""
        combined = ctx + " " + art

        # Relevance
        if query_tokens:
            rel = len(query_tokens & _token_set(combined))
        else:
            rel = 0

        # Clarity (decisive reviewer_confidence)
        conf = ex.get("reviewer_confidence")
        if conf is not None:
            dist = abs(float(conf) - 0.5)
            if dist >= 0.3:       # conf >= 0.8 or conf <= 0.2
                clarity = 1.0
            elif dist >= 0.15:    # conf in [0.35,0.65] exclusive
                clarity = 0.5
            else:
                clarity = 0.0
        else:
            clarity = 0.0

        score = rel + 0.1 * clarity
        # Tie-break by recency (negated created_at so newer > older)
        created_at = ex.get("created_at") or 0.0
        scored.append((score, created_at, ex))

    # Sort descending by (score, created_at) — higher score first, newer first on tie
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)

    selected = []
    selected_texts = []  # task_context + artifact for each selected demo

    for _, _, ex in scored:
        if len(selected) >= k:
            break
        ctx = ex.get("task_context") or ""
        art = ex.get("artifact") or ""
        candidate_combined = ctx + " " + art
        candidate_tokens = _token_set(candidate_combined)
        n_candidate = max(1, len(candidate_tokens))

        # Diversity check: skip if too similar to any already-selected demo
        too_similar = False
        for sel_text in selected_texts:
            overlap = len(candidate_tokens & _token_set(sel_text))
            if overlap / n_candidate >= diversity_threshold:
                too_similar = True
                break
        if too_similar:
            continue

        conf = ex.get("reviewer_confidence")
        if conf is not None:
            dist = abs(float(conf) - 0.5)
            if dist >= 0.3:
                clarity = 1.0
            elif dist >= 0.15:
                clarity = 0.5
            else:
                clarity = 0.0
        else:
            clarity = 0.0
        rel = len(query_tokens & _token_set(candidate_combined)) if query_tokens else 0
        final_score = rel + 0.1 * clarity

        selected.append({
            "id": ex["id"],
            "task_context": ex.get("task_context"),
            "artifact": ex.get("artifact"),
            "human_label": ex.get("human_label"),
            "score": final_score,
            "mode": mode,
        })
        selected_texts.append(candidate_combined)

    return selected


# Crosscheck adjudication outcomes — shared by the metrics handler and the snapshot
# helper so the two never drift (the whole point of the snapshot feature).
_OUTCOME_KEYS = ("critic_right", "original_right", "productive")


def _compute_snapshot_metrics(store, review_store=None) -> dict:
    """Compute the scalar metrics used by both `cub metrics` and metric snapshots.

    Args:
        store: operational Store (per-project) — jobs, iterations, principles, memory.
        review_store: optional home-level learning Store (review.db).  When provided,
            learning/judgment fields (agreement, n_gold, audit_rate, active_grade_fraction,
            calibration_ece, policy_lift) are read from review_store.  When None, the
            operational store is used for all fields (backward-compat with tests that
            seed learning data in the ops db and don't set $CUB_REVIEW_DB).

    Returns a dict with exactly these keys:
      agreement, n_gold, audit_rate, critic_precision, critic_value_rate,
      principles_count, jobs_passed, jobs_total, median_iters_to_done,
      memory_count, active_grade_fraction, policy_lift
    """
    import statistics as _stats

    # learning_store: the db that holds learning/judgment tables.
    # Falls back to the operational store when no review_store is provided so that
    # existing tests (which seed everything in a single db) continue to pass.
    learning_store = review_store if review_store is not None else store

    # Calibration / agreement — from learning db
    cal = learning_store.get_agreement()
    audit_rate, _ = _audit_rate(cal)
    if cal is not None:
        agreement = cal.get("agreement")
        n_gold = cal.get("n_gold")
    else:
        agreement = None
        n_gold = None

    # Principles — operational
    principles_count = len(store.list_active_principles())

    # Jobs — operational
    jobs = store.list_jobs()
    jobs_total = len(jobs)
    passed_jobs = [j for j in jobs if j.get("status") == "passed"]
    jobs_passed = len(passed_jobs)

    # Median iterations to done (passed jobs only) — operational
    iters_counts = []
    for j in passed_jobs:
        iters = store.get_iterations(j["job_id"])
        iters_counts.append(len(iters))
    median_iters_to_done = _stats.median(iters_counts) if iters_counts else None

    # Critic calibration — from learning db (crosscheck lives in review db in Phase B+;
    # in Phase A crosscheck is still written per-project, so we read from learning_store
    # which may be the ops store when CUB_REVIEW_DB is not set)
    crosscheck_rows = learning_store.list_crosscheck()
    cc_diverged_rows = [r for r in crosscheck_rows if r.get("agree") == 0]
    cc_adj_rows = [r for r in cc_diverged_rows if r.get("outcome") is not None]
    cc_adjudicated = len(cc_adj_rows)
    cc_outcome_counts = {k: 0 for k in _OUTCOME_KEYS}
    for r in cc_adj_rows:
        oc = r.get("outcome")
        if oc in cc_outcome_counts:
            cc_outcome_counts[oc] += 1
    if cc_adjudicated > 0:
        critic_precision = cc_outcome_counts["critic_right"] / cc_adjudicated
        critic_value_rate = (cc_outcome_counts["critic_right"] + cc_outcome_counts["productive"]) / cc_adjudicated
    else:
        critic_precision = None
        critic_value_rate = None

    # Memory notes — operational
    memory_count = store.count_memory()

    # Active grade fraction — from learning db
    # A higher fraction means more of the grading budget went to high-information examples
    # (better data efficiency via active sampling).
    human_grades = learning_store.list_dataset_examples(graded_by="human")
    if human_grades:
        active_count = sum(1 for e in human_grades if e.get("sampled_by") == "active")
        active_grade_fraction = active_count / len(human_grades)
    else:
        active_grade_fraction = None

    # Self-play blind spots — operational (probes live per-project)
    surfaced_probes = store.list_probes(status="surfaced", source="selfplay")
    selfplay_blindspots = len(surfaced_probes)

    # Calibration health — from learning db
    cal_row = learning_store.get_confidence_calibration()
    calibration_ece = cal_row["ece_after"] if cal_row else None
    calibration_method = cal_row["method"] if cal_row else None

    # Policy lift — from learning db
    policy_lift = learning_store.compute_policy_lift()

    return {
        "agreement": agreement,
        "n_gold": n_gold,
        "audit_rate": audit_rate,
        "critic_precision": critic_precision,
        "critic_value_rate": critic_value_rate,
        "principles_count": principles_count,
        "jobs_passed": jobs_passed,
        "jobs_total": jobs_total,
        "median_iters_to_done": median_iters_to_done,
        "memory_count": memory_count,
        "active_grade_fraction": active_grade_fraction,
        "selfplay_blindspots": selfplay_blindspots,
        "calibration_ece": calibration_ece,
        "calibration_method": calibration_method,
        "policy_lift": policy_lift,
    }


def _top_terms(texts: list[str], n: int = 5) -> list[str]:
    """Return the top-N most-frequent content tokens across a list of texts.

    Filters out short stop-words (length <= 2) and very common English function
    words so the terms are informative keyword summaries of the cluster.
    """
    _STOP = {
        "the", "a", "an", "is", "in", "it", "to", "of", "and", "or", "for",
        "not", "be", "are", "was", "but", "on", "at", "as", "by", "do",
        "if", "no", "we", "so", "he", "she", "they", "this", "that",
        "with", "from", "has", "have", "had", "all", "when", "up",
        "out", "one", "can", "than", "then", "its", "also",
    }
    freq: dict[str, int] = {}
    for text in texts:
        for tok in text.lower().split():
            # Strip punctuation from edges
            tok = tok.strip(".,;:!?\"'()-")
            if len(tok) <= 2:
                continue
            if tok in _STOP:
                continue
            freq[tok] = freq.get(tok, 0) + 1
    if not freq:
        return []
    sorted_terms = sorted(freq.items(), key=lambda kv: kv[1], reverse=True)
    return [t for t, _ in sorted_terms[:n]]


def error_clusters(store, k: int | None = None, source: str = "all",
                   encoder=None) -> dict:
    """Embed cub failures/disagreements and cluster them to surface systematic weaknesses.

    Args:
        store:   Store instance for data access and embedding cache.
        k:       Number of clusters. If None, auto = ceil(sqrt(n/2)), capped at 10.
        source:  "escalated" | "crosscheck" | "all".
        encoder: Optional injected encoder callable (for tests / determinism).

    Returns:
        dict with keys: available, n_failures, clusters (list of cluster dicts).
        Each cluster dict: cluster_id, size, representative_text, top_terms, member_ids.

    Graceful degradation:
        - If ML / sklearn not available: {"available": False, "message": ..., "clusters": []}.
        - If < 3 failures: {"available": True, "n_failures": n, "clusters": [], "reason": ...}.
    """
    import math as _math
    from .embed import ml_available as _ml_available, EMBED_MODEL as _EMBED_MODEL

    # ── Gather failure texts ──────────────────────────────────────────────────
    items: list[dict] = []  # each: {id, source, text}

    if source in ("escalated", "all"):
        escalated_jobs = store.list_jobs(status="escalated")
        for job in escalated_jobs:
            job_id = job.get("job_id", "")
            goal = job.get("goal") or ""
            # Include brief context if available: goal is the main failure descriptor
            text = goal.strip()
            if text:
                items.append({"id": f"escalated:{job_id}", "source": "escalated", "text": text})

    if source in ("crosscheck", "all"):
        disagreements = store.list_crosscheck(disagreements_only=True)
        for row in disagreements:
            row_id = row.get("id", "")
            task_ctx = row.get("task_context") or ""
            div_note = row.get("divergence_note") or ""
            parts = []
            if task_ctx:
                parts.append(task_ctx)
            if div_note:
                parts.append(div_note)
            text = " ".join(parts).strip()
            if text:
                items.append({"id": f"crosscheck:{row_id}", "source": "crosscheck", "text": text})

    n = len(items)

    # ── Graceful: too few failures (count-only, no sklearn needed) ───────────
    # This check is intentionally BEFORE the sklearn/ML availability checks so
    # that "too few failures" is returned even when [ml] is not installed.
    if n < 3:
        return {
            "available": True,
            "n_failures": n,
            "clusters": [],
            "reason": "too few failures",
        }

    # ── Graceful: ML unavailable ──────────────────────────────────────────────
    avail = encoder is not None or _ml_available()
    if not avail:
        return {
            "available": False,
            "message": (
                "ML deps not installed. Run: pip install 'overseer[ml]' "
                "to enable error clustering."
            ),
            "clusters": [],
        }

    # Check sklearn availability
    try:
        from sklearn.cluster import KMeans  # type: ignore  # noqa: F401
        _sklearn_ok = True
    except ImportError:
        _sklearn_ok = False

    if not _sklearn_ok:
        return {
            "available": False,
            "message": "scikit-learn not installed. Run: pip install 'overseer[ml]'.",
            "clusters": [],
        }

    # ── Embed all items ───────────────────────────────────────────────────────
    model_id = _EMBED_MODEL if encoder is None else "injected"
    vectors: list[list[float]] = []
    for item in items:
        vec = _embedding_for(store, "error_cluster", item["id"], item["text"], model_id, encoder)
        if vec is None:
            # Shouldn't happen since we checked avail, but be safe
            return {
                "available": False,
                "message": "Embedding failed unexpectedly.",
                "clusters": [],
            }
        vectors.append(vec)

    # ── Determine k ──────────────────────────────────────────────────────────
    if k is None:
        k = max(2, min(10, int(_math.ceil(_math.sqrt(n / 2)))))
    else:
        k = max(2, min(k, n))

    # ── Cluster (KMeans, deterministic seed=42) ───────────────────────────────
    import numpy as _np
    from sklearn.cluster import KMeans as _KMeans

    X = _np.array(vectors)
    km = _KMeans(n_clusters=k, random_state=42, n_init=10)
    labels = km.fit_predict(X)
    centroids = km.cluster_centers_

    # ── Build cluster results ─────────────────────────────────────────────────
    cluster_map: dict[int, list[int]] = {}
    for idx, label in enumerate(labels):
        cluster_map.setdefault(int(label), []).append(idx)

    clusters: list[dict] = []
    for label, member_indices in cluster_map.items():
        centroid = centroids[label]

        # Find member closest to centroid (representative)
        best_idx = member_indices[0]
        best_cos = -2.0
        from .embed import cosine as _cosine
        c_list = list(map(float, centroid))
        for idx in member_indices:
            sim = _cosine(c_list, vectors[idx])
            if sim > best_cos:
                best_cos = sim
                best_idx = idx

        member_texts = [items[i]["text"] for i in member_indices]
        clusters.append({
            "cluster_id": label,
            "size": len(member_indices),
            "representative_text": items[best_idx]["text"],
            "top_terms": _top_terms(member_texts),
            "member_ids": [items[i]["id"] for i in member_indices],
        })

    # Sort by size descending
    clusters.sort(key=lambda c: c["size"], reverse=True)

    return {
        "available": True,
        "n_failures": n,
        "clusters": clusters,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cub")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # brief-show <path>
    s = sub.add_parser("brief-show")
    s.add_argument("path")

    # job-create
    s = sub.add_parser("job-create")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--brief", required=True)
    s.add_argument("--batch-id", default=None)
    s.add_argument("--deps", default=None, help="JSON list of dep job_ids, e.g. '[\"a\",\"b\"]'")
    s.add_argument("--status", default="running", help="Initial job status (default: running)")
    s.add_argument("--program-id", default=None)
    s.add_argument("--plain", action="store_true", default=False,
                   help="Plain-files mode: skip git worktree; agent edits the target_dir directly")
    s.add_argument("--high-stakes", action="store_true", default=False)
    s.add_argument("--above-paygrade", action="store_true", default=False)
    s.add_argument("--oracle-files-json", default=None, dest="oracle_files_json",
                   help="JSON {path: contents} or [paths] of oracle files to freeze at job-create time. "
                        "Computes sha256 of each file's contents and calls set_oracle on the new job. "
                        "This is the canonical oracle freeze point for the real intake/framer flow.")


    # job-set-status
    s = sub.add_parser("job-set-status")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--status", required=True)

    # job-status
    s = sub.add_parser("job-status")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)

    # job-list
    s = sub.add_parser("job-list")
    s.add_argument("--db", required=True)
    s.add_argument("--batch-id", default=None)
    s.add_argument("--status", default=None)

    # job-bump-escalation
    s = sub.add_parser("job-bump-escalation")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)

    # iter-add
    s = sub.add_parser("iter-add")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--n", required=True)
    s.add_argument("--verdict", required=True)
    s.add_argument("--detail", required=True)
    s.add_argument("--commit-sha", required=True)
    s.add_argument("--confidence", default="1.0")
    s.add_argument("--diff", default=None)
    s.add_argument("--worktree", default=None)
    s.add_argument("--base", default=None)
    s.add_argument("--checkpoint-sha", default=None)

    # iter-list
    s = sub.add_parser("iter-list")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)

    # commit --worktree --message [--db --job-id for plain-mode no-op]
    s = sub.add_parser("commit")
    s.add_argument("--worktree", required=True)
    s.add_argument("--message", required=True)
    s.add_argument("--db", default=None, help="DB path (required for plain-mode no-op check)")
    s.add_argument("--job-id", default=None, dest="job_id", help="Job ID (required for plain-mode no-op check)")

    # diff --worktree --base [--db --job-id for plain-mode file diff]
    s = sub.add_parser("diff")
    s.add_argument("--worktree", required=True)
    s.add_argument("--base", default=None, help="Base SHA (git mode) or omit for plain-mode")
    s.add_argument("--db", default=None, help="DB path (for plain-mode lookup)")
    s.add_argument("--job-id", default=None, dest="job_id", help="Job ID (for plain-mode lookup)")

    # check --worktree --check-command
    s = sub.add_parser("check")
    s.add_argument("--worktree", required=True)
    s.add_argument("--check-command", required=True)

    # order-tasks --tasks-json <json>
    s = sub.add_parser("order-tasks")
    s.add_argument("--tasks-json", required=True)

    # baseline-guard --target --check-json <json>
    s = sub.add_parser("baseline-guard")
    s.add_argument("--target", required=True)
    s.add_argument("--check-json", required=True)

    # materialize --target --files-json <json> [--db --job-id for oracle freeze]
    s = sub.add_parser("materialize")
    s.add_argument("--target", required=True)
    s.add_argument("--files-json", required=True)
    s.add_argument("--db", default=None,
                   help="DB path (optional — when supplied with --job-id, freezes the oracle checksums on the job)")
    s.add_argument("--job-id", default=None, dest="materialize_job_id",
                   help="Job ID (optional — when supplied with --db, freezes the oracle checksums)")

    # advance-target --target --branch [--into <program_branch>] [--human-approved]
    s = sub.add_parser("advance-target")
    s.add_argument("--target", required=True)
    s.add_argument("--branch", required=True)
    s.add_argument("--into", default=None, dest="into_branch")
    s.add_argument("--human-approved", action="store_true", default=False,
                   dest="human_approved",
                   help="Human explicitly signed off on infra/integrity changes. "
                        "MUST NOT be set by the autonomous loop itself.")

    # score-tally --pairs-json <[[reviewer,human],...]>
    s = sub.add_parser("score-tally")
    s.add_argument("--pairs-json", required=True)

    # feedback-add
    s = sub.add_parser("feedback-add")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--n", required=True)
    s.add_argument("--human-verdict", required=True)
    s.add_argument("--note", default="")

    # principle-add
    s = sub.add_parser("principle-add")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--text", required=True)
    s.add_argument("--domain", required=True)
    s.add_argument("--source-feedback-id", default=None)

    # principles-list
    s = sub.add_parser("principles-list")
    s.add_argument("--db", required=True)

    # principle-retire
    s = sub.add_parser("principle-retire")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)

    # gold-add
    s = sub.add_parser("gold-add")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--job-id", default=None)
    s.add_argument("--n", default=None)
    s.add_argument("--human-verdict", required=True)
    s.add_argument("--source-feedback-id", default=None)

    # gold-list
    s = sub.add_parser("gold-list")
    s.add_argument("--db", required=True)

    # probe-add
    s = sub.add_parser("probe-add")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--principle-id", required=True)
    s.add_argument("--scenario", required=True)
    s.add_argument("--candidate-answer", required=True)
    s.add_argument("--intended-verdict", required=True)
    s.add_argument("--is-contrast", default="0")
    s.add_argument("--reviewer-verdict", default=None)
    s.add_argument("--reviewer-confidence", default="0.0")
    s.add_argument("--status", default="pending")
    s.add_argument("--source", default=None,
                   help="Origin tag for the probe (e.g. 'selfplay'); null for learn-loop contrast probes")

    # probe-grade
    s = sub.add_parser("probe-grade")
    s.add_argument("--db", required=True)
    s.add_argument("--probe-id", required=True)
    s.add_argument("--verdict", required=True)

    # probe-list
    s = sub.add_parser("probe-list")
    s.add_argument("--db", required=True)
    s.add_argument("--status", default=None)

    # clean-streak-bump
    s = sub.add_parser("clean-streak-bump")
    s.add_argument("--db", required=True)
    s.add_argument("--principle-id", required=True)

    # clean-streak-reset
    s = sub.add_parser("clean-streak-reset")
    s.add_argument("--db", required=True)
    s.add_argument("--principle-id", required=True)

    # set-calibrated
    s = sub.add_parser("set-calibrated")
    s.add_argument("--db", required=True)
    s.add_argument("--principle-id", required=True)
    s.add_argument("--value", default="1")

    # feedback-list
    s = sub.add_parser("feedback-list")
    s.add_argument("--db", required=True)
    s.add_argument("--undistilled", action="store_true", default=False)

    # feedback-mark-distilled
    s = sub.add_parser("feedback-mark-distilled")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)

    # reviewable --db
    s = sub.add_parser("reviewable")
    s.add_argument("--db", required=True)

    # dashboard --db [--port]
    s = sub.add_parser("dashboard")
    s.add_argument("--db", required=True)
    s.add_argument("--port", type=int, default=8000)

    # label-add
    s = sub.add_parser("label-add")
    s.add_argument("--db", default=None)
    s.add_argument("--id", required=True)
    s.add_argument("--task-context", required=True)
    s.add_argument("--artifact", required=True)
    s.add_argument("--reviewer-state", required=True)
    s.add_argument("--reviewer-confidence", required=True)
    s.add_argument("--human-label", required=True)
    s.add_argument("--quality", default=None)
    s.add_argument("--source", required=True)
    s.add_argument("--held-out", default="0")
    s.add_argument("--est-marginal-gain", default=None, type=float)
    s.add_argument("--graded-by", default="human")
    s.add_argument("--audit-status", default=None)
    s.add_argument("--human-confidence", default=None, type=float)
    s.add_argument("--human-competence", default="backed")
    s.add_argument("--sampled-by", default=None,
                   help="How this example was selected for grading (active|ramp|null)")
    s.add_argument("--provenance", choices=["graded", "adjudicated", "corroborated"], default=None)
    s.add_argument("--crosscheck-item", default=None)

    # trust-status
    s = sub.add_parser("trust-status")
    s.add_argument("--db", default=None)


    # dataset-list
    s = sub.add_parser("dataset-list")
    s.add_argument("--db", default=None)
    s.add_argument("--source", default=None)
    s.add_argument("--held-out", default=None)
    s.add_argument("--graded-by", default=None)
    s.add_argument("--audit-status", default=None)
    s.add_argument("--human-competence", default=None)

    # dataset-export
    s = sub.add_parser("dataset-export")
    s.add_argument("--db", default=None)
    s.add_argument("--source", default=None)
    s.add_argument("--held-out", default=None)
    s.add_argument("--graded-by", default=None)
    s.add_argument("--audit-status", default=None)
    s.add_argument("--human-competence", default=None)

    # set-agreement
    s = sub.add_parser("set-agreement")
    s.add_argument("--db", required=True)
    s.add_argument("--value", required=True, type=float)
    s.add_argument("--n", required=True, type=int)

    # get-agreement
    s = sub.add_parser("get-agreement")
    s.add_argument("--db", required=True)

    # audit-decide
    s = sub.add_parser("audit-decide")
    s.add_argument("--db", required=True)
    s.add_argument("--rate-only", action="store_true", default=False)

    # audit-priority
    s = sub.add_parser("audit-priority")
    s.add_argument("--db", default=None)
    s.add_argument("--limit", type=int, default=None)
    s.add_argument("--status", default=None, dest="audit_status",
                   help="Filter by audit_status (default: pending_audit + self_accepted)")

    # replay-label
    s = sub.add_parser("replay-label")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--human-label", required=True)
    s.add_argument("--quality", default=None)
    s.add_argument("--held-out", default="0")
    s.add_argument("--human-competence", default="backed")

    # doctor
    s = sub.add_parser("doctor")
    s.add_argument("--json", action="store_true", dest="doctor_json", default=False,
                   help="Output health report as JSON")
    s.add_argument("--db", default=None, help="Override DB path for doctor report")

    # state-set
    s = sub.add_parser("state-set")
    s.add_argument("--db", default=None)
    s.add_argument("--project", required=True)
    s.add_argument("--goal", default=None)
    s.add_argument("--current-focus", default=None)
    s.add_argument("--next-action", default=None)
    s.add_argument("--status", default=None)

    # state-plan-add
    s = sub.add_parser("state-plan-add")
    s.add_argument("--db", default=None)
    s.add_argument("--project", required=True)
    s.add_argument("--item", required=True)

    # state-plan-check
    s = sub.add_parser("state-plan-check")
    s.add_argument("--db", default=None)
    s.add_argument("--project", required=True)
    s.add_argument("--item", required=True)

    # state-decision-add
    s = sub.add_parser("state-decision-add")
    s.add_argument("--db", default=None)
    s.add_argument("--project", required=True)
    s.add_argument("--text", required=True)

    # state-get
    s = sub.add_parser("state-get")
    s.add_argument("--db", default=None)
    s.add_argument("--project", required=True)
    s.add_argument("--format", default="text", choices=["text", "json"])

    # state-list
    s = sub.add_parser("state-list")
    s.add_argument("--db", default=None)

    # crosscheck-record
    s = sub.add_parser("crosscheck-record")
    s.add_argument("--db", default=None)
    s.add_argument("--id", required=True)
    s.add_argument("--task-context", required=True)
    s.add_argument("--artifact", required=True)
    s.add_argument("--reviewer-verdict", required=True)
    s.add_argument("--critic-verdict", required=True)
    s.add_argument("--divergence-note", default=None)

    # crosscheck-list
    s = sub.add_parser("crosscheck-list")
    s.add_argument("--db", default=None)
    s.add_argument("--disagreements", action="store_true", default=False)
    s.add_argument("--unadjudicated", action="store_true", default=False)
    s.add_argument("--outcome", default=None)
    s.add_argument("--not-distilled", action="store_true", default=False)

    # crosscheck-mark-distilled
    s = sub.add_parser("crosscheck-mark-distilled")
    s.add_argument("--db", default=None)
    s.add_argument("--id", required=True)

    # crosscheck-adjudicate
    s = sub.add_parser("crosscheck-adjudicate")
    s.add_argument("--db", default=None)
    s.add_argument("--id", required=True)
    s.add_argument("--outcome", required=True)
    s.add_argument("--lesson", default=None)

    # verification-eval-record
    s = sub.add_parser("verification-eval-record")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--corpus-id", required=True)
    s.add_argument("--kind", required=True, choices=["seeded_error", "correct"])
    s.add_argument("--intended-verdict", required=True)
    s.add_argument("--produced-verdict", required=True)

    # verification-eval-method-record
    s = sub.add_parser("verification-eval-method-record")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--item-id", required=True)
    s.add_argument("--method", required=True, choices=[
        "falsify", "opposite-assumptions", "sensitivity-sweep",
        "independent-rederivation", "real-data"])
    s.add_argument("--caught", required=True, type=int, choices=[0, 1])
    s.add_argument("--machine-anchored", required=True, type=int, choices=[0, 1])

    # verification-eval-report
    s = sub.add_parser("verification-eval-report")
    s.add_argument("--db", required=True)
    s.add_argument("--corpus-id", default=None)

    # independence-weights
    s = sub.add_parser("independence-weights")
    s.add_argument("--db", required=True)
    s.add_argument("--corpus-id", default=None)

    # verification-catch-snapshot
    s = sub.add_parser("verification-catch-snapshot")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--corpus-id", default=None)

    # stall-check
    s = sub.add_parser("stall-check")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--window", type=int, default=2)

    # drift-check
    s = sub.add_parser("drift-check")
    s.add_argument("--db", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--window", type=int, default=3)
    s.add_argument("--min-drop", type=float, default=0.15)

    # metrics
    s = sub.add_parser("metrics")
    s.add_argument("--db", required=True)
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--json", dest="as_json", action="store_true", default=False)

    # portfolio-status
    s = sub.add_parser("portfolio-status")
    s.add_argument("--db", required=True)
    s.add_argument("--batch-id", default=None)
    s.add_argument("--json", dest="as_json", action="store_true", default=False)

    # portfolio-next
    s = sub.add_parser("portfolio-next")
    s.add_argument("--db", required=True)
    s.add_argument("--batch-id", required=True)

    # snapshot
    s = sub.add_parser("snapshot")
    s.add_argument("--db", required=True)

    # trend
    s = sub.add_parser("trend")
    s.add_argument("--db", required=True)
    s.add_argument("--last", type=int, default=None)
    s.add_argument("--json", dest="as_json", action="store_true", default=False)
    s.add_argument("--min-regression", type=float, default=0.0, dest="min_regression")

    # program-create
    s = sub.add_parser("program-create")
    s.add_argument("--db", required=True)
    s.add_argument("--program-id", required=True)
    s.add_argument("--question", default=None)
    s.add_argument("--field", default=None)
    s.add_argument("--budget-wall", type=float, default=None)
    s.add_argument("--budget-subquestions", type=int, default=None)
    s.add_argument("--budget-depth", type=int, default=None)
    s.add_argument("--kind", default="research")
    s.add_argument("--program-branch", default=None)

    # program-get
    s = sub.add_parser("program-get")
    s.add_argument("--db", required=True)
    s.add_argument("--program-id", required=True)

    # program-update
    s = sub.add_parser("program-update")
    s.add_argument("--db", required=True)
    s.add_argument("--program-id", required=True)
    s.add_argument("--status", default=None)
    s.add_argument("--set-status", default=None, dest="set_status")
    s.add_argument("--add-open-question", default=None)
    s.add_argument("--add-finding", default=None)
    s.add_argument("--add-thread", default=None)

    # program-list
    s = sub.add_parser("program-list")
    s.add_argument("--db", required=True)
    s.add_argument("--status", default=None)
    s.add_argument("--kind", default=None)

    # program-status
    s = sub.add_parser("program-status")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True, dest="program_id")

    # memory-add
    s = sub.add_parser("memory-add")
    s.add_argument("--db", required=True)
    s.add_argument("--project", required=True)
    s.add_argument("--kind", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--content", required=True)
    s.add_argument("--source", default=None)

    # memory-list
    s = sub.add_parser("memory-list")
    s.add_argument("--db", required=True)
    s.add_argument("--project", required=True)
    s.add_argument("--kind", default=None)
    s.add_argument("--query", default=None)
    s.add_argument("--limit", type=int, default=None)
    s.add_argument("--vector", action="store_true", default=False,
                   help="Use semantic (embedding) ranking instead of keyword overlap. "
                        "Requires [ml] extra; falls back to keyword if unavailable.")

    # memory-retire
    s = sub.add_parser("memory-retire")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)

    # briefing
    s = sub.add_parser("briefing")
    s.add_argument("--db", required=True)
    s.add_argument("--project", default=None)
    s.add_argument("--json", dest="as_json", action="store_true", default=False)

    # data-request-add
    s = sub.add_parser("data-request-add")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--job-id", required=True)
    s.add_argument("--program-id", default=None)
    s.add_argument("--source", required=True)
    s.add_argument("--query", required=True)
    s.add_argument("--reason", required=True)

    # data-request-list
    s = sub.add_parser("data-request-list")
    s.add_argument("--db", required=True)
    s.add_argument("--status", default=None)
    s.add_argument("--program-id", default=None)

    # data-request-resolve
    s = sub.add_parser("data-request-resolve")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)

    # classify-changes
    s = sub.add_parser("classify-changes")
    s.add_argument("--db", default=None, help="Ignored — kept for CLI uniformity")
    s.add_argument("--files", default=None,
                   help="JSON list of repo-relative paths to classify")
    s.add_argument("--target", default=None,
                   help="Path to the target repo (for git-range form)")
    s.add_argument("--branch", default=None,
                   help="Branch to diff (for git-range form)")
    s.add_argument("--base", default=None,
                   help="Base SHA to diff against (for git-range form)")

    # eval-freeze
    s = sub.add_parser("eval-freeze")
    s.add_argument("--db", required=True)
    s.add_argument("--version", default=None,
                   help="Version string (default: eval-<YYYYMMDD-HHMMSS>)")
    s.add_argument("--note", default=None)

    # eval-list
    s = sub.add_parser("eval-list")
    s.add_argument("--db", required=True)

    # eval-items
    s = sub.add_parser("eval-items")
    s.add_argument("--db", required=True)
    s.add_argument("--version", required=True)

    # eval-score --predictions '<json>'  (no db needed; pure computation)
    s = sub.add_parser("eval-score")
    s.add_argument("--predictions", required=True,
                   help="JSON list of {verdict, confidence, truth} objects, "
                        "or @path to a JSON file")

    # eval-run-add --db ... --eval-version ... --label ... --agreement ... --ece ... --brier ... --n ...
    s = sub.add_parser("eval-run-add")
    s.add_argument("--db", required=True)
    s.add_argument("--id", default=None,
                   help="Row id (default: auto-generated UUID)")
    s.add_argument("--eval-version", required=True)
    s.add_argument("--label", required=True)
    s.add_argument("--agreement", required=True, type=float)
    s.add_argument("--ece", required=True, type=float)
    s.add_argument("--brier", required=True, type=float)
    s.add_argument("--n", required=True, type=int)

    # eval-run-list --db ... [--eval-version ...] [--label ...]
    s = sub.add_parser("eval-run-list")
    s.add_argument("--db", required=True)
    s.add_argument("--eval-version", default=None)
    s.add_argument("--label", default=None)

    # eval-run-latest --db ... --eval-version <v> [--label <l>]
    s = sub.add_parser("eval-run-latest")
    s.add_argument("--db", required=True)
    s.add_argument("--eval-version", required=True)
    s.add_argument("--label", default=None)

    # eval-gate --db ... --eval-version <v> --baseline <label> --candidate <label>
    #           [--min-drop 0.02] [--max-ece-increase 0.05]
    s = sub.add_parser("eval-gate")
    s.add_argument("--db", required=True)
    s.add_argument("--eval-version", required=True)
    s.add_argument("--baseline", required=True)
    s.add_argument("--candidate", required=True)
    s.add_argument("--min-drop", type=float, default=0.02,
                   help="Maximum allowed agreement drop (default 0.02)")
    s.add_argument("--max-ece-increase", type=float, default=0.05,
                   help="Maximum allowed ECE increase (default 0.05)")

    # demos-select --db ... [--query <text>] [--k N] [--vector]
    s = sub.add_parser("demos-select")
    s.add_argument("--db", required=True)
    s.add_argument("--query", default=None,
                   help="Text to rank demos by relevance; "
                        "if omitted, demos are ranked by recency.")
    s.add_argument("--k", type=int, default=5,
                   help="Maximum number of demos to return (default: 5).")
    s.add_argument("--vector", action="store_true", default=False,
                   help="Use semantic (embedding) ranking instead of keyword overlap. "
                        "Requires [ml] extra; falls back to keyword if unavailable.")    # verify-trigger (pure-local, deterministic — no Claude/network)
    s = sub.add_parser("verify-trigger")
    s.add_argument("--db", required=True)
    s.add_argument("--item", required=True)              # item/artifact identifier
    s.add_argument("--job-id", default=None)             # if given, read jobs.high_stakes
    s.add_argument("--high-stakes", action="store_true") # explicit override
    s.add_argument("--reviewer-confidence", type=float, default=None)
    s.add_argument("--graded-verdict", default=None)     # human graded verdict for the item

    # crosscheck-round-record (pure-local, deterministic — write one diversified round)
    s = sub.add_parser("crosscheck-round-record")
    s.add_argument("--db", required=True)
    s.add_argument("--id", required=True)            # round row id (caller-supplied; deterministic)
    s.add_argument("--item", required=True)          # item/artifact identifier
    s.add_argument("--round-n", type=int, required=True)
    s.add_argument("--method", required=True,
                   choices=["falsify", "opposite-assumptions", "sensitivity-sweep",
                            "independent-rederivation", "real-data"])
    s.add_argument("--verdict", required=True)
    s.add_argument("--confidence", type=float, required=True)
    s.add_argument("--machine-anchored", required=True, choices=["0", "1"])
    s.add_argument("--what-varied", default=None)
    s.add_argument("--grounding-path", default=None)   # path to grounding.json evidence
    s.add_argument("--check-command", default=None)    # check run via _run_check as evidence
    s.add_argument("--target", default=None)           # target repo for baseline non-vacuity

    # crosscheck-rounds (pure-local — read independence over an item's rounds)
    s = sub.add_parser("crosscheck-rounds")
    s.add_argument("--db", required=True)
    s.add_argument("--item", required=True)

    # reward-export (pure-local NDJSON — raw signals + provenance tier, NO composite scalar)
    s = sub.add_parser("reward-export")
    s.add_argument("--db", default=None)
    s.add_argument("--source", default=None)
    s.add_argument("--out", default=None)

    # finetune-readiness (pure-local, read-only — gate report, no auto-train)
    s = sub.add_parser("finetune-readiness")
    s.add_argument("--db", default=None)

    # verify-status (pure-local, deterministic — consolidated trust+efficacy+reward readout)
    s = sub.add_parser("verify-status")
    s.add_argument("--db", default=None)
    s.add_argument("--format", choices=["json", "text"], default="json")

    # calibrate-confidence (pure-local — fit Platt + isotonic on gold; store best calibrator)
    s = sub.add_parser("calibrate-confidence")
    s.add_argument("--db", default=None)
    s.add_argument("--bins", type=int, default=10,
                   help="Number of ECE bins (default: 10)")

    # calibrated-confidence (pure-local — apply stored calibrator to a raw confidence value)
    s = sub.add_parser("calibrated-confidence")
    s.add_argument("--db", default=None)
    s.add_argument("--raw", type=float, required=True,
                   help="Raw reviewer confidence in [0, 1]")

    # decision-log-add (pure-local — log a cub decision)
    s = sub.add_parser("decision-log-add")
    s.add_argument("--db", default=None)
    s.add_argument("--id", required=True)
    s.add_argument("--decision-point", required=True,
                   help="Decision point type: route, check_pattern, high_stakes, audit_rate")
    s.add_argument("--action", required=True)
    s.add_argument("--job-id", default=None)
    s.add_argument("--n", type=int, default=None)
    s.add_argument("--context", default=None,
                   help="JSON dict of features at decision time")

    # decision-outcome (pure-local — backfill outcome+reward when job resolves)
    s = sub.add_parser("decision-outcome")
    s.add_argument("--db", default=None)
    s.add_argument("--id", required=True)
    s.add_argument("--outcome", required=True)
    s.add_argument("--reward", required=True, type=float)

    # decision-list (pure-local — list decision_log rows)
    s = sub.add_parser("decision-list")
    s.add_argument("--db", default=None)
    s.add_argument("--decision-point", default=None)
    s.add_argument("--job-id", default=None)

    # policy-update (pure-local — recompute mean reward per (decision_point, action))
    s = sub.add_parser("policy-update")
    s.add_argument("--db", default=None)
    s.add_argument("--decision-point", default=None,
                   help="Limit recompute to a specific decision_point (default: all)")

    # policy-recommend (pure-local — return best action for a decision_point)
    s = sub.add_parser("policy-recommend")
    s.add_argument("--db", default=None)
    s.add_argument("--decision-point", required=True)
    s.add_argument("--epsilon", type=float, default=0.1,
                   help="Exploration probability (default: 0.1)")

    # embed-status (pure-local — ML availability + cache count)
    s = sub.add_parser("embed-status")
    s.add_argument("--db", required=True)

    # embed (pure-local — embed a text, gracefully fall back when ML absent)
    s = sub.add_parser("embed")
    s.add_argument("--db", default=None,
                   help="State DB path (used for cache stats only)")
    s.add_argument("--text", required=True,
                   help="Text to embed")

    # error-clusters (pure-local — embed failures + cluster to surface systematic weaknesses)
    s = sub.add_parser("error-clusters")
    s.add_argument("--db", required=True)
    s.add_argument("--k", type=int, default=None,
                   help="Number of clusters (default: auto = ceil(sqrt(n/2)), capped at 10)")
    s.add_argument("--source", default="all", choices=["escalated", "crosscheck", "all"],
                   help="Failure source to cluster (default: all)")

    # train-reward (pure-local — train a small sklearn classifier on gold; data-gated)
    s = sub.add_parser("train-reward")
    s.add_argument("--db", default=None)
    s.add_argument("--force", action="store_true", default=False,
                   help="Skip finetune-readiness gate (for testing with thin data)")

    # reward-eval (pure-local — evaluate a trained reward model on held-out gold)
    s = sub.add_parser("reward-eval")
    s.add_argument("--db", default=None)
    s.add_argument("--model-id", default=None,
                   help="ID of the reward model to evaluate (default: most recent trained)")

    # reward-promote (pure-local — promote a reward model if it meets thresholds)
    s = sub.add_parser("reward-promote")
    s.add_argument("--db", default=None)
    s.add_argument("--model-id", required=True)
    s.add_argument("--min-agreement", type=float, default=0.7,
                   help="Minimum agreement required to promote (default: 0.7)")
    s.add_argument("--max-ece", type=float, default=0.2,
                   help="Maximum ECE allowed to promote (default: 0.2)")

    # reward-predict (pure-local — cheap triage using promoted reward model; NEVER auto-accepts)
    s = sub.add_parser("reward-predict")
    s.add_argument("--db", default=None)
    s.add_argument("--task-context", required=True,
                   help="Task context text for the artifact to predict on")
    s.add_argument("--artifact", required=True,
                   help="Artifact text to predict on")

    # activity-add (home-level; respects capture-level privacy gate)
    s = sub.add_parser("activity-add")
    s.add_argument("--db", default=None,
                   help="Activity DB path (default: $CUB_ACTIVITY_DB or ~/.cub/activity.db)")
    s.add_argument("--event-type", required=True, dest="event_type")
    s.add_argument("--project", default=None)
    s.add_argument("--session-id", default=None, dest="session_id")
    s.add_argument("--task-type", default=None, dest="task_type")
    s.add_argument("--content", default=None)
    s.add_argument("--summary", default=None)
    s.add_argument("--outcome", default=None)
    s.add_argument("--duration-s", type=float, default=None, dest="duration_s")
    s.add_argument("--meta", default=None,
                   help="JSON dict of extra metadata")
    s.add_argument("--id", default=None,
                   help="Event ID (default: auto UUID)")
    s.add_argument("--ts", type=float, default=None,
                   help="Timestamp (default: now)")

    # activity-list (home-level; read-only)
    s = sub.add_parser("activity-list")
    s.add_argument("--db", default=None,
                   help="Activity DB path (default: $CUB_ACTIVITY_DB or ~/.cub/activity.db)")
    s.add_argument("--event-type", default=None, dest="event_type")
    s.add_argument("--project", default=None)
    s.add_argument("--since", type=float, default=None)
    s.add_argument("--limit", type=int, default=None)

    # activity-config (get/set capture_level)
    s = sub.add_parser("activity-config")
    s.add_argument("--db", default=None,
                   help="Activity DB path (default: $CUB_ACTIVITY_DB or ~/.cub/activity.db)")
    s.add_argument("--set", default=None, dest="set_level",
                   help="Set capture level: off|metadata|rich")

    # patterns (O3 — learn workflow patterns from activity log)
    s = sub.add_parser("patterns")
    s.add_argument("--db", default=None,
                   help="Activity DB path (default: $CUB_ACTIVITY_DB or ~/.cub/activity.db)")
    s.add_argument("--since", type=float, default=None,
                   help="Only use events with ts > SINCE (Unix timestamp)")
    s.add_argument("--min-support", type=int, default=3, dest="min_support",
                   help="Minimum observation count to emit a pattern (default: 3)")
    s.add_argument("--no-persist", action="store_true", default=False, dest="no_persist",
                   help="Compute patterns but do not write to learned_patterns table")

    # review-capture (home-level; idempotent provisional self-grade queue)
    s = sub.add_parser("review-capture")
    s.add_argument("--task-context", required=True, dest="task_context",
                   help="The task/goal description")
    s.add_argument("--artifact", required=True,
                   help="The artifact or faithful summary/path")
    s.add_argument("--reviewer-state", required=True, dest="reviewer_state",
                   help="Reviewer verdict (done/improving/stuck/pass/fail)")
    s.add_argument("--reviewer-confidence", required=True, dest="reviewer_confidence",
                   type=float, help="Reviewer confidence 0.0-1.0")
    s.add_argument("--est-marginal-gain", default=None, dest="est_marginal_gain",
                   type=float, help="Estimated marginal gain 0.0-1.0 (optional)")
    s.add_argument("--id", default=None,
                   help="Row ID override (default: sha256 content hash of task_context+artifact)")
    s.add_argument("--db", default=None,
                   help="Review DB path (default: $CUB_REVIEW_DB or ~/.cub/review.db)")
    # C1: machine per-axis proposals (optional; from axis_verdicts in reviewer JSON output)
    # Stored in axis_proposals column (v44) — DISTINCT from axis_grades (human backing).
    # INTEGRITY: these are MACHINE proposals; they are NEVER gold. Only review-grade
    # --axis-grades (human backing) creates human-axis gold. axis_proposals is informational.
    s.add_argument("--axis-verdicts", default=None, dest="axis_verdicts",
                   help=(
                       "JSON object of machine per-axis proposals from the reviewer's "
                       "axis_verdicts output field. "
                       "Each axis: {verdict: pass|fail|na, confidence: float}. "
                       "Stored in axis_proposals (v44) — NOT gold. "
                       "Human backing (review-grade --axis-grades) is the only path to "
                       "human-axis gold. Omit if the reviewer did not emit axis_verdicts."
                   ))

    # review-next (pull top-N pending_audit rows ranked by audit-priority)
    s = sub.add_parser("review-next")
    s.add_argument("--limit", type=int, default=10,
                   help="Number of items to return (default: 10)")
    s.add_argument("--db", default=None,
                   help="Review DB path (default: $CUB_REVIEW_DB or ~/.cub/review.db)")
    # G3: prefer-gradeable — reorder queue so grade-human-axes + your-correctness-call
    # items come before verify-first/abstain-ok items.  audit-priority/info-gain is the
    # within-group tiebreak.  Default ON for /cub-review fast loop; --no-prefer-gradeable
    # restores pure audit-priority order (backward-compat).
    s.add_argument("--prefer-gradeable", action="store_true", default=True,
                   dest="prefer_gradeable",
                   help=(
                       "Reorder queue: grade-human-axes + your-correctness-call items "
                       "before verify-first/abstain-ok items (default: on). "
                       "Audit-priority/info-gain is the within-group tiebreak."
                   ))
    s.add_argument("--no-prefer-gradeable", action="store_false", dest="prefer_gradeable",
                   help="Disable prefer-gradeable reordering — pure audit-priority order (backward-compat).")

    # review-status (G3: coverage readout — how many items the user can gold right now)
    s = sub.add_parser("review-status")
    s.add_argument("--db", default=None,
                   help="Review DB path (default: $CUB_REVIEW_DB or ~/.cub/review.db)")

    # review-grade (human gold-promotion path; ONLY this command creates gold)
    s = sub.add_parser("review-grade")
    s.add_argument("--id", required=True,
                   help="Row ID to grade")
    s.add_argument("--verdict", required=True, choices=["pass", "fail", "abstain"],
                   help="Human verdict: pass | fail | abstain")
    s.add_argument("--competence", default="backed", choices=["backed", "unsure"],
                   help="Human competence: backed (default) | unsure")
    s.add_argument("--db", default=None,
                   help="Review DB path (default: $CUB_REVIEW_DB or ~/.cub/review.db)")
    # G2: decomposed grade — correctness disposition (integrity model)
    # backed-pass/backed-fail → correctness gold (held_out=1); machine-verified/unsure/abstain → NOT gold.
    # When not supplied, falls back to the legacy verdict+competence rule (backward-compat).
    s.add_argument("--correctness-disposition", default=None,
                   dest="correctness_disposition",
                   choices=["backed-pass", "backed-fail", "machine-verified", "unsure", "abstain"],
                   help=(
                       "Correctness disposition: backed-pass|backed-fail → correctness gold (held_out=1). "
                       "machine-verified|unsure|abstain → NOT correctness gold. "
                       "machine-verified means 'I rely on the machine verification, NOT certifying myself' "
                       "— therefore it is NEVER correctness gold. "
                       "Omit to use the legacy verdict+competence rule."
                   ))
    # G2: per human-axis grades as JSON string
    # e.g. '{"relevance":{"verdict":"pass","backed":true},"style":{"verdict":"pass","backed":false}}'
    s.add_argument("--axis-grades", default=None, dest="axis_grades",
                   help=(
                       "JSON object of per-axis grades for human-judgeable axes "
                       "(relevance/addressed_ask/obvious_errors/style/completeness). "
                       "Each axis: {verdict: pass|fail, backed: bool}. "
                       "Human-axis backing creates a NEW human-axis gold slice "
                       "that does NOT feed the correctness finetune gate."
                   ))
    # H4: provenance mode for review-grade — graded (default) or adjudicated (verify-loop path)
    # adjudicated writes provenance=adjudicated, held_out=1 (the migrated cub-verify-loop path)
    s.add_argument("--provenance", default="graded", choices=["graded", "adjudicated"],
                   dest="review_grade_provenance",
                   help=(
                       "Provenance mode: graded (default, normal review session) | "
                       "adjudicated (verify-loop divergence adjudication, writes provenance=adjudicated). "
                       "Both modes write graded_by=human, held_out=1 for backed verdicts. "
                       "adjudicated requires an explicit --id of an existing row."
                   ))
    # H4/sampled_by: How this example was surfaced for grading (active|ramp|null).
    # Overrides the sampled_by on the existing row. Used in R4 (audit-priority surfaced → active,
    # ramp path → ramp). Metadata only — does NOT affect held_out or gold eligibility.
    s.add_argument("--sampled-by", default=None, dest="review_grade_sampled_by",
                   help="How this example was selected for grading (active|ramp|null). "
                        "Overrides the sampled_by on the existing row. Metadata only.")

    # review-db-path (trivial — prints the resolved review DB path)
    sub.add_parser("review-db-path")

    # maintain (autonomous cadence: bandit refit + calibrator; GUARDRAILS: no train-reward, no gold write)
    s = sub.add_parser("maintain")
    s.add_argument("--db", default=None,
                   help="Review DB path (default: $CUB_REVIEW_DB or ~/.cub/review.db)")
    s.add_argument("--min-new", type=int, default=5, dest="min_new",
                   help="Minimum new backfilled outcomes before policy refit (default: 5)")

    # oracle-verify (pure-local, deterministic — tamper-detect: compare frozen oracle hashes
    # to current worker worktree. Returns JSON {tampered, changed_paths, missing_paths, n_oracle}).
    # If the job has no frozen oracle (old jobs / no test_files) → tampered:false, n_oracle:0.
    s = sub.add_parser("oracle-verify")
    s.add_argument("--worktree", required=True,
                   help="Path to the worker's worktree (where current oracle file versions live)")
    s.add_argument("--job", required=True, dest="job_id",
                   help="Job ID (used to load frozen oracle_paths + oracle_checksums from DB)")
    s.add_argument("--db", default=None,
                   help="DB path (default: $CUB_STATE_DB or .cub/state.db)")
    s.add_argument("--check-command", default=None, dest="check_command",
                   help="The check command actually run (or about to be run). If provided and its "
                        "sha256 does not match the frozen check_command_hash, check_command_substituted "
                        "is set true in the output (tampered=true). Omit to skip substitution detection.")

    args = ap.parse_args(argv)

    if args.cmd == "commit":
        # Plain-mode: look up job, if plain=1 this is a no-op.
        _job_id = getattr(args, "job_id", None)
        _db_path = getattr(args, "db", None)
        if _job_id and _db_path:
            _store = Store(_db_path)
            _job = _store.get_job(_job_id)
            if _job and _job.get("plain"):
                _p({"sha": None, "ok": True, "plain": True})
                return 0
        sha = commit_all(args.worktree, args.message)
        _p({"sha": sha})
        return 0

    if args.cmd == "diff":
        # Plain-mode: look up job, if plain=1 compute plain_diff from stored snapshot.
        _job_id = getattr(args, "job_id", None)
        _db_path = getattr(args, "db", None)
        if _job_id and _db_path:
            _store = Store(_db_path)
            _job = _store.get_job(_job_id)
            if _job and _job.get("plain"):
                _snap = _job.get("snapshot") or {}
                text = plain_diff(args.worktree, _snap)
                _p({"diff": text})
                return 0
        if not args.base:
            _p({"error": "--base is required for git-mode diff"})
            return 1
        text = get_diff(args.worktree, args.base)
        _p({"diff": text})
        return 0

    if args.cmd == "check":
        passed, output = _run_check(args.worktree, args.check_command)
        _p({"passed": passed, "output": output})
        return 0

    if args.cmd == "order-tasks":
        raw = json.loads(args.tasks_json)
        tasks = [TaskSpec(id=d["id"], title=d.get("title", d["id"]), goal=d["goal"],
                          constraints=list(d.get("constraints", [])),
                          depends_on=list(d.get("depends_on", []))) for d in raw]
        ordered = order_tasks(tasks)
        _p({"ordered": [t.id for t in ordered]})
        return 0

    if args.cmd == "baseline-guard":
        d = json.loads(args.check_json)
        cp = CheckPlan(check_command=d["check_command"], test_files=dict(d.get("test_files", {})))
        fails = baseline_fails(cp, args.target)
        _p({"fails": fails})
        return 0

    if args.cmd == "materialize":
        files = json.loads(args.files_json)
        _materialize(args.target, files)
        # Oracle freeze: if --db and --job-id supplied, persist sha256 checksums on the job.
        # This stores the FROZEN ground truth so oracle-verify can detect tampering later.
        _mat_job_id = getattr(args, "materialize_job_id", None)
        _mat_db = getattr(args, "db", None)
        if _mat_job_id and _mat_db and files:
            _mat_store = Store(_mat_db)
            _mat_paths = sorted(files.keys())
            _mat_checksums = _oracle_checksums(files)
            _mat_store.set_oracle(_mat_job_id, _mat_paths, _mat_checksums)
        _p({"ok": True})
        return 0

    if args.cmd == "advance-target":
        target = args.target
        branch = args.branch
        into_branch = getattr(args, "into_branch", None)
        human_approved = getattr(args, "human_approved", False)

        # ── Hard integrity gate ───────────────────────────────────────────────
        # Gate scope: protect the GRADER / ORACLE / INTEGRITY paths, not all
        # unknown code.  Any diff that touches a grader path (cub infra,
        # tests/, golden/, fixtures/, *.test.*, *.snap, etc.) requires explicit
        # human sign-off via --human-approved.  Ordinary code on foreign repos
        # (src/foo.js, lib/bar.py — the gradee's code) is NOT a grader path
        # and merges autonomously without --human-approved.
        #
        # This fixes the over-trigger: previously "unknown" paths blocked every
        # foreign-repo merge.  Now only grader/oracle paths block.
        #
        # The autonomous loop MUST NOT pass --human-approved itself; that flag
        # is a human-only action.
        _gate_base = into_branch if into_branch else "HEAD"
        _diff_result = subprocess.run(
            ["git", "-C", target, "diff", "--name-only",
             f"{_gate_base}...{branch}"],
            capture_output=True, text=True,
        )
        if _diff_result.returncode != 0:
            # If the three-dot form fails (e.g. into_branch doesn't exist yet
            # in this repo), fall back to a two-dot diff.
            _diff_result = subprocess.run(
                ["git", "-C", target, "diff", "--name-only", _gate_base, branch],
                capture_output=True, text=True,
            )
        if _diff_result.returncode != 0:
            # Both git diff forms failed — we cannot classify the changed files.
            # FAIL CLOSED: never merge an un-classified diff.  Block unless the
            # human has already explicitly approved this branch.
            if not human_approved:
                _p({
                    "merged": False,
                    "blocked": True,
                    "reason": "could not classify changes (failing closed)",
                    "hint": (
                        "git diff failed for both three-dot and two-dot forms. "
                        "Re-run with --human-approved ONLY after a human has "
                        "inspected the diff.  The autonomous loop must NEVER "
                        "pass --human-approved itself."
                    ),
                })
                return 1
            # Human approved even though we couldn't classify — proceed.
        else:
            _changed_files = [f for f in _diff_result.stdout.splitlines() if f.strip()]
            _protected = [f for f in _changed_files if _is_protected_oracle_path(f)]
            if _protected and not human_approved:
                _p({
                    "merged": False,
                    "blocked": True,
                    "reason": "grader/oracle/integrity paths require human review",
                    "review_required_paths": _protected,
                    "hint": (
                        "Re-run with --human-approved ONLY after a human has "
                        "inspected the diff.  The autonomous loop must NEVER "
                        "pass --human-approved itself."
                    ),
                })
                return 1
        # Gate passed (no grader paths touched, or human approved).
        # ─────────────────────────────────────────────────────────────────────

        if into_branch:
            # Branch-only merge: checkout the program branch, merge into it,
            # then restore the previous branch so main/HEAD is untouched.
            # 1. Remember which branch/sha we are on before we do anything.
            prev_ref = subprocess.run(
                ["git", "-C", target, "symbolic-ref", "--short", "HEAD"],
                capture_output=True, text=True,
            )
            if prev_ref.returncode == 0:
                prior_branch = prev_ref.stdout.strip()
            else:
                # Detached HEAD — record the sha so we can restore
                prior_sha = subprocess.run(
                    ["git", "-C", target, "rev-parse", "HEAD"],
                    capture_output=True, text=True,
                ).stdout.strip()
                prior_branch = None

            # 2. Checkout the target (program) branch.
            co = subprocess.run(
                ["git", "-C", target, "checkout", into_branch],
                capture_output=True,
            )
            if co.returncode != 0:
                print(f"WARNING: could not checkout {into_branch} in target", file=sys.stderr)
                _p({"merged": False, "into": into_branch})
                return 0

            # 3. Attempt the merge (ff-only, then fallback commit).
            merged = False
            ff = subprocess.run(
                ["git", "-C", target, "merge", "--ff-only", branch],
                capture_output=True,
            )
            if ff.returncode == 0:
                merged = True
            else:
                fallback = subprocess.run(
                    ["git", "-C", target, "merge", "-m", f"intake merge {branch}", branch],
                    capture_output=True,
                )
                if fallback.returncode == 0:
                    merged = True
                else:
                    # Merge failed (e.g. conflict) — abort to clean up state before restoring.
                    subprocess.run(
                        ["git", "-C", target, "merge", "--abort"],
                        capture_output=True,
                    )

            # 4. Restore prior branch/HEAD regardless of merge outcome.
            if prior_branch is not None:
                subprocess.run(
                    ["git", "-C", target, "checkout", prior_branch],
                    capture_output=True,
                )
            else:
                subprocess.run(
                    ["git", "-C", target, "checkout", prior_sha],
                    capture_output=True,
                )

            if not merged:
                print(f"WARNING: could not merge {branch} into {into_branch}", file=sys.stderr)
            _p({"merged": merged, "into": into_branch})
            return 0

        # Original behavior: merge into current HEAD (no --into).
        ff = subprocess.run(["git", "-C", target, "merge", "--ff-only", branch], capture_output=True)
        if ff.returncode == 0:
            _p({"merged": True})
            return 0
        fallback = subprocess.run(["git", "-C", target, "merge", "-m", f"intake merge {branch}", branch],
                                  capture_output=True)
        if fallback.returncode == 0:
            _p({"merged": True})
            return 0
        print(f"WARNING: could not merge {branch} into target", file=sys.stderr)
        _p({"merged": False})
        return 0

    if args.cmd == "brief-show":
        b = load_brief(args.path)
        _p(b.__dict__)
        return 0

    if args.cmd == "score-tally":
        pairs = json.loads(args.pairs_json)
        n = len(pairs)
        if n == 0:
            _p({"overall": 0.0, "n": 0})
        else:
            hits = sum(1 for r, h in pairs if r == h)
            _p({"overall": hits / n, "n": n})
        return 0

    if args.cmd in ("state-set", "state-plan-add", "state-plan-check", "state-decision-add", "state-get", "state-list"):
        db_path = _resolve_db_path(getattr(args, "db", None))
        store = Store(db_path)

        if args.cmd == "state-set":
            store.set_session_state(
                args.project,
                goal=args.goal,
                current_focus=args.current_focus,
                next_action=args.next_action,
                status=args.status,
            )
            return 0

        if args.cmd == "state-plan-add":
            item_id = store.add_plan_item(args.project, args.item)
            _p({"id": item_id})
            return 0

        if args.cmd == "state-plan-check":
            count = store.check_plan_item(args.project, args.item)
            _p({"updated": count})
            return 0

        if args.cmd == "state-decision-add":
            dec_id = store.add_decision(args.project, args.text)
            _p({"id": dec_id})
            return 0

        if args.cmd == "state-get":
            state = store.get_session_state(args.project)
            if state is None:
                return 0
            plan = store.list_plan(args.project)
            decisions = store.list_decisions(args.project)
            if args.format == "json":
                result = dict(state)
                result["plan"] = [dict(p) for p in plan]
                result["decisions"] = [dict(d) for d in decisions]
                print(json.dumps(result))
            else:
                import time as _time
                updated = state.get("updated_at")
                if updated:
                    ago_secs = int(_time.time() - updated)
                    if ago_secs < 60:
                        ago = f"{ago_secs}s ago"
                    elif ago_secs < 3600:
                        ago = f"{ago_secs // 60}m ago"
                    else:
                        ago = f"{ago_secs // 3600}h ago"
                else:
                    ago = "unknown"
                lines = [f"=== CUB session state: {args.project} (updated {ago}) ==="]
                if state.get("goal"):
                    lines.append(f"GOAL: {state['goal']}")
                if plan:
                    lines.append("PLAN:")
                    for p in plan:
                        mark = "x" if p["done"] else " "
                        lines.append(f"  [{mark}] {p['item']}")
                if decisions:
                    lines.append("DECISIONS:")
                    for d in decisions:
                        lines.append(f"  - {d['text']}")
                if state.get("current_focus"):
                    lines.append(f"CURRENT FOCUS: {state['current_focus']}")
                if state.get("next_action"):
                    lines.append(f"NEXT ACTION: {state['next_action']}")
                print("\n".join(lines))
            return 0

        if args.cmd == "state-list":
            projects = store.list_active_projects()
            for p in projects:
                print(p)
            return 0

    if args.cmd == "doctor":
        db_path = _resolve_db_path(getattr(args, "db", None))
        report = _doctor_report(db_path)

        all_ok = report["ok"]

        if getattr(args, "doctor_json", False):
            print(json.dumps(report))
        else:
            # Human-readable output
            for mod, absent in report["retired_modules"].items():
                status = "absent (ok)" if absent else "PRESENT (bad)"
                print("  " + mod + ": " + status)
            py_ok_str = "" if report["python_ok"] else " (REQUIRED: upgrade to 3.11+)"
            print("  python: " + report["python_version"] + py_ok_str)
            print("  cub on PATH: " + str(report["cub_on_path"]))
            print(
                "  git available: " + str(report["git_available"])
                + " (optional - only needed for coding/git-mode)"
            )
            print("  db path: " + db_path)
            print("  db writable: " + str(report["db_writable"]))
            if report["db_is_shared_fallback"]:
                print(
                    "  WARNING: using shared fallback DB (~/.cub/state.db). "
                    "On shared machines set export CUB_STATE_DB=<your own path>."
                )
            # Readiness verdict — non-coder-legible one-liner
            if all_ok:
                print("READY ✓")
            else:
                top_issue = report["issues"][0] if report["issues"] else "unknown issue"
                print("NOT READY: " + top_issue)

        if not all_ok:
            return 1
        return 0
    if args.cmd == "dashboard":
        # The web stack is an optional extra (see pyproject). Both imports must be guarded — uvicorn is
        # imported first, so guarding only create_app still raised a raw ModuleNotFoundError naming a
        # package the user never asked for.
        try:
            uvicorn = __import__("uvicorn")
            from .dashboard.app import create_app
        except ImportError:
            print("`cub dashboard` needs its optional web dependencies, which the base install "
                  "deliberately omits:\n"
                  "    python3 -m pip install --user 'overseer[dashboard]'\n"
                  "Every other cub command works without them.", file=sys.stderr)
            return 1
        uvicorn.run(create_app(args.db), host="127.0.0.1", port=args.port)
        return 0

    if args.cmd == "classify-changes":
        # Resolve the file list
        if args.files is not None:
            file_list = json.loads(args.files)
        elif args.target and args.branch and args.base:
            # Git-range form: derive changed files via git diff
            diff_result = subprocess.run(
                ["git", "-C", args.target, "diff", "--name-only", args.base, args.branch],
                capture_output=True, text=True,
            )
            if diff_result.returncode != 0:
                sys.stderr.write(f"git diff failed: {diff_result.stderr}\n")
                return 1
            file_list = [f for f in diff_result.stdout.splitlines() if f.strip()]
        else:
            sys.stderr.write("classify-changes: provide --files '<json>' or --target/--branch/--base\n")
            return 1

        # Use module-level classifier (also used by advance-target hard gate).
        result = _classify_paths(file_list)
        _p(result)
        return 0

    if args.cmd == "eval-score":
        raw = args.predictions
        # Support @path to a JSON file
        if raw.startswith("@"):
            import pathlib as _pl
            raw = _pl.Path(raw[1:]).read_text()
        preds = json.loads(raw)
        n = len(preds)
        if n == 0:
            _p({"agreement": 0.0, "ece": 0.0, "brier": 0.0, "n": 0})
            return 0
        correct_flags = [
            1 if p["verdict"] == p["truth"] else 0
            for p in preds
        ]
        agreement = sum(correct_flags) / n
        brier_pairs = [(p["confidence"], correct_flags[i]) for i, p in enumerate(preds)]
        ece_pairs = [(p["confidence"], correct_flags[i]) for i, p in enumerate(preds)]
        _p({
            "agreement": agreement,
            "ece": _ece(ece_pairs),
            "brier": _brier(brier_pairs),
            "n": n,
        })
        return 0

    if args.cmd == "embed":
        from .embed import ml_available as _ml_available, embed as _embed, EMBED_MODEL as _EMBED_MODEL
        available = _ml_available()
        if not available:
            _p({
                "available": False,
                "message": (
                    "ML deps not installed. Run: pip install 'overseer[ml]' "
                    "to enable local embeddings."
                ),
                "dim": None,
                "vector": None,
            })
            return 0
        vectors = _embed([args.text])
        if vectors is None:
            _p({
                "available": False,
                "message": "Embedding failed unexpectedly.",
                "dim": None,
                "vector": None,
            })
            return 0
        vec = vectors[0]
        _p({
            "available": True,
            "model": _EMBED_MODEL,
            "dim": len(vec),
            "vector": vec,
        })
        return 0

    if args.cmd in ("activity-add", "activity-list", "activity-config", "patterns"):
        import uuid as _uuid
        import time as _time
        activity_db_path = _resolve_activity_db(getattr(args, "db", None))
        act_store = Store(activity_db_path)

        if args.cmd == "activity-config":
            if args.set_level is not None:
                if args.set_level not in ("off", "metadata", "rich"):
                    sys.stderr.write(
                        json.dumps({"error": f"capture_level must be off|metadata|rich, got: {args.set_level!r}"}) + "\n"
                    )
                    return 1
                act_store.set_capture_level(args.set_level)
            _p({"capture_level": act_store.get_capture_level()})
            return 0

        if args.cmd == "activity-list":
            rows = act_store.list_activity_events(
                event_type=args.event_type,
                project=args.project,
                since=args.since,
                limit=args.limit,
            )
            _p(rows)
            return 0

        if args.cmd == "activity-add":
            level = act_store.get_capture_level()

            # off: store nothing
            if level == "off":
                _p({"captured": False, "reason": "capture off", "level": "off"})
                return 0

            # Resolve id and ts
            event_id = getattr(args, "id", None) or str(_uuid.uuid4())
            event_ts = getattr(args, "ts", None) or _time.time()

            # metadata: store event but strip content and summary
            if level == "metadata":
                act_store.add_activity_event(
                    id=event_id,
                    ts=event_ts,
                    project=args.project,
                    session_id=args.session_id,
                    event_type=args.event_type,
                    task_type=args.task_type,
                    content=None,
                    summary=None,
                    outcome=args.outcome,
                    duration_s=args.duration_s,
                    meta=json.loads(args.meta) if args.meta else None,
                )
                _p({"captured": True, "id": event_id, "level": "metadata"})
                return 0

            # rich: store with _redact applied to content and summary
            redacted_content = _redact(args.content) if args.content else None
            redacted_summary = _redact(args.summary) if args.summary else None
            act_store.add_activity_event(
                id=event_id,
                ts=event_ts,
                project=args.project,
                session_id=args.session_id,
                event_type=args.event_type,
                task_type=args.task_type,
                content=redacted_content,
                summary=redacted_summary,
                outcome=args.outcome,
                duration_s=args.duration_s,
                meta=json.loads(args.meta) if args.meta else None,
            )
            _p({"captured": True, "id": event_id, "level": "rich"})
            return 0

        if args.cmd == "patterns":
            from .patterns import compute_patterns, persist_patterns
            events = act_store.list_activity_events(since=args.since)
            result = compute_patterns(events, min_support=args.min_support)
            if not args.no_persist:
                persist_patterns(act_store, result)
            _p(result)
            return 0

    if args.cmd == "review-capture":
        import hashlib as _hashlib
        # Resolve db: --db > $CUB_REVIEW_DB > ~/.cub/review.db
        _rc_db = _resolve_review_db(getattr(args, "db", None))
        _rc_store = Store(_rc_db)
        # Compute id: content hash if not overridden
        if args.id:
            _rc_id = args.id
        else:
            _rc_raw = (args.task_context + "\0" + args.artifact).encode()
            _rc_id = _hashlib.sha256(_rc_raw).hexdigest()[:16]
        # Idempotency: check if row already exists
        _rc_existing = _rc_store.list_dataset_examples()
        _rc_ids = {e["id"] for e in _rc_existing}
        if _rc_id in _rc_ids:
            _p({"captured": False, "reason": "already queued",
                "id": _rc_id, "db": _rc_db, "audit_status": "pending_audit"})
            return 0
        # C1: parse optional --axis-verdicts (machine per-axis proposals)
        # INTEGRITY: these are MACHINE proposals — stored in axis_proposals, NEVER gold.
        # Only review-grade --axis-grades (human backing) creates human-axis gold.
        _rc_axis_proposals = None
        _rc_axis_verdicts_raw = getattr(args, "axis_verdicts", None)
        if _rc_axis_verdicts_raw:
            try:
                _rc_axis_proposals = json.loads(_rc_axis_verdicts_raw)
            except (json.JSONDecodeError, ValueError) as _e:
                import sys as _sys
                _sys.stderr.write(json.dumps({"error": f"invalid --axis-verdicts JSON: {_e}"}) + "\n")
                return 1
        # GUARDRAIL: always a self-grade — graded_by=reviewer, human_label="", held_out=0
        _rc_store.add_dataset_example(
            id=_rc_id,
            task_context=args.task_context,
            artifact=args.artifact,
            reviewer_state=args.reviewer_state,
            reviewer_confidence=float(args.reviewer_confidence),
            human_label="",
            quality=None,
            source="real_run",
            held_out=0,
            est_marginal_gain=args.est_marginal_gain,
            graded_by="reviewer",
            audit_status="pending_audit",
            human_confidence=None,
            human_competence="backed",
            sampled_by=None,
            provenance=None,
            crosscheck_item=None,
            axis_proposals=_rc_axis_proposals,
        )
        _p({"captured": True, "id": _rc_id, "db": _rc_db, "audit_status": "pending_audit"})
        return 0

    if args.cmd == "review-next":
        _rn_db = _resolve_review_db(getattr(args, "db", None))
        _rn_store = Store(_rn_db)
        _rn_limit = args.limit
        # G3: --prefer-gradeable (default True) — reorder queue so grade-human-axes
        # + your-correctness-call items come before verify-first/abstain-ok items.
        # --no-prefer-gradeable restores pure audit-priority order (backward-compat).
        _rn_prefer_gradeable = getattr(args, "prefer_gradeable", True)

        # Replicate audit-priority ranking logic (info-gain first) — no fork.
        candidates = _rn_store.list_dataset_examples(audit_status="pending_audit")
        candidates = [e for e in candidates if e.get("graded_by") != "human"]

        # Disagreement lookup (same as audit-priority)
        disagreements = _rn_store.list_crosscheck(disagreements_only=True)
        disagreement_keys: set[tuple] = set()
        for _row in disagreements:
            _tc = _row.get("task_context")
            _art = _row.get("artifact")
            if _tc is not None and _art is not None:
                disagreement_keys.add((_tc, _art))

        # Score and sort — pure audit-priority (info-gain) order first
        scored = []
        for _ex in candidates:
            _tc = _ex.get("task_context")
            _art = _ex.get("artifact")
            _has_dis = (_tc, _art) in disagreement_keys if (_tc is not None and _art is not None) else False
            _score = _info_gain(_ex, _has_dis)
            scored.append((_score, _ex))
        scored.sort(key=lambda r: (-r[0], r[1].get("id") or ""))

        # Load confidence calibrator once (identity if unfitted)
        _rn_cal = _rn_store.get_confidence_calibration()

        # C2: per-axis reliability — computed once, surfaced as hint on each card.
        # Threshold: n_with_proposal >= 3 before showing agreement (graceful degradation).
        # INTEGRITY: informational only — does NOT gate gold or auto-grade.
        _RN_RELIABILITY_MIN_N = 3
        _rn_paa = _rn_store.per_axis_agreement()
        _rn_reliability: dict[str, dict | None] = {}
        for _rn_ax, _rn_axd in _rn_paa["per_axis"].items():
            _rn_n = _rn_axd.get("n_with_proposal", 0)
            _rn_agr = _rn_axd.get("agreement")
            if _rn_n >= _RN_RELIABILITY_MIN_N and _rn_agr is not None:
                _rn_reliability[_rn_ax] = {
                    "agreement": _rn_agr,
                    "n": _rn_n,
                    "reliable": _rn_agr >= 0.85,
                }
            else:
                _rn_reliability[_rn_ax] = None

        _ARTIFACT_CAP = 1500
        cards = []
        for _score, _ex in scored:
            _artifact_raw = _ex.get("artifact") or ""
            _artifact_out = _artifact_raw[:_ARTIFACT_CAP] if len(_artifact_raw) > _ARTIFACT_CAP else _artifact_raw

            # --- calibrated_confidence ---
            _raw_conf = _ex.get("reviewer_confidence")
            if _raw_conf is not None:
                _cal_conf = (
                    _apply_calibration(_rn_cal["method"], _rn_cal["params"], _raw_conf)
                    if _rn_cal is not None
                    else float(_raw_conf)
                )
            else:
                _cal_conf = None

            # --- reasoning: surface what IS available on the row ---
            # applied_principles and revision_instructions are not stored on
            # dataset_examples (they live on the iterations table at review time);
            # surface the state/confidence/gain signals that ARE present and note
            # the gap so consumers know WHY is partial.
            _reasoning: dict | None = None
            _rev_state = _ex.get("reviewer_state")
            _rev_conf = _ex.get("reviewer_confidence")
            _emg = _ex.get("est_marginal_gain")
            if any(v is not None for v in [_rev_state, _rev_conf, _emg]):
                _reasoning = {
                    "reviewer_state": _rev_state,
                    "reviewer_confidence": _rev_conf,
                    "est_marginal_gain": _emg,
                    # applied_principles and revision_instructions are not stored
                    # on dataset_examples rows — only on iterations. They cannot
                    # be surfaced here without a join; note the gap explicitly.
                    "applied_principles": None,
                    "revision_instructions": None,
                    "_gap": (
                        "applied_principles and revision_instructions are not "
                        "stored on dataset_examples; only reviewer_state, "
                        "reviewer_confidence, and est_marginal_gain are available."
                    ),
                }

            # --- verification: independence stats from crosscheck_round ---
            # machine_anchored_n and correctness_machine_verified are derived
            # exclusively from independence_stats(), which counts distinct
            # MACHINE-ANCHORED METHODS via the canonical allowlist
            # (sensitivity-sweep / independent-rederivation / real-data).
            # This is consistent with the trust/weight/convergence system —
            # a round flagged machine_anchored=1 in the column but whose method
            # is not in the canonical allowlist does NOT count. "Machine-verified"
            # means the same thing everywhere.
            _crosscheck_item = _ex.get("crosscheck_item")
            _verification: dict | None = None
            if _crosscheck_item:
                try:
                    _vstats = _rn_store.independence_stats(_crosscheck_item)
                    _ind_n = _vstats.get("independent_n")
                    # Use canonical machine_anchored_n from independence_stats
                    # (method-allowlist based, consistent with reward_rows/trust)
                    _man = _vstats.get("machine_anchored_n", 0) or 0
                    _verification = {
                        "independent_n": _ind_n,
                        "machine_anchored_n": _man,
                        "provenance": _ex.get("provenance"),
                        "correctness_machine_verified": bool(_man >= 1),
                    }
                except Exception:
                    _verification = {
                        "independent_n": None,
                        "machine_anchored_n": None,
                        "provenance": _ex.get("provenance"),
                        "correctness_machine_verified": False,
                    }
            else:
                _verification = {
                    "independent_n": None,
                    "machine_anchored_n": None,
                    "provenance": _ex.get("provenance"),
                    "correctness_machine_verified": False,
                }

            # --- G3: recommended_action ---
            # Use the full (uncapped) artifact for the heuristic — the cap is only
            # for display; the routing decision needs the real length.
            _rec_action = _recommend_action(_verification, {
                "artifact": _artifact_raw,
                "crosscheck_item": _crosscheck_item,
            })

            # --- C1: surface machine per-axis proposals from axis_proposals column ---
            # Degrade gracefully: if axis_proposals is null (old rows, or reviewer did
            # not emit axis_verdicts), axis_proposals_card is None (no pre-fill shown).
            # INTEGRITY: axis_proposals are MACHINE proposals — NEVER auto-gold.
            # Only review-grade --axis-grades (human backing) creates human-axis gold.
            _raw_axis_proposals = _ex.get("axis_proposals")
            _axis_proposals_card: dict | None = None
            if _raw_axis_proposals:
                # For each axis in the raw proposals, add applicable=true/false
                # and calibrate confidence (use overall calibrator if no per-axis calibrator).
                _ALL_AXES = (
                    "relevance", "addressed_ask", "obvious_errors",
                    "style", "completeness", "correctness",
                )
                _ap_out: dict = {}
                for _ax in _ALL_AXES:
                    _ap_entry = _raw_axis_proposals.get(_ax)
                    if _ap_entry is None:
                        _ap_out[_ax] = {
                            "proposed_verdict": None,
                            "confidence": None,
                            "applicable": False,
                        }
                    else:
                        _ap_v = _ap_entry.get("verdict")
                        _ap_conf_raw = _ap_entry.get("confidence")
                        # na verdict → not applicable
                        _ap_applicable = (_ap_v != "na" and _ap_v is not None)
                        # Calibrate using the overall calibrator (best available)
                        _ap_conf_cal = (
                            _apply_calibration(
                                _rn_cal["method"], _rn_cal["params"], _ap_conf_raw
                            )
                            if (_rn_cal is not None and _ap_conf_raw is not None)
                            else _ap_conf_raw
                        )
                        _ap_out[_ax] = {
                            "proposed_verdict": _ap_v,
                            "confidence": _ap_conf_cal,
                            "applicable": _ap_applicable,
                        }
                _axis_proposals_card = _ap_out

            cards.append({
                # --- backward-compat fields (unchanged) ---
                "id": _ex.get("id"),
                "task_context": _ex.get("task_context"),
                "artifact": _artifact_out,
                "reviewer_state": _ex.get("reviewer_state"),
                "reviewer_confidence": _raw_conf,
                "est_marginal_gain": _ex.get("est_marginal_gain"),
                "suggested_verdict": _ex.get("reviewer_state"),
                # --- enriched confirm-mode fields ---
                "proposed_verdict": _ex.get("reviewer_state"),
                "raw_confidence": _raw_conf,
                "calibrated_confidence": _cal_conf,
                "reasoning": _reasoning,
                "verification": _verification,
                # --- G3: routing ---
                "recommended_action": _rec_action,
                # --- C1: machine per-axis proposals (pre-fill for /cub-review confirm loop) ---
                # None when no proposals stored (old rows or reviewer did not emit axis_verdicts).
                # INTEGRITY: proposals are NEVER gold — only human backing (review-grade
                # --axis-grades) creates human-axis gold.
                "axis_proposals": _axis_proposals_card,
                # --- C2: per-axis reliability hint (informational) ---
                # Per-axis agreement between machine proposals and human backing.
                # null per axis when n_with_proposal < threshold (graceful degradation).
                # Does NOT gate gold or auto-grade — purely informational hint for the user.
                "per_axis_reliability": _rn_reliability,
            })

        # G3: --prefer-gradeable reordering (default ON).
        # Within each group, audit-priority/info-gain order is preserved from the
        # scored sort above (stable secondary key).  No items are dropped.
        if _rn_prefer_gradeable:
            cards.sort(key=lambda c: (
                _ACTION_GROUP.get(c.get("recommended_action"), 99),
                # Secondary: preserve info-gain order within group by using index
                # (cards already sorted by info-gain descending — we just stable-sort
                # on group ordinal, preserving relative order within each group).
            ))

        # Apply limit AFTER prefer-gradeable reorder so caller gets the right slice
        if _rn_limit is not None:
            cards = cards[:_rn_limit]

        _p({"cards": cards, "progress": _review_progress(_rn_store)})
        return 0

    if args.cmd == "review-status":
        # G3: coverage readout — surface verification coverage for the pending queue
        # so the user sees how many items they can turn into gold right now.
        _rs_db = _resolve_review_db(getattr(args, "db", None))
        _rs_store = Store(_rs_db)

        # Pull all pending_audit rows (no limit — full queue scan for readout)
        _rs_candidates = _rs_store.list_dataset_examples(audit_status="pending_audit")
        _rs_candidates = [e for e in _rs_candidates if e.get("graded_by") != "human"]

        # Build lightweight cards just for coverage counting (no calibrator needed)
        _rs_cards: list[dict] = []
        for _rs_ex in _rs_candidates:
            _rs_crosscheck_item = _rs_ex.get("crosscheck_item")
            _rs_verification: dict = {
                "independent_n": None,
                "machine_anchored_n": None,
                "provenance": _rs_ex.get("provenance"),
                "correctness_machine_verified": False,
            }
            if _rs_crosscheck_item:
                try:
                    _vstats = _rs_store.independence_stats(_rs_crosscheck_item)
                    _man = _vstats.get("machine_anchored_n", 0) or 0
                    _rs_verification = {
                        "independent_n": _vstats.get("independent_n"),
                        "machine_anchored_n": _man,
                        "provenance": _rs_ex.get("provenance"),
                        "correctness_machine_verified": bool(_man >= 1),
                    }
                except Exception:
                    pass

            _rs_rec = _recommend_action(_rs_verification, {
                "artifact": _rs_ex.get("artifact") or "",
                "crosscheck_item": _rs_crosscheck_item,
            })
            _rs_cards.append({"recommended_action": _rs_rec})

        _rs_coverage = _coverage_counts(_rs_cards)
        _rs_pending = len(_rs_candidates)
        _rs_m = _rs_coverage["grade_human_axes"]
        _rs_k = _rs_coverage["your_correctness_call"]
        _rs_j = _rs_coverage["verify_first"]

        _p({
            "pending": _rs_pending,
            "grade_human_axes": _rs_m,    # M: machine-verified correctness; grade human axes
            "your_correctness_call": _rs_k,  # K: user can plausibly judge correctness
            "verify_first": _rs_j,        # J: needs verification first
            "gold_produceable_now": _rs_m + _rs_k,  # M+K: user can produce gold right now
            "note": (
                f"{_rs_m + _rs_k} item(s) ready to grade now "
                f"({_rs_m} machine-verified + {_rs_k} your-call); "
                f"{_rs_j} need cub-verify-loop first."
            ),
        })
        return 0

    if args.cmd == "review-grade":
        _rg_db = _resolve_review_db(getattr(args, "db", None))
        _rg_store = Store(_rg_db)
        _rg_id = args.id
        _rg_verdict = args.verdict
        _rg_competence = args.competence
        # H4: provenance mode (graded | adjudicated) — adjudicated is the migrated verify-loop path
        _rg_mode_provenance = getattr(args, "review_grade_provenance", "graded") or "graded"

        # Validate verdict (argparse already validates choices, but be defensive)
        if _rg_verdict not in ("pass", "fail", "abstain"):
            import sys as _sys
            _sys.stderr.write(json.dumps({"error": f"invalid verdict: {_rg_verdict!r}; must be pass|fail|abstain"}) + "\n")
            return 1

        # Locate the existing row
        _rg_all = _rg_store.list_dataset_examples()
        _rg_row = next((e for e in _rg_all if e.get("id") == _rg_id), None)
        if _rg_row is None:
            import sys as _sys
            _sys.stderr.write(json.dumps({"error": f"review row not found: {_rg_id!r}"}) + "\n")
            return 1

        # --- G2: Parse decomposed grade inputs ---
        _rg_correctness_disp = getattr(args, "correctness_disposition", None)
        _rg_axis_grades_raw = getattr(args, "axis_grades", None)
        # H4/sampled_by: override sampled_by if provided (audit-priority → active, ramp path → ramp)
        _rg_sampled_by_override = getattr(args, "review_grade_sampled_by", None)
        _rg_sampled_by = _rg_sampled_by_override if _rg_sampled_by_override is not None else _rg_row.get("sampled_by")

        # Parse axis_grades JSON (optional)
        _rg_axis_grades = None
        if _rg_axis_grades_raw:
            try:
                _rg_axis_grades = json.loads(_rg_axis_grades_raw)
            except (json.JSONDecodeError, ValueError) as _e:
                import sys as _sys
                _sys.stderr.write(json.dumps({"error": f"invalid --axis-grades JSON: {_e}"}) + "\n")
                return 1

        # --- INTEGRITY MODEL (THE SACRED CORRECTNESS GATE) ---
        #
        # Correctness gold (held_out=1) ONLY when:
        #   - correctness_disposition is backed-pass or backed-fail (human certified), OR
        #   - correctness_disposition is None and legacy verdict+competence rule qualifies
        #     (pass/fail + backed competence — unchanged from today), OR
        #   - adjudicated (--provenance adjudicated, the migrated verify-loop path)
        #
        # machine-verified / unsure / abstain → correctness is NOT gold (held_out=0)
        # SACRED: machine-verified correctness NEVER becomes correctness gold.
        #
        # Human-axis backing → NEW additive slice (human_axis_backed). Does NOT
        # affect held_out or the correctness finetune gate.
        #
        # H4: _rg_mode_provenance="adjudicated" means this call comes from the
        # verify-loop adjudication path (migrated from label-add --provenance adjudicated).
        # The effective stored provenance for backed gold rows becomes "adjudicated".

        if _rg_correctness_disp is not None:
            # Decomposed grade path
            _correctness_is_gold = _rg_correctness_disp in ("backed-pass", "backed-fail")
            # Map correctness disposition to the stored label/competence
            if _rg_correctness_disp == "backed-pass":
                _rg_label = "pass"
                _rg_competence_stored = "backed"
                _rg_audit_status = "human_confirmed"
                _rg_provenance = _rg_mode_provenance  # "graded" or "adjudicated"
            elif _rg_correctness_disp == "backed-fail":
                _rg_label = "fail"
                _rg_competence_stored = "backed"
                _rg_audit_status = "human_confirmed"
                _rg_provenance = _rg_mode_provenance  # "graded" or "adjudicated"
            elif _rg_correctness_disp == "machine-verified":
                # machine-verified: corroborated provenance, NOT gold, NOT certified
                _rg_label = _rg_verdict if _rg_verdict != "abstain" else ""
                _rg_competence_stored = "unsure"  # human did not certify correctness
                _rg_audit_status = "abstained"
                _rg_provenance = "corroborated"  # machine-anchored, not human-certified
            else:  # unsure / abstain
                _rg_label = _rg_verdict if _rg_verdict != "abstain" else ""
                _rg_competence_stored = _rg_correctness_disp
                _rg_audit_status = "abstained"
                _rg_provenance = None
        else:
            # Legacy path (backward-compat): verdict + competence rule unchanged
            _is_abstain = (_rg_verdict == "abstain" or _rg_competence == "unsure")
            _correctness_is_gold = not _is_abstain
            if _is_abstain:
                _rg_label = _rg_verdict if _rg_verdict != "abstain" else ""
                _rg_competence_stored = "abstain" if _rg_verdict == "abstain" else _rg_competence
                _rg_audit_status = "abstained"
                _rg_provenance = None
            else:
                _rg_label = _rg_verdict
                _rg_competence_stored = "backed"
                _rg_audit_status = "human_confirmed"
                _rg_provenance = _rg_mode_provenance  # "graded" or "adjudicated"

        _rg_store.add_dataset_example(
            id=_rg_id,
            task_context=_rg_row.get("task_context", ""),
            artifact=_rg_row.get("artifact", ""),
            reviewer_state=_rg_row.get("reviewer_state", ""),
            reviewer_confidence=float(_rg_row.get("reviewer_confidence") or 0.5),
            human_label=_rg_label,
            quality=_rg_row.get("quality"),
            source="real_run",
            held_out=1 if _correctness_is_gold else 0,
            est_marginal_gain=_rg_row.get("est_marginal_gain"),
            graded_by="human",
            audit_status=_rg_audit_status,
            human_confidence=None,
            human_competence=_rg_competence_stored,
            sampled_by=_rg_sampled_by,
            provenance=_rg_provenance,
            crosscheck_item=_rg_row.get("crosscheck_item"),
            axis_grades=_rg_axis_grades,
            correctness_disposition=_rg_correctness_disp,
            # Preserve the machine proposals across the grade (informational, NEVER gold)
            axis_proposals=_rg_row.get("axis_proposals"),
        )
        _is_gold = _correctness_is_gold

        # Compute human-axis backing status (for informational output)
        _human_axes_backed = False
        if _rg_axis_grades:
            _HUMAN_AXES = ("relevance", "addressed_ask", "obvious_errors", "style", "completeness")
            _human_axes_backed = any(
                _rg_axis_grades.get(ax, {}).get("backed") for ax in _HUMAN_AXES
            )

        _p({
            "id": _rg_id,
            "graded": True,
            "verdict": _rg_verdict,
            "is_gold": _is_gold,
            "provenance": _rg_provenance,
            "correctness_disposition": _rg_correctness_disp,
            "human_axes_backed": _human_axes_backed,
            "progress": _review_progress(_rg_store),
        })
        return 0

    if args.cmd == "review-db-path":
        print(_resolve_review_db())
        return 0

    if args.cmd == "maintain":
        return _cmd_maintain(args)

    # Learning commands default to the home-level review db; operational commands
    # require an explicit --db pointing to the per-project state.db.
    # When --db is supplied to a learning command, it always wins (backward-compat).
    _LEARNING_CMDS = {
        "label-add", "trust-status", "dataset-list", "dataset-export",
        "audit-priority", "reward-export", "finetune-readiness", "verify-status",
        "calibrate-confidence", "calibrated-confidence",
        "decision-log-add", "decision-outcome", "decision-list",
        "policy-update", "policy-recommend",
        "train-reward", "reward-eval", "reward-promote", "reward-predict",
        # Phase B: crosscheck judgment-table writes route to the review db so
        # crosscheck rows are not stranded in per-project dbs.  All four
        # crosscheck mutation commands (record/list/adjudicate/mark-distilled)
        # must resolve consistently so the list→adjudicate workflow works.
        "crosscheck-record", "crosscheck-list",
        "crosscheck-adjudicate", "crosscheck-mark-distilled",
    }
    if args.cmd in _LEARNING_CMDS:
        store = Store(_resolve_review_db(getattr(args, "db", None)))
    else:
        store = Store(args.db)

    if args.cmd == "metrics":
        import statistics as _stats

        # Learning fields (agreement, n_gold, calibration, etc.) come from the
        # review db resolved via _resolve_review_db: explicit --db wins, else
        # $CUB_REVIEW_DB, else ~/.cub/review.db.  This is the SAME resolution
        # rule used by the 19 learning commands, eliminating the residual
        # split-brain where metrics read agreement from the per-project ops db
        # while finetune-readiness read from the home-level review db.
        # Backward-compat: when --db is passed, _resolve_review_db returns that
        # same path, so existing tests that seed learning data in the ops db
        # (and pass --db <tmp>) continue to work unchanged.
        _metrics_review_store = Store(_resolve_review_db(getattr(args, "db", None)))

        # _lst = learning store (always the review store now)
        _lst = _metrics_review_store

        # Shared scalars (via helper — keeps metrics + snapshots in sync)
        snap = _compute_snapshot_metrics(store, review_store=_metrics_review_store)
        auto_agreement = snap["agreement"]
        auto_n_gold = snap["n_gold"]
        audit_rate = snap["audit_rate"]
        cc_precision = snap["critic_precision"]
        cc_value_rate = snap["critic_value_rate"]
        itd_median = snap["median_iters_to_done"]
        memory_count = snap["memory_count"]

        # Jobs
        jobs = store.list_jobs()
        total = len(jobs)
        by_status = {}
        for j in jobs:
            s = j.get("status", "other")
            by_status[s] = by_status.get(s, 0) + 1
        batch_ids = {j["batch_id"] for j in jobs if j.get("batch_id")}
        distinct_batch_ids = len(batch_ids)

        # Iterations to done (passed jobs only) — additional stats beyond median
        passed_jobs = [j for j in jobs if j.get("status") == "passed"]
        iters_counts = []
        last_confs = []
        for j in passed_jobs:
            iters = store.get_iterations(j["job_id"])
            iters_counts.append(len(iters))
            if iters:
                last_confs.append(iters[-1].get("confidence", 1.0))

        if iters_counts:
            itd_mean = _stats.mean(iters_counts)
            itd_max = max(iters_counts)
            itd_n = len(iters_counts)
        else:
            itd_mean = itd_max = itd_n = 0

        # Final confidence (passed jobs)
        fc_mean = _stats.mean(last_confs) if last_confs else None

        # Dataset — from learning store (dataset_examples lives in review db)
        SYNTHETIC_SOURCES = {"contrast_probe", "practice_batch"}
        all_examples = _lst.list_dataset_examples()
        total_examples = len(all_examples)
        held_out_gold = sum(1 for e in all_examples if e.get("held_out") == 1)
        synthetic_count = sum(1 for e in all_examples if e.get("source") in SYNTHETIC_SOURCES)
        source_counts = {}
        for e in all_examples:
            src = e.get("source", "unknown")
            source_counts[src] = source_counts.get(src, 0) + 1

        real_run_examples = [e for e in all_examples if e.get("source") == "real_run"]
        gains = [e["est_marginal_gain"] for e in real_run_examples if e.get("est_marginal_gain") is not None]
        rr_mean_gain = _stats.mean(gains) if gains else None
        rr_reviewer_state_counts = {}
        for e in real_run_examples:
            rs = e.get("reviewer_state", "unknown")
            rr_reviewer_state_counts[rs] = rr_reviewer_state_counts.get(rs, 0) + 1

        # Autonomy / calibration panel — drift and counts beyond the shared scalars
        cal = _lst.get_agreement()
        if cal is not None:
            prev_agr = cal.get("prev_agreement")
            if prev_agr is not None and auto_agreement is not None:
                auto_drift = round(prev_agr - auto_agreement, 10) >= 0.1
            else:
                auto_drift = False
        else:
            auto_drift = False

        AUDIT_STATUS_KEYS = ("self_accepted", "pending_audit", "human_confirmed")
        audit_status_counts = {k: 0 for k in AUDIT_STATUS_KEYS}
        for e in all_examples:
            s = e.get("audit_status")
            if s in audit_status_counts:
                audit_status_counts[s] += 1

        COMPETENCE_KEYS = ("backed", "unsure", "abstain")
        competence_counts = {k: 0 for k in COMPETENCE_KEYS}
        for e in all_examples:
            c = e.get("human_competence")
            if c in competence_counts:
                competence_counts[c] += 1

        # Verification efficacy (catch-rate) for surfacing in autonomy
        _ver_eff = store.verification_efficacy()

        # Critic calibration panel — extended stats beyond precision/value_rate
        crosscheck_rows = _lst.list_crosscheck()
        cc_total = len(crosscheck_rows)
        cc_diverged_rows = [r for r in crosscheck_rows if r.get("agree") == 0]
        cc_diverged = len(cc_diverged_rows)
        cc_adj_rows = [r for r in cc_diverged_rows if r.get("outcome") is not None]
        cc_adjudicated = len(cc_adj_rows)
        cc_pending = cc_diverged - cc_adjudicated
        cc_outcome_counts = {k: 0 for k in _OUTCOME_KEYS}
        for r in cc_adj_rows:
            oc = r.get("outcome")
            if oc in cc_outcome_counts:
                cc_outcome_counts[oc] += 1

        # Recent jobs (last N by created_at desc)
        recent_sorted = sorted(jobs, key=lambda j: j.get("created_at", 0), reverse=True)[:args.limit]
        recent = []
        for j in recent_sorted:
            iters = store.get_iterations(j["job_id"])
            last_conf = iters[-1].get("confidence") if iters else None
            recent.append({
                "job_id": j["job_id"],
                "status": j.get("status"),
                "iters": len(iters),
                "conf": last_conf,
            })

        # C2: per-axis reliability (machine proposal vs human backing agreement)
        # Informational only — does NOT gate anything.
        _paa = _lst.per_axis_agreement()
        _per_axis_reliability = _paa["per_axis"]

        result = {
            "jobs": {
                "total": total,
                "by_status": by_status,
                "distinct_batch_ids": distinct_batch_ids,
            },
            "iterations_to_done": {
                "median": itd_median,
                "mean": itd_mean,
                "max": itd_max,
                "n": itd_n,
            },
            "final_confidence": {
                "mean": fc_mean,
            },
            "dataset": {
                "total": total_examples,
                "held_out_gold": held_out_gold,
                "synthetic": synthetic_count,
                "by_source": source_counts,
                "real_run": {
                    "mean_est_marginal_gain": rr_mean_gain,
                    "reviewer_state_counts": rr_reviewer_state_counts,
                },
            },
            "recent": recent,
            "autonomy": {
                "agreement_on_graded": _lst.agreement_by_provenance("graded"),
                "agreement_on_adjudicated": _lst.agreement_by_provenance("adjudicated"),
                "corroboration": _lst.corroboration_stats(),
                "agreement_note": "graded and adjudicated reported separately; never blended",
                "n_gold": auto_n_gold,
                "audit_rate": audit_rate,
                "audit_status_counts": audit_status_counts,
                "competence_counts": competence_counts,
                "drift": auto_drift,
                "verification_catch_rate": _ver_eff["true_catch_rate"],
                "verification_false_positive_rate": _ver_eff["false_positive_rate"],
            },
            "critic": {
                "total": cc_total,
                "diverged": cc_diverged,
                "adjudicated": cc_adjudicated,
                "pending": cc_pending,
                "outcome_counts": cc_outcome_counts,
                "precision": cc_precision,
                "value_rate": cc_value_rate,
            },
            "memory": {
                "memory_count": memory_count,
            },
            # C2: per-axis reliability — informational; does NOT gate anything.
            "learning": {
                "per_axis_reliability": _per_axis_reliability,
                "note": (
                    "per_axis_reliability: machine axis_proposals vs human backing agreement. "
                    "Informational only — does NOT gate correctness finetune or gold creation."
                ),
            },
        }

        if args.as_json:
            _p(result)
        else:
            # Human-readable text report
            print(f"=== CUB Metrics ===")
            print(f"Jobs: {total} total | " + " | ".join(f"{k}: {v}" for k, v in by_status.items()))
            print(f"Distinct batch_ids: {distinct_batch_ids}")
            itd_median_str = f"{itd_median}" if itd_median is not None else "n/a"
            print(f"Iterations-to-done (passed jobs, n={itd_n}): median={itd_median_str} mean={itd_mean:.1f} max={itd_max}")
            if fc_mean is not None:
                print(f"Final confidence (passed): mean={fc_mean:.3f}")
            print(f"Dataset: {total_examples} total | held-out gold: {held_out_gold} | synthetic: {synthetic_count}")
            for src, cnt in sorted(source_counts.items()):
                print(f"  {src}: {cnt}")
            if rr_mean_gain is not None:
                print(f"  real_run mean_est_marginal_gain: {rr_mean_gain:.4f}")
            if rr_reviewer_state_counts:
                print(f"  real_run reviewer_state: {rr_reviewer_state_counts}")
            print(f"Recent {len(recent)} jobs:")
            for r in recent:
                conf_str = f"{r['conf']:.3f}" if r['conf'] is not None else "n/a"
                print(f"  {r['job_id']}  status={r['status']}  iters={r['iters']}  conf={conf_str}")
            # Autonomy/calibration block
            agr_str = f"{auto_agreement:.4f}" if auto_agreement is not None else "n/a"
            ng_str = str(auto_n_gold) if auto_n_gold is not None else "n/a"
            drift_str = "YES (drift bump active)" if auto_drift else "no"
            print(f"Autonomy/calibration: agreement={agr_str} (backed gold only)  n_gold={ng_str}  audit_rate={audit_rate:.4f}  drift={drift_str}")
            print(f"  audit_status: {audit_status_counts}")
            print(f"  competence: {competence_counts}")
            # Critic calibration block
            prec_str = f"{cc_precision:.4f}" if cc_precision is not None else "n/a"
            vr_str = f"{cc_value_rate:.4f}" if cc_value_rate is not None else "n/a"
            print(f"Critic calibration: total={cc_total}  diverged={cc_diverged}  adjudicated={cc_adjudicated}  pending={cc_pending}")
            print(f"  outcomes: {cc_outcome_counts}")
            print(f"  precision={prec_str}  value_rate={vr_str}")
            # Memory block
            print(f"Memory: memory_count={memory_count}")
            # C2: per-axis reliability panel (informational)
            _paa_parts = []
            for _ax, _axd in _per_axis_reliability.items():
                _n = _axd.get("n_with_proposal", 0)
                _agr = _axd.get("agreement")
                if _agr is not None:
                    _paa_parts.append(f"{_ax} {_agr:.2f} (n={_n})")
                else:
                    _paa_parts.append(f"{_ax} n/a (n={_n})")
            _paa_str = ", ".join(_paa_parts) if _paa_parts else "no data"
            print(f"reviewer per-axis agreement: {_paa_str}")
        return 0

    if args.cmd == "portfolio-status":
        p = store.portfolio(args.batch_id)  # None means all batches
        if args.as_json:
            _p(p)
        else:
            # Canonical state order for display
            _STATE_ORDER = ["ready", "running", "waiting", "passed", "escalated", "blocked"]
            counts = p["counts"]
            # Build counts line using canonical order for defined states, then any remainder
            defined = {s: counts.get(s, 0) for s in _STATE_ORDER}
            extras = {s: n for s, n in counts.items() if s not in defined}
            all_counts = {**defined, **extras}
            counts_str = ", ".join(f"{s}: {n}" for s, n in all_counts.items())
            print(f"counts: {{{counts_str}}}")
            for job in p["jobs"]:
                deps_str = json.dumps(job["deps"])
                print(f"  {job['id']}  {job['state']}  (status={job['status']}, deps={deps_str})")
        return 0

    if args.cmd == "portfolio-next":
        ready = store.ready_jobs(args.batch_id)
        _p({"ready": ready})
        return 0

    if args.cmd == "feedback-list":
        _p(store.list_feedback(only_undistilled=args.undistilled))
        return 0

    if args.cmd == "feedback-mark-distilled":
        store.mark_feedback_distilled(args.id)
        _p({"ok": True})
        return 0

    if args.cmd == "job-create":
        b = load_brief(args.brief)
        deps = json.loads(args.deps) if args.deps is not None else None
        program_id = getattr(args, "program_id", None)

        # Determine plain mode: explicit --plain flag OR target_dir is not a git repo.
        _is_plain = getattr(args, "plain", False)
        if not _is_plain:
            # Auto-detect: try git rev-parse to see if target_dir is a git repo.
            # If the git binary is not installed (FileNotFoundError) or any other
            # OS-level error occurs, treat as plain mode — git absent means no git repo.
            import subprocess as _sp
            try:
                _git_check = _sp.run(
                    ["git", "-C", b.target_dir, "rev-parse", "--git-dir"],
                    capture_output=True,
                )
                _is_plain = _git_check.returncode != 0
            except (FileNotFoundError, OSError):
                _is_plain = True  # git not installed -> knowledge-work / plain mode

        _high_stakes = 1 if getattr(args, "high_stakes", False) else 0
        _above_paygrade = 1 if getattr(args, "above_paygrade", False) else 0

        if _is_plain:
            # Plain-files mode: no worktree, no branch, no sha.
            snap = snapshot_dir(b.target_dir)
            store.create_job(args.job_id, args.brief, b.goal, b.target_dir,
                             "", "", b.max_iterations,
                             batch_id=args.batch_id, deps=deps, status=args.status,
                             program_id=program_id, plain=1, snapshot=snap,
                             high_stakes=_high_stakes, above_paygrade=_above_paygrade)
            if program_id is not None:
                store.bump_program_spent(program_id)
            _p({"job_id": args.job_id, "worktree_path": b.target_dir,
                "branch": None, "base_sha": None, "plain": True})
        else:
            branch = f"cub/{args.job_id}"
            wt = f"{b.target_dir}-cub-{args.job_id}"
            base = create_worktree(b.target_dir, branch, wt)
            store.create_job(args.job_id, args.brief, b.goal, wt, branch, base, b.max_iterations,
                             batch_id=args.batch_id, deps=deps, status=args.status,
                             program_id=program_id, plain=0, snapshot=None,
                             high_stakes=_high_stakes, above_paygrade=_above_paygrade)
            if program_id is not None:
                store.bump_program_spent(program_id)
            _p({"job_id": args.job_id, "worktree_path": wt, "branch": branch, "base_sha": base})

        # Oracle freeze at job-create: the canonical freeze point for the real intake/framer flow.
        # --oracle-files-json '<{path: contents} or [paths]>': if supplied, compute sha256 of each
        # file's frozen content and call set_oracle on the newly-created job.  This fires even when
        # materialize was called WITHOUT --db/--job-id (the real flow path) because job-create is
        # always called after materialize and the job now exists.
        _oracle_json_raw = getattr(args, "oracle_files_json", None)
        if _oracle_json_raw:
            _oracle_data = json.loads(_oracle_json_raw)
            if isinstance(_oracle_data, list):
                # [paths] form: no inline content; read from the target worktree.
                # (Not used in current flows; reserved for future use.)
                pass
            elif isinstance(_oracle_data, dict) and _oracle_data:
                # {path: contents} form (same format as test_files / files-json).
                _oracle_paths = sorted(_oracle_data.keys())
                _oracle_checksums_map = _oracle_checksums(_oracle_data)
                store.set_oracle(args.job_id, _oracle_paths, _oracle_checksums_map)

        # Check-command freeze at job-create (v46+v47): store both the sha256 hash and the
        # verbatim TEXT of the check_command as the FROZEN ground truth.
        # - v46: hash → detects command substitution (Phase 3 in oracle-verify).
        # - v47: text → used by Phase 4 (wrapper-script detection) so path-token extraction
        #   NEVER reads the mutable live brief file (prevents the bypass where a worker edits
        #   the brief to remove the script reference).
        # Graceful: no check_command (empty string) → neither stored.
        import hashlib as _hashlib_jc
        _cc = b.check_command or ""
        if _cc:
            _cc_hash = _hashlib_jc.sha256(_cc.encode("utf-8")).hexdigest()
            store.set_check_command_hash(args.job_id, _cc_hash)
            store.set_check_command_text(args.job_id, _cc)

        return 0

    if args.cmd == "job-set-status":
        store.update_job_status(args.job_id, args.status)
        return 0

    if args.cmd == "job-status":
        job = store.get_job(args.job_id)
        if job is None:
            print(json.dumps({"error": f"no such job: {args.job_id}"}))
            return 1
        _p(job)
        return 0

    if args.cmd == "job-list":
        if args.batch_id:
            jobs = store.list_jobs_by_batch(args.batch_id)
        elif args.status:
            jobs = store.list_jobs(status=args.status)
        else:
            jobs = store.list_jobs()
        _p(jobs)
        return 0

    if args.cmd == "job-bump-escalation":
        try:
            new_count = store.bump_escalation_count(args.job_id)
        except KeyError:
            sys.stderr.write(json.dumps({"error": f"no such job: {args.job_id}"}) + "\n")
            return 1
        _p({"escalation_count": new_count})
        return 0

    if args.cmd == "iter-add":
        nr = int(float(args.confidence) < CONFIDENCE_THRESHOLD)
        _wt_given = args.worktree is not None
        _base_given = args.base is not None
        if args.diff is None and _wt_given != _base_given:
            _p({"error": "--worktree and --base must be supplied together"})
            return 1
        if args.diff is None and _wt_given and _base_given:
            diff = get_diff(args.worktree, args.base)
        elif args.diff is not None:
            diff = args.diff
        else:
            diff = ""
        store.add_iteration(args.job_id, int(args.n), "", args.verdict, args.detail, args.commit_sha,
                            confidence=float(args.confidence), needs_review=nr,
                            diff=diff)
        _p({"needs_review": nr})
        return 0

    if args.cmd == "iter-list":
        iters = store.get_iterations(args.job_id)
        _p(iters)
        return 0

    if args.cmd == "reviewable":
        _p(store.list_reviewable())
        return 0

    if args.cmd == "feedback-add":
        added = store.add_feedback(args.id, args.job_id, int(args.n), args.human_verdict, note=args.note)
        _p({"id": args.id, "added": bool(added)})
        return 0

    if args.cmd == "principle-add":
        store.add_principle(args.id, args.text, args.domain,
                            source_feedback_id=args.source_feedback_id)
        _p({"id": args.id})
        return 0

    if args.cmd == "principles-list":
        _p(store.list_active_principles())
        return 0

    if args.cmd == "principle-retire":
        store.retire_principle(args.id)
        _p({"id": args.id})
        return 0

    if args.cmd == "gold-add":
        store.add_gold_item(args.id, args.job_id,
                            int(args.n) if args.n is not None else None,
                            args.human_verdict, args.source_feedback_id)
        _p({"id": args.id})
        return 0

    if args.cmd == "gold-list":
        _p(store.list_gold_items())
        return 0

    if args.cmd == "probe-add":
        store.add_probe(args.id, args.principle_id, args.scenario, args.candidate_answer,
                        args.intended_verdict, int(args.is_contrast),
                        args.reviewer_verdict, float(args.reviewer_confidence), args.status,
                        source=getattr(args, "source", None))
        _p({"id": args.id})
        return 0

    if args.cmd == "probe-grade":
        gid = grade_probe(args.probe_id, args.verdict, store)
        _p({"gold_id": gid})
        return 0

    if args.cmd == "probe-list":
        _p(store.list_probes(status=args.status))
        return 0

    if args.cmd == "clean-streak-bump":
        streak = store.bump_clean_streak(args.principle_id)
        _p({"clean_streak": streak})
        return 0

    if args.cmd == "clean-streak-reset":
        store.reset_clean_streak(args.principle_id)
        _p({"ok": True})
        return 0

    if args.cmd == "set-calibrated":
        store.set_calibrated(args.principle_id, int(args.value))
        _p({"ok": True})
        return 0

    SYNTHETIC = {"contrast_probe", "practice_batch"}

    if args.cmd == "label-add":
        # H4: REJECT human gold via label-add — the ONLY writer of graded_by=human /
        # held_out=1 gold is review-grade (or review-grade --provenance adjudicated).
        # This closes the loophole where an autonomous loop could call label-add
        # --graded-by human --held-out 1 to mint human gold.
        # Reject the exact gold-minting combination: graded_by=human, held_out=1,
        # human_competence=backed, non-synthetic source, non-empty human_label.
        _would_be_gold = (
            args.graded_by == "human"
            and str(args.held_out) == "1"
            and args.source not in SYNTHETIC
            and args.human_label
            and args.human_competence == "backed"
        )
        if _would_be_gold:
            import sys as _sys
            _sys.stderr.write(
                "human gold must be created via review-grade "
                "(or review-grade --provenance adjudicated); "
                "label-add is for reviewer/synthetic rows only\n"
            )
            return 1
        held = 1 if (
            str(args.held_out) == "1"
            and args.source not in SYNTHETIC
            and args.human_label
            and args.graded_by == "human"
            and args.human_competence == "backed"
        ) else 0
        provenance = args.provenance
        # Integrity: corroborated can never be held-out gold.
        if provenance == "corroborated":
            held = 0
        # Legacy human-backed held-out gold defaults to graded (matches migration backfill).
        elif provenance is None and held == 1:
            provenance = "graded"
        store.add_dataset_example(
            args.id, args.task_context, args.artifact, args.reviewer_state,
            float(args.reviewer_confidence), args.human_label, args.quality,
            args.source, held, est_marginal_gain=args.est_marginal_gain,
            graded_by=args.graded_by, audit_status=args.audit_status,
            human_confidence=args.human_confidence,
            human_competence=args.human_competence,
            sampled_by=getattr(args, "sampled_by", None),
            provenance=provenance,
            crosscheck_item=getattr(args, "crosscheck_item", None))
        _p({"id": args.id, "held_out": held, "provenance": provenance,
            "crosscheck_item": getattr(args, "crosscheck_item", None)})
        return 0

    if args.cmd == "trust-status":
        examples = store.list_dataset_examples()
        graded_n = sum(1 for e in examples
                       if e.get("held_out") == 1 and e.get("provenance") == "graded")
        adjudicated_n = sum(1 for e in examples
                            if e.get("held_out") == 1 and e.get("provenance") == "adjudicated")
        corroborated_n = sum(1 for e in examples if e.get("provenance") == "corroborated")
        independent_n_distribution = {
            item: store.independence_stats(item)["independent_n"]
            for item in store.list_crosscheck_round_items()
        }
        g = store.agreement_by_provenance("graded")
        agreement = g["agreement"]
        if agreement is None or agreement < 0.70 or graded_n < 5:
            breaker_tier = "locked"
        else:
            breaker_tier = "open"
        _p({
            "graded_n": graded_n,
            "adjudicated_n": adjudicated_n,
            "corroborated_n": corroborated_n,
            "independent_n_distribution": independent_n_distribution,
            "breaker_tier": breaker_tier,
            "verification": store.verification_efficacy(),
            "weights_source": store.weights_source(),
        })

        return 0

    if args.cmd == "dataset-list":
        held_out = int(args.held_out) if args.held_out is not None else None
        _p(store.list_dataset_examples(source=args.source, held_out=held_out,
                                       graded_by=args.graded_by, audit_status=args.audit_status,
                                       human_competence=args.human_competence))
        return 0

    if args.cmd == "dataset-export":
        held_out = int(args.held_out) if args.held_out is not None else None
        examples = store.list_dataset_examples(source=args.source, held_out=held_out,
                                               graded_by=args.graded_by, audit_status=args.audit_status,
                                               human_competence=args.human_competence)
        for ex in examples:
            print(json.dumps(ex))
        return 0

    if args.cmd == "set-agreement":
        store.set_agreement(args.value, args.n)
        _p({"ok": True})
        return 0

    if args.cmd == "get-agreement":
        cal = store.get_agreement()
        _p(cal if cal is not None else {})
        return 0

    if args.cmd == "audit-decide":
        cal = store.get_agreement()
        rate, reason = _audit_rate(cal)
        result = {"rate": rate, "reason": reason}
        if not args.rate_only:
            result["audit"] = random.random() < rate
        _p(result)
        return 0

    if args.cmd == "audit-priority":
        # Collect candidate examples: not yet human-graded.
        # Default: audit_status in {pending_audit, self_accepted}.
        # If --status is given, filter to that specific audit_status.
        if args.audit_status is not None:
            candidates = store.list_dataset_examples(audit_status=args.audit_status)
            # Exclude human-graded regardless of status filter
            candidates = [e for e in candidates if e.get("graded_by") != "human"]
        else:
            pending = store.list_dataset_examples(audit_status="pending_audit")
            self_acc = store.list_dataset_examples(audit_status="self_accepted")
            candidates = [e for e in pending + self_acc if e.get("graded_by") != "human"]

        # Build a disagreement lookup: set of (task_context, artifact) pairs that
        # appear in reviewer-critic crosscheck rows where agree=0.
        # Match key: (task_context, artifact) — the same fields stored in both
        # dataset_examples and crosscheck tables.  When task_context or artifact
        # is None we skip that crosscheck row (can't form a reliable join key).
        disagreements = store.list_crosscheck(disagreements_only=True)
        disagreement_keys: set[tuple] = set()
        for row in disagreements:
            tc = row.get("task_context")
            art = row.get("artifact")
            if tc is not None and art is not None:
                disagreement_keys.add((tc, art))

        # Score each candidate
        scored = []
        for ex in candidates:
            tc = ex.get("task_context")
            art = ex.get("artifact")
            has_disagreement = (tc, art) in disagreement_keys if (tc is not None and art is not None) else False
            score = _info_gain(ex, has_disagreement)
            scored.append({
                "id": ex.get("id"),
                "info_gain": score,
                "reviewer_confidence": ex.get("reviewer_confidence"),
                "has_disagreement": has_disagreement,
                "est_marginal_gain": ex.get("est_marginal_gain"),
                "reason": (
                    f"uncertainty={1.0 - 2.0 * abs(float(ex['reviewer_confidence']) - 0.5):.3f}"
                    if ex.get("reviewer_confidence") is not None
                    else "uncertainty=1.000 (confidence missing)"
                ) + (", disagreement" if has_disagreement else ""),
            })

        # Sort by info_gain DESC, then by id ASC for determinism on ties
        scored.sort(key=lambda r: (-r["info_gain"], r["id"] or ""))

        if args.limit is not None:
            scored = scored[: args.limit]

        _p(scored)
        return 0

    if args.cmd == "replay-label":
        job = store.get_job(args.job_id)
        if job is None:
            print(json.dumps({"error": f"no such job: {args.job_id}"}), file=sys.stderr)
            return 1
        it = store.latest_iteration(args.job_id)
        if it is None:
            print(json.dumps({"error": f"no iterations for job: {args.job_id}"}), file=sys.stderr)
            return 1
        source = "replay"
        # H4 SINGLE ENTRY POINT: replay-label replays the REVIEWER over a past job iteration;
        # it is NOT a human judgment. Always write graded_by='reviewer' and held_out=0.
        # Human gold MUST go through review-grade (or review-grade --provenance adjudicated).
        # Callers that attempt --held-out 1 or --human-competence backed get held_out=0 silently
        # (the reviewer-replay semantics are correct regardless of what the caller requested).
        held = 0  # reviewer replays are never held-out gold
        import uuid
        ex_id = str(uuid.uuid4())
        store.add_dataset_example(
            ex_id, job["goal"], it.get("diff", ""), it.get("verdict", ""),
            float(it.get("confidence", 1.0)), args.human_label, args.quality,
            source, held, graded_by="reviewer", human_competence=args.human_competence)
        _p({"id": ex_id, "held_out": held, "graded_by": "reviewer"})
        return 0

    if args.cmd == "crosscheck-record":
        agree = 1 if args.reviewer_verdict == args.critic_verdict else 0
        store.add_crosscheck(args.id, args.task_context, args.artifact,
                             args.reviewer_verdict, args.critic_verdict,
                             agree, divergence_note=args.divergence_note)
        _p({"id": args.id, "agree": bool(agree)})
        return 0

    if args.cmd == "crosscheck-list":
        _p(store.list_crosscheck(
            disagreements_only=args.disagreements,
            unadjudicated_only=args.unadjudicated,
            outcome=args.outcome,
            not_distilled=args.not_distilled,
        ))
        return 0

    if args.cmd == "crosscheck-mark-distilled":
        updated = store.mark_crosscheck_distilled(args.id)
        if not updated:
            import sys as _sys
            _sys.stderr.write(json.dumps({"error": f"crosscheck id not found: {args.id!r}"}) + "\n")
            return 1
        # Return the distilled_at value that was just set (single-row lookup, no full scan)
        row = store.get_crosscheck(args.id)
        _p({"id": args.id, "distilled_at": row["distilled_at"] if row else None})
        return 0

    if args.cmd == "crosscheck-adjudicate":
        _VALID_OUTCOMES = {"critic_right", "original_right", "productive"}
        if args.outcome not in _VALID_OUTCOMES:
            import sys as _sys
            _sys.stderr.write(json.dumps({"error": f"invalid outcome: {args.outcome!r}; must be one of {sorted(_VALID_OUTCOMES)}"}) + "\n")
            return 1
        updated = store.adjudicate_crosscheck(args.id, args.outcome, lesson=args.lesson)
        if not updated:
            import sys as _sys
            _sys.stderr.write(json.dumps({"error": f"crosscheck id not found: {args.id!r}"}) + "\n")
            return 1
        _p({"id": args.id, "outcome": args.outcome})
        return 0

    if args.cmd == "verification-eval-record":
        store.add_verification_eval_item(
            args.id, args.corpus_id, args.kind,
            args.intended_verdict, args.produced_verdict)
        _p({"id": args.id})
        return 0

    if args.cmd == "verification-eval-method-record":
        store.add_verification_eval_method(
            args.id, args.item_id, args.method,
            args.caught, args.machine_anchored)
        _p({"id": args.id})
        return 0

    if args.cmd == "verification-eval-report":
        _p(store.verification_efficacy(args.corpus_id))
        return 0

    if args.cmd == "independence-weights":
        _p(store.calibrate_method_weights(args.corpus_id))
        return 0

    if args.cmd == "verification-catch-snapshot":
        eff = store.verification_efficacy(args.corpus_id)
        store.add_catch_snapshot(
            args.id, args.corpus_id,
            eff["true_catch_rate"], eff["false_positive_rate"],
            eff["n_seeded"], eff["n_correct"],
        )
        _p({
            "id": args.id,
            "true_catch_rate": eff["true_catch_rate"],
            "false_positive_rate": eff["false_positive_rate"],
            "n_seeded": eff["n_seeded"],
            "n_correct": eff["n_correct"],
        })
        return 0

    if args.cmd == "stall-check":
        iters = store.get_iterations(args.job_id)
        def _stall(iters, window):
            if not iters: return (False, "")
            latest = (iters[-1].get("diff") or "").strip()
            if latest == "": return (True, "empty diff (worker made no changes)")
            if len(iters) >= window:
                last = [(it.get("diff") or "") for it in iters[-window:]]
                if all(d == last[0] for d in last): return (True, f"no diff change across last {window} iterations")
            return (False, "")
        stalled, reason = _stall(iters, args.window)
        _p({"stalled": stalled, "reason": reason})
        return 0

    if args.cmd == "drift-check":
        iters = store.get_iterations(args.job_id)
        vals = [it.get("confidence") for it in iters[-args.window:] if it.get("confidence") is not None]
        drifting, reason = _drift(vals, args.min_drop)
        _p({"drifting": drifting, "reason": reason})
        return 0

    if args.cmd == "snapshot":
        import uuid as _uuid
        # Use the same _resolve_review_db resolution rule as the 19 learning
        # commands: explicit --db wins, else $CUB_REVIEW_DB, else ~/.cub/review.db.
        _snap_review_store = Store(_resolve_review_db(getattr(args, "db", None)))
        signals = _compute_snapshot_metrics(store, review_store=_snap_review_store)
        snap_id = str(_uuid.uuid4())
        store.add_snapshot(id=snap_id, **signals)
        snaps = store.list_snapshots()
        # Return the stored row (last inserted)
        stored = next((s for s in snaps if s["id"] == snap_id), None)
        _p(stored)
        return 0

    if args.cmd == "trend":
        snaps = store.list_snapshots(limit=args.last)
        n = len(snaps)

        # Signals and their "improving" direction (True = higher is better, False = lower is better)
        _TREND_SIGNALS = [
            ("agreement", True),
            ("audit_rate", False),
            ("critic_precision", True),
            ("critic_value_rate", True),
            ("principles_count", True),
            ("median_iters_to_done", False),
            ("memory_count", True),
            ("active_grade_fraction", True),
            # Self-play blind spots: fewer fooled cases over time = principles are improving = good
            ("selfplay_blindspots", False),
            # Calibration ECE: lower = better-calibrated confidence scores
            ("calibration_ece", False),
            # Policy lift: higher = the policy is beating the average (positive = good)
            ("policy_lift", True),
        ]
        # pass_rate is computed from jobs_passed / jobs_total
        def _pass_rate(snap):
            total = snap.get("jobs_total")
            passed = snap.get("jobs_passed")
            if total is None or total == 0:
                return None
            return passed / total

        def _compute_signal_trend(values, higher_is_better):
            """Given a list of values (may contain None), compute delta + improving."""
            non_null = [v for v in values if v is not None]
            if len(non_null) < 2:
                return {"first": None, "latest": None, "delta": None, "improving": None}
            first = non_null[0]
            latest = non_null[-1]
            delta = latest - first
            if higher_is_better:
                improving = delta > 0
            else:
                improving = delta < 0
            return {"first": first, "latest": latest, "delta": delta, "improving": improving}

        signal_results = {}

        if n > 0:
            for sig, higher_is_better in _TREND_SIGNALS:
                values = [s.get(sig) for s in snaps]
                signal_results[sig] = _compute_signal_trend(values, higher_is_better)

            # pass_rate derived signal
            pr_values = [_pass_rate(s) for s in snaps]
            signal_results["pass_rate"] = _compute_signal_trend(pr_values, True)

        span_seconds = 0
        if n >= 2:
            t_first = snaps[0].get("created_at", 0) or 0
            t_last = snaps[-1].get("created_at", 0) or 0
            span_seconds = t_last - t_first

        # Regression detection: a signal regresses when it has a non-null delta,
        # is NOT improving, and abs(delta) >= min_regression (delta==0 is not a regression).
        min_reg = getattr(args, "min_regression", 0.0)
        regressions = []
        for sig, data in signal_results.items():
            delta = data.get("delta")
            improving = data.get("improving")
            if delta is not None and improving is False and delta != 0 and abs(delta) >= min_reg:
                regressions.append(sig)
        regressing = len(regressions) > 0

        if args.as_json:
            _p({
                "n_snapshots": n,
                "span_seconds": span_seconds,
                "signals": signal_results,
                "regressing": regressing,
                "regressions": regressions,
            })
        else:
            print(f"=== Self-improvement trend ({n} snapshot{'s' if n != 1 else ''}) ===")
            if n == 0:
                print("No snapshots recorded yet. Run `cub snapshot --db <db>` to record one.")
            else:
                print(f"Span: {span_seconds:.0f}s")
                for sig, data in signal_results.items():
                    if data["delta"] is None:
                        mark = "n/a"
                        detail = "fewer than 2 data points"
                    else:
                        mark = "✓" if data["improving"] else "✗"
                        detail = f"{data['first']:.4g} → {data['latest']:.4g} (delta {data['delta']:+.4g})"
                    print(f"  {mark} {sig}: {detail}")
                if regressing:
                    print(f"⚠️  REGRESSING: {', '.join(regressions)}")
                else:
                    print("No regressions.")
        return 0

    if args.cmd == "program-create":
        _VALID_PROGRAM_KINDS = {"research", "coding", "cowork"}
        kind = args.kind
        if kind not in _VALID_PROGRAM_KINDS:
            sys.stderr.write(json.dumps({"error": f"invalid kind: {kind!r}; must be one of {sorted(_VALID_PROGRAM_KINDS)}"}) + "\n")
            return 1
        store.create_program(
            args.program_id,
            question=args.question,
            field=args.field,
            budget_max_wall_seconds=args.budget_wall,
            budget_max_subquestions=args.budget_subquestions,
            budget_max_depth=args.budget_depth,
            kind=kind,
            program_branch=args.program_branch,
        )
        _p(store.get_program(args.program_id))
        return 0

    if args.cmd == "program-get":
        prog = store.get_program(args.program_id)
        if prog is None:
            sys.stderr.write(json.dumps({"error": f"no such program: {args.program_id!r}"}) + "\n")
            return 1
        _p(prog)
        return 0

    if args.cmd == "program-update":
        prog = store.get_program(args.program_id)
        if prog is None:
            sys.stderr.write(json.dumps({"error": f"no such program: {args.program_id!r}"}) + "\n")
            return 1
        updates = {}
        # --status or --set-status both set the status field
        new_status = args.set_status or args.status
        if new_status is not None:
            updates["status"] = new_status
        if args.add_open_question is not None:
            lst = prog.get("open_questions") or []
            lst.append(args.add_open_question)
            updates["open_questions"] = lst
        if args.add_finding is not None:
            lst = prog.get("findings") or []
            lst.append(args.add_finding)
            updates["findings"] = lst
        if args.add_thread is not None:
            lst = prog.get("threads") or []
            try:
                lst.append(json.loads(args.add_thread))
            except json.JSONDecodeError:
                lst.append(args.add_thread)
            updates["threads"] = lst
        if updates:
            store.update_program(args.program_id, **updates)
        _p(store.get_program(args.program_id))
        return 0

    if args.cmd == "program-list":
        _p(store.list_programs(status=args.status, kind=args.kind))
        return 0

    if args.cmd == "program-status":
        prog = store.get_program(args.program_id)
        if prog is None:
            sys.stderr.write(json.dumps({"error": f"no such program: {args.program_id!r}"}) + "\n")
            return 1
        # Collect all jobs for the program
        jobs = store.list_jobs_by_program(args.program_id)
        _TERMINAL_STATUSES = {"passed", "escalated", "blocked"}
        running = [j for j in jobs if j["status"] == "running"]
        escalated_unresolved = [j for j in jobs if j["status"] == "escalated"]
        data_requests_pending = store.list_data_requests(status="open", program_id=args.program_id)
        # A program is terminal when no jobs are running AND no jobs are in paused_awaiting_data
        # AND the program status is 'complete'
        open_questions = prog.get("open_questions") or []
        is_terminal = (
            prog.get("status") == "complete"
            and len(running) == 0
            and len(escalated_unresolved) == 0
            and not any(j["status"] == "paused_awaiting_data" for j in jobs)
        )
        report_ready = prog.get("status") == "complete" and (
            len(prog.get("findings") or []) > 0
            or len(prog.get("threads") or []) > 0
        )
        _p({
            "program_id": args.program_id,
            "kind": prog.get("kind"),
            "open_questions": open_questions,
            "running": len(running),
            "escalated_unresolved": len(escalated_unresolved),
            "data_requests_pending": len(data_requests_pending),
            "terminal": is_terminal,
            "report_ready": report_ready,
        })
        return 0

    if args.cmd == "memory-add":
        _VALID_MEMORY_KINDS = {"decision", "convention", "framework", "solution", "risk", "correction"}
        if args.kind not in _VALID_MEMORY_KINDS:
            sys.stderr.write(json.dumps({"error": f"invalid kind: {args.kind!r}; must be one of {sorted(_VALID_MEMORY_KINDS)}"}) + "\n")
            return 1
        row, created = store.add_memory(args.project, args.kind, args.title, args.content, source=args.source)
        _p({"row": row, "created": created})
        return 0

    if args.cmd == "memory-list":
        use_vector = getattr(args, "vector", False)
        query = args.query
        if use_vector and query:
            from .embed import ml_available
            if ml_available():
                notes = store.list_memory_vector(
                    args.project, query,
                    kind=args.kind, limit=args.limit,
                )
            else:
                notes = store.list_memory(
                    args.project, kind=args.kind, query=query, limit=args.limit,
                )
                for n in notes:
                    n["mode"] = "keyword"
        else:
            notes = store.list_memory(
                args.project, kind=args.kind, query=query, limit=args.limit,
            )
            if use_vector:
                # --vector set but no query or ml unavailable — add mode field
                for n in notes:
                    n["mode"] = "keyword"
        _p(notes)
        return 0

    if args.cmd == "memory-retire":
        found = store.retire_memory(args.id)
        if not found:
            sys.stderr.write(json.dumps({"error": f"memory id not found: {args.id!r}"}) + "\n")
            return 1
        _p({"id": args.id, "retired": True})
        return 0

    if args.cmd == "briefing":
        return _cmd_briefing(store, args)

    if args.cmd == "data-request-add":
        store.add_data_request(
            args.id,
            args.job_id,
            getattr(args, "program_id", None),
            args.source,
            args.query,
            args.reason,
        )
        _p({"id": args.id, "ok": True})
        return 0

    if args.cmd == "data-request-list":
        rows = store.list_data_requests(
            status=getattr(args, "status", None),
            program_id=getattr(args, "program_id", None),
        )
        _p(rows)
        return 0

    if args.cmd == "data-request-resolve":
        found = store.resolve_data_request(args.id)
        if not found:
            sys.stderr.write(json.dumps({"error": f"data request not found: {args.id!r}"}) + "\n")
            return 1
        _p({"id": args.id, "resolved": True})
        return 0

    if args.cmd == "eval-freeze":
        import datetime as _dt
        version = args.version
        if version is None:
            version = "eval-" + _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        try:
            result = store.freeze_eval_set(version, note=args.note)
        except ValueError as e:
            sys.stderr.write(json.dumps({"error": str(e)}) + "\n")
            return 1
        _p(result)
        return 0

    if args.cmd == "eval-list":
        _p(store.list_eval_sets())
        return 0

    if args.cmd == "eval-items":
        _p(store.list_eval_items(args.version))
        return 0

    if args.cmd == "eval-run-add":
        import uuid as _uuid
        row_id = args.id if args.id else str(_uuid.uuid4())
        store.add_eval_run(
            row_id,
            args.eval_version,
            args.label,
            args.agreement,
            args.ece,
            args.brier,
            args.n,
        )
        _p({"id": row_id})
        return 0

    if args.cmd == "eval-run-list":
        rows = store.list_eval_runs(
            eval_version=args.eval_version,
            label=args.label,
        )
        _p(rows)
        return 0

    if args.cmd == "eval-run-latest":
        row = store.get_latest_eval_run(args.eval_version, args.label)
        _p(row if row is not None else {})
        return 0

    if args.cmd == "eval-gate":
        baseline_run = store.get_latest_eval_run(args.eval_version, args.baseline)
        candidate_run = store.get_latest_eval_run(args.eval_version, args.candidate)

        if baseline_run is None:
            _p({
                "pass": False,
                "reason": f"No eval run found for baseline label '{args.baseline}' "
                          f"in eval version '{args.eval_version}'",
                "agreement_delta": None,
                "ece_delta": None,
                "baseline": None,
                "candidate": None,
            })
            return 0

        if candidate_run is None:
            _p({
                "pass": False,
                "reason": f"No eval run found for candidate label '{args.candidate}' "
                          f"in eval version '{args.eval_version}'",
                "agreement_delta": None,
                "ece_delta": None,
                "baseline": baseline_run,
                "candidate": None,
            })
            return 0

        agreement_delta = candidate_run["agreement"] - baseline_run["agreement"]
        ece_delta = candidate_run["ece"] - baseline_run["ece"]

        passed = True
        reason = "candidate meets regression thresholds"

        if agreement_delta < -args.min_drop:
            passed = False
            reason = (
                f"agreement dropped {-agreement_delta:.4f} > min_drop {args.min_drop} "
                f"(baseline={baseline_run['agreement']:.4f}, "
                f"candidate={candidate_run['agreement']:.4f})"
            )
        elif ece_delta > args.max_ece_increase:
            passed = False
            reason = (
                f"ece increased {ece_delta:.4f} > max_ece_increase {args.max_ece_increase} "
                f"(baseline={baseline_run['ece']:.4f}, "
                f"candidate={candidate_run['ece']:.4f})"
            )

        _p({
            "pass": passed,
            "reason": reason,
            "agreement_delta": agreement_delta,
            "ece_delta": ece_delta,
            "baseline": baseline_run,
            "candidate": candidate_run,
        })
        return 0

    if args.cmd == "demos-select":
        # Fetch only GOLD examples: graded_by=human, held_out=1, human_competence=backed
        gold = store.list_dataset_examples(
            graded_by="human", held_out=1, human_competence="backed"
        )
        use_vector = getattr(args, "vector", False)
        demos = _select_demos(gold, query=args.query, k=args.k,
                              vector=use_vector, store=store)
        _p(demos)
        return 0

    if args.cmd == "verify-trigger":
        # Determine high_stakes
        high_stakes = bool(args.high_stakes)
        if not high_stakes and args.job_id is not None:
            job = store.get_job(args.job_id)
            if job is not None:
                high_stakes = bool(job.get("high_stakes"))

        # Build reasons list
        reasons = []
        if high_stakes:
            reasons.append("high_stakes")
        if args.graded_verdict == "abstain":
            reasons.append("graded_abstain")
        reviewer_confidence = args.reviewer_confidence
        # Apply calibration if a calibrator has been fitted
        cal = store.get_confidence_calibration()
        if reviewer_confidence is not None and cal:
            conf_cal = _apply_calibration(cal["method"], cal["params"], reviewer_confidence)
            confidence_calibrated = True
        else:
            conf_cal = reviewer_confidence
            confidence_calibrated = False
        if conf_cal is not None and conf_cal < VERIFY_CONFIDENCE_TRIGGER:
            reasons.append("low_reviewer_confidence")

        fires = len(reasons) > 0

        # Breaker tier
        g = store.agreement_by_provenance("graded")
        if g["agreement"] is None or g["agreement"] < 0.70 or g["n"] < 5:
            breaker_tier = "locked"
        else:
            breaker_tier = "open"

        # Daily cap
        surfaced = store.count_surfaced_ungraded()
        at_cap = surfaced >= DAILY_SURFACE_CAP

        # Surfacing gate
        may_surface = fires and (not at_cap)

        # Round budget
        round_budget = min(PER_ITEM_ROUND_CAP, len(VERIFY_METHOD_SEQUENCE)) if fires else 0

        _p({
            "fires": fires,
            "reasons": reasons,
            "method_sequence": VERIFY_METHOD_SEQUENCE if fires else [],
            "round_budget": round_budget,
            "breaker_tier": breaker_tier,
            "surfaced_ungraded": surfaced,
            "at_cap": at_cap,
            "may_surface": may_surface,
            "reviewer_confidence_raw": reviewer_confidence,
            "reviewer_confidence_calibrated": conf_cal,
            "confidence_calibrated": confidence_calibrated,
        })
        return 0

    if args.cmd == "crosscheck-round-record":
        machine_anchored = int(args.machine_anchored)
        # Integrity guard (Invariant 1): a Claude-only method cannot be machine-anchored.
        if machine_anchored == 1 and args.method in ("falsify", "opposite-assumptions"):
            sys.stderr.write(json.dumps({
                "error": f"method {args.method!r} is Claude-only and cannot be machine-anchored "
                         "(--machine-anchored 1 is only valid for sensitivity-sweep, "
                         "independent-rederivation, real-data)"
            }) + "\n")
            return 1

        check_command = check_output = check_exit = baseline_failed = grounding_path = None
        evidence_ok = None

        if machine_anchored == 1:
            # B1 evidence gate: a machine-anchored round MUST attach verifiable evidence.
            if args.grounding_path is None and args.check_command is None:
                sys.stderr.write(json.dumps({
                    "error": "machine-anchored round requires evidence "
                             "(--grounding-path or --check-command)"
                }) + "\n")
                return 1
            if args.grounding_path is not None:
                if not _grounding_has_value(args.grounding_path):
                    sys.stderr.write(json.dumps({"error": "invalid grounding evidence"}) + "\n")
                    return 1
                grounding_path = args.grounding_path
                evidence_ok = 1
            else:
                passed, output = _run_check(args.target or ".", args.check_command)
                check_command = args.check_command
                check_output = output
                first_line = output.split("\n", 1)[0]
                try:
                    check_exit = int(first_line[5:]) if first_line.startswith("exit=") else (
                        0 if passed else 1)
                except (ValueError, IndexError):
                    check_exit = 0 if passed else 1
                if args.target is not None:
                    baseline_failed = 1 if baseline_fails(
                        CheckPlan(check_command=args.check_command, test_files={}),
                        args.target) else 0
                    if baseline_failed == 0:
                        sys.stderr.write(json.dumps({
                            "error": "vacuous check (passes on baseline)"
                        }) + "\n")
                        return 1
                evidence_ok = 1

        store.add_crosscheck_round(
            args.id, args.item, args.round_n, args.method, args.verdict,
            float(args.confidence), machine_anchored, args.what_varied,
            check_command=check_command, check_output=check_output, check_exit=check_exit,
            baseline_failed=baseline_failed, grounding_path=grounding_path,
            evidence_ok=evidence_ok)
        _p({
            "id": args.id,
            "item": args.item,
            "round_n": args.round_n,
            "method": args.method,
            "machine_anchored": machine_anchored,
            "evidence_ok": evidence_ok,
        })
        return 0

    if args.cmd == "crosscheck-rounds":
        rounds = store.list_crosscheck_rounds(args.item)
        stats = store.independence_stats(args.item)
        machine_anchored_rounds = sum(1 for r in rounds if r["machine_anchored"])
        _p({
            "item": args.item,
            "rounds": rounds,
            "independent_n": stats["independent_n"],
            "weighted_convergence": stats["weighted_convergence"],
            "distinct_methods": stats["distinct_methods"],
            "machine_anchored_rounds": machine_anchored_rounds,
        })
        return 0

    if args.cmd == "reward-export":
        rows = store.reward_rows(args.source)
        if args.out:
            with open(args.out, "w") as f:
                for r in rows:
                    f.write(json.dumps(r) + "\n")
            _p({"written": len(rows), "out": args.out})
        else:
            for r in rows:
                print(json.dumps(r))
        return 0

    if args.cmd == "finetune-readiness":
        exs = store.list_dataset_examples()
        graded_n = sum(1 for e in exs
                       if e.get("held_out") == 1 and e.get("provenance") == "graded")
        adjudicated_n = sum(1 for e in exs
                            if e.get("held_out") == 1 and e.get("provenance") == "adjudicated")
        corroborated_n = sum(1 for e in exs if e.get("provenance") == "corroborated")
        ft_slice = store.agreement_finetune_slice()
        n = ft_slice["n"]
        agreement = ft_slice["agreement"]
        reasons = []
        if agreement is None or n == 0:
            reasons.append("no graded/adjudicated held-out gold yet")
        else:
            if n < FINETUNE_MIN_GOLD:
                reasons.append(f"insufficient gold: {n} < {FINETUNE_MIN_GOLD}")
            if agreement < FINETUNE_AGREEMENT_THRESHOLD:
                reasons.append(f"agreement {agreement} < {FINETUNE_AGREEMENT_THRESHOLD}")
        ready = (
            agreement is not None
            and agreement >= FINETUNE_AGREEMENT_THRESHOLD
            and n >= FINETUNE_MIN_GOLD
        )
        # --- G2: human-axis readiness sub-block (additive/informational; does NOT gate anything) ---
        _ha_readiness = store.human_axis_readiness()
        _p({
            "ready": ready,
            "agreement": agreement,
            "n": n,
            "threshold_agreement": FINETUNE_AGREEMENT_THRESHOLD,
            "threshold_n": FINETUNE_MIN_GOLD,
            "reasons": reasons,
            "note": "Training/swapping the reviewer is a manual human decision; this gate only reports readiness. Corroborated data is excluded.",
            "reward_export": {
                "graded_n": graded_n,
                "adjudicated_n": adjudicated_n,
                "corroborated_n": corroborated_n,
                "weights_calibrated": store.weights_source() == "calibrated",
            },
            "human_axis": _ha_readiness,
        })
        return 0

    if args.cmd == "verify-status":
        # Compose from existing helpers only — no recomputed logic.

        # --- trust tier counts (same logic as trust-status) ---
        examples = store.list_dataset_examples()
        graded_n = sum(1 for e in examples
                       if e.get("held_out") == 1 and e.get("provenance") == "graded")
        adjudicated_n = sum(1 for e in examples
                            if e.get("held_out") == 1 and e.get("provenance") == "adjudicated")
        corroborated_n = sum(1 for e in examples if e.get("provenance") == "corroborated")

        # breaker_tier (same gate as trust-status and verify-trigger)
        g = store.agreement_by_provenance("graded")
        _graded_agreement = g["agreement"]
        if _graded_agreement is None or _graded_agreement < 0.70 or graded_n < 5:
            breaker_tier = "locked"
        else:
            breaker_tier = "open"

        # --- efficacy (delegate to existing helper) ---
        eff = store.verification_efficacy()

        # --- weights_source (delegate to existing helper) ---
        weights_src = store.weights_source()

        # --- finetune readiness (same gate as finetune-readiness) ---
        ft_slice = store.agreement_finetune_slice()
        _ft_agreement = ft_slice["agreement"]
        _ft_n = ft_slice["n"]
        finetune_ready = (
            _ft_agreement is not None
            and _ft_agreement >= FINETUNE_AGREEMENT_THRESHOLD
            and _ft_n >= FINETUNE_MIN_GOLD
        )

        result = {
            "trust": {
                "graded_n": graded_n,
                "adjudicated_n": adjudicated_n,
                "corroborated_n": corroborated_n,
                "breaker_tier": breaker_tier,
            },
            "efficacy": {
                "true_catch_rate": eff["true_catch_rate"],
                "true_catch_rate_ci": eff["true_catch_rate_ci"],
                "false_positive_rate": eff["false_positive_rate"],
                "false_positive_rate_ci": eff["false_positive_rate_ci"],
                "n_seeded": eff["n_seeded"],
                "adequate": eff["adequate"],
            },
            "weights_source": weights_src,
            "reward_tiers": {
                "graded_n": graded_n,
                "adjudicated_n": adjudicated_n,
                "corroborated_n": corroborated_n,
            },
            "finetune_ready": finetune_ready,
        }

        if args.format == "json":
            _p(result)
        else:
            # --- plain-language text readout ---
            lines = ["=== cub verify-status ==="]

            # Catch-rate line
            tcr = eff["true_catch_rate"]
            tcr_ci = eff["true_catch_rate_ci"]
            n_seeded = eff["n_seeded"]
            adequate = eff["adequate"]
            if tcr is None:
                lines.append("Catch-rate: no eval data yet")
            else:
                ci_str = ""
                if tcr_ci is not None:
                    ci_str = f" [{tcr_ci[0]:.3f}–{tcr_ci[1]:.3f}]"
                adeq_str = ""
                if not adequate:
                    adeq_str = f"  — NOT YET ADEQUATE (need >= {CALIBRATION_MIN_N})"
                else:
                    adeq_str = "  — adequate"
                lines.append(f"Catch-rate: {tcr:.3f}{ci_str}  n={n_seeded}{adeq_str}")

            # False-positive rate line
            fpr = eff["false_positive_rate"]
            fpr_ci = eff["false_positive_rate_ci"]
            if fpr is None:
                lines.append("False-positive rate: no correct-item data")
            else:
                ci_str = ""
                if fpr_ci is not None:
                    ci_str = f" [{fpr_ci[0]:.3f}–{fpr_ci[1]:.3f}]"
                lines.append(f"False-positive rate: {fpr:.3f}{ci_str}")

            # Independence weights
            lines.append(f"Independence weights: {weights_src}")

            # Breaker
            if breaker_tier == "locked":
                if _graded_agreement is None:
                    reason = "no graded gold"
                elif graded_n < 5:
                    reason = f"n_gold={graded_n} < 5"
                else:
                    reason = f"graded-slice agreement {_graded_agreement:.3f} < 0.70"
                lines.append(f"Breaker: locked — {reason}")
            else:
                lines.append(f"Breaker: open")

            # Trust gold
            lines.append(
                f"Trust gold: graded={graded_n} adjudicated={adjudicated_n} "
                f"corroborated={corroborated_n} (corroborated NOT certified)"
            )

            # Fine-tune readiness
            if finetune_ready:
                lines.append("Fine-tune readiness: READY")
            else:
                ft_reasons = []
                if _ft_agreement is None or _ft_n == 0:
                    ft_reasons.append("no graded/adjudicated gold")
                else:
                    if _ft_n < FINETUNE_MIN_GOLD:
                        ft_reasons.append(f"n={_ft_n} < {FINETUNE_MIN_GOLD}")
                    if _ft_agreement < FINETUNE_AGREEMENT_THRESHOLD:
                        ft_reasons.append(
                            f"agreement={_ft_agreement:.3f} < {FINETUNE_AGREEMENT_THRESHOLD}")
                reason_str = "; ".join(ft_reasons) if ft_reasons else "not ready"
                lines.append(f"Fine-tune readiness: NOT READY ({reason_str})")

            print("\n".join(lines))

        return 0

    if args.cmd == "calibrate-confidence":
        store = Store(_resolve_review_db(getattr(args, "db", None)))
        # Pull gold examples: held_out=1, graded_by=human, human_competence=backed
        gold_rows = store.list_dataset_examples(
            graded_by="human", held_out=1, human_competence="backed"
        )
        # Build (confidence, correct) pairs
        pairs = []
        for row in gold_rows:
            conf = row.get("reviewer_confidence")
            rev_state = row.get("reviewer_state")
            human_label = row.get("human_label")
            if conf is None or rev_state is None or human_label is None:
                continue
            correct = 1 if rev_state == human_label else 0
            pairs.append((float(conf), correct))

        if len(pairs) < 10:
            _p({"method": "identity", "reason": "insufficient gold"})
            return 0

        bins = args.bins
        ece_before = _ece(pairs, bins=bins)

        # Fit both calibrators
        platt_params = _fit_platt(pairs)
        iso_params = _fit_isotonic(pairs)

        platt_pairs = [(_apply_calibration("platt", platt_params, c), y) for c, y in pairs]
        iso_pairs = [(_apply_calibration("isotonic", iso_params, c), y) for c, y in pairs]

        ece_platt = _ece(platt_pairs, bins=bins)
        ece_iso = _ece(iso_pairs, bins=bins)

        # Pick the calibrator with lower calibrated ECE
        if ece_platt <= ece_iso:
            chosen_method = "platt"
            chosen_params = platt_params
            ece_after = ece_platt
        else:
            chosen_method = "isotonic"
            chosen_params = iso_params
            ece_after = ece_iso

        store.set_confidence_calibration(
            method=chosen_method,
            params=json.dumps(chosen_params),
            ece_before=ece_before,
            ece_after=ece_after,
            n=len(pairs),
        )
        _p({
            "method": chosen_method,
            "ece_before": ece_before,
            "ece_after": ece_after,
            "n": len(pairs),
            "improved": ece_after < ece_before,
        })
        return 0

    if args.cmd == "calibrated-confidence":
        store = Store(_resolve_review_db(getattr(args, "db", None)))
        raw = float(args.raw)
        cal = store.get_confidence_calibration()
        if cal is None:
            _p({"raw": raw, "calibrated": raw})
            return 0
        calibrated = _apply_calibration(cal["method"], cal["params"], raw)
        _p({"raw": raw, "calibrated": calibrated})
        return 0

    if args.cmd == "decision-log-add":
        store = Store(_resolve_review_db(getattr(args, "db", None)))
        ctx = {}
        if args.context is not None:
            ctx = json.loads(args.context)
        # O4: ALWAYS enrich context with temporal rhythm (day_of_week + hour) so
        # the bandit CAN condition on when decisions are made — additive merge:
        # provided keys are preserved; day_of_week/hour are added if not already set.
        try:
            from datetime import datetime as _dt, timezone as _tz
            _now = _dt.now(tz=_tz.utc)
            _dow_names = ["Monday", "Tuesday", "Wednesday", "Thursday",
                          "Friday", "Saturday", "Sunday"]
            ctx.setdefault("day_of_week", _dow_names[_now.weekday()])
            ctx.setdefault("hour", _now.hour)
        except Exception:
            pass
        row = store.add_decision_log(
            id=args.id,
            job_id=getattr(args, "job_id", None),
            n=getattr(args, "n", None),
            decision_point=args.decision_point,
            context=ctx,
            action=args.action,
        )
        _p(row)
        return 0

    if args.cmd == "decision-outcome":
        store = Store(_resolve_review_db(getattr(args, "db", None)))
        store.set_decision_log_outcome(args.id, args.outcome, args.reward)
        _p({"id": args.id, "outcome": args.outcome, "reward": args.reward})
        return 0

    if args.cmd == "decision-list":
        store = Store(_resolve_review_db(getattr(args, "db", None)))
        rows = store.list_decision_log(
            decision_point=getattr(args, "decision_point", None),
            job_id=getattr(args, "job_id", None),
        )
        _p(rows)
        return 0

    if args.cmd == "policy-update":
        store = Store(_resolve_review_db(getattr(args, "db", None)))
        dp_filter = getattr(args, "decision_point", None)
        # Fetch all decision_log rows with a reward, optionally filtered by decision_point
        rows = store.list_decision_log(decision_point=dp_filter)
        rows_with_reward = [r for r in rows if r.get("reward") is not None]

        # Group by (decision_point, action) and compute mean reward + count
        from collections import defaultdict
        buckets: dict = defaultdict(list)
        for r in rows_with_reward:
            key = (r["decision_point"], r["action"])
            buckets[key].append(r["reward"])

        updated = []
        for (dp, action), rewards in buckets.items():
            mean_r = sum(rewards) / len(rewards)
            store.upsert_policy_value(dp, action, mean_r, len(rewards))
            updated.append({"decision_point": dp, "action": action,
                            "mean_reward": mean_r, "n": len(rewards)})

        _p({"updated": updated})
        return 0

    if args.cmd == "policy-recommend":
        store = Store(_resolve_review_db(getattr(args, "db", None)))
        dp = args.decision_point
        epsilon = args.epsilon
        values = store.list_policy_values(decision_point=dp)
        # Convert to simple list for _policy_pick
        pick_input = [{"action": v["action"], "mean_reward": v["mean_reward"], "n": v["n"]}
                      for v in values]
        result = _policy_pick(pick_input, epsilon, random)
        _p(result)
        return 0

    if args.cmd == "embed-status":
        from .embed import ml_available as _ml_available, EMBED_MODEL as _EMBED_MODEL
        store = Store(_resolve_db_path(args.db))
        cached_count = store.count_cached_embeddings()
        _p({
            "ml_available": _ml_available(),
            "model": _EMBED_MODEL,
            "cached_count": cached_count,
        })
        return 0

    if args.cmd == "error-clusters":
        result = error_clusters(store, k=args.k, source=args.source)
        _p(result)
        return 0

    if args.cmd == "train-reward":
        return _cmd_train_reward(store, args)

    if args.cmd == "reward-eval":
        return _cmd_reward_eval(store, args)

    if args.cmd == "reward-promote":
        return _cmd_reward_promote(store, args)

    if args.cmd == "reward-predict":
        return _cmd_reward_predict(store, args)

    if args.cmd == "oracle-verify":
        import hashlib as _hashlib
        _ov_db = _resolve_db_path(getattr(args, "db", None))
        _ov_store = Store(_ov_db)
        oracle = _ov_store.get_oracle(args.job_id)
        frozen_paths = oracle["oracle_paths"]
        frozen_checksums = oracle["oracle_checksums"]

        # ── Phase 1: checksum-based tamper detection (frozen materialized test_files) ──
        # No frozen oracle (old job / no test_files) → skip checksum phase, n_oracle=0.
        changed_paths = []
        missing_paths = []
        if frozen_paths:
            for rel_path in frozen_paths:
                full = os.path.join(args.worktree, rel_path)
                if not os.path.exists(full):
                    missing_paths.append(rel_path)
                    continue
                with open(full, "rb") as _f:
                    current_hash = _hashlib.sha256(_f.read()).hexdigest()
                frozen_hash = frozen_checksums.get(rel_path)
                if current_hash != frozen_hash:
                    changed_paths.append(rel_path)

        # ── Phase 2: git-diff-based protected-path detection (unify with O2 predicate) ──
        # Detect ANY protected grader/oracle path the worker edited vs base_sha, even if
        # that file was not in the frozen materialized test_files set (covers pre-existing
        # golden/, test_*.py, fixtures/, etc. that were already in the repo at job start).
        # Graceful: if git is unavailable or base_sha is invalid → skip silently.
        #
        # H2: ANCESTRY CHECK — before diffing, verify base_sha IS an ancestor of HEAD.
        # A worker that rewrites history (rebase/amend/reset) makes base_sha non-reachable
        # from HEAD, which would cause git diff to show nothing or wrong files.
        # FAIL CLOSED: a set, valid-looking base_sha that is NOT an ancestor → history_rewritten.
        oracle_paths_touched = []
        _ov_diff_files: list[str] = []
        _ov_job = None
        _history_rewritten = False
        try:
            _ov_job = _ov_store.get_job(args.job_id)
            _ov_base_sha = (_ov_job or {}).get("base_sha") or ""
            if _ov_base_sha and _ov_base_sha not in ("sha", "HEAD"):
                # ── H2: Ancestry check ──────────────────────────────────────────────
                # Run git merge-base --is-ancestor <base_sha> HEAD.
                # Returns 0 if base_sha IS an ancestor of HEAD (normal forward commits).
                # Returns non-zero if NOT an ancestor (history rewritten) OR if the
                # commit doesn't exist.
                # Distinguish from git being unavailable: if the merge-base command
                # itself errors due to non-git-repo etc., catch gracefully below.
                _ancestor_result = subprocess.run(
                    ["git", "merge-base", "--is-ancestor", _ov_base_sha, "HEAD"],
                    cwd=args.worktree,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if _ancestor_result.returncode == 1:
                    # FAIL CLOSED: exit code 1 = git ran successfully and determined
                    # base_sha is NOT an ancestor of HEAD — history was rewritten
                    # (rebase, amend, reset, orphan branch, etc.) or the commit no
                    # longer exists. This is tampering; do NOT silently fall back to
                    # checksum-only.
                    _history_rewritten = True
                elif _ancestor_result.returncode >= 128 or _ancestor_result.returncode not in (0, 1):
                    # exit 128 is ambiguous: it fires for BOTH "not a git repo" AND
                    # "real repo but base_sha object is missing/pruned" (GC-prune bypass).
                    # We must disambiguate to FAIL CLOSED on the pruned-object case.
                    #
                    # Step 1: Is this actually a real git repo?
                    _is_real_repo_result = subprocess.run(
                        ["git", "-C", args.worktree, "rev-parse", "--git-dir"],
                        capture_output=True, text=True, timeout=10,
                    )
                    if _is_real_repo_result.returncode != 0:
                        # NOT a real git repo → genuinely plain/non-git directory.
                        # Graceful: fall through with _history_rewritten = False.
                        pass
                    else:
                        # Real git repo. Now check if base_sha object actually exists.
                        # `cat-file -e <sha>^{commit}` exits 0 if the commit object
                        # is present, non-zero if it has been pruned/is invalid.
                        _obj_check_result = subprocess.run(
                            ["git", "-C", args.worktree, "cat-file", "-e",
                             f"{_ov_base_sha}^{{commit}}"],
                            capture_output=True, text=True, timeout=10,
                        )
                        if _obj_check_result.returncode != 0:
                            # FAIL CLOSED: real repo + base_sha object missing.
                            # A set, valid-looking base_sha that has vanished from a
                            # real repo = tampering (GC-prune bypass attempt).
                            _history_rewritten = True
                        else:
                            # Real repo AND base_sha object exists but merge-base
                            # still returned a fatal code — treat as not-ancestor
                            # (fail closed).
                            _history_rewritten = True
                elif _ancestor_result.returncode != 0:
                    # Other non-zero exit (e.g. exit 2 from some git versions for
                    # truly bad refs in a real git repo) — treat as non-ancestor
                    # (fail closed) since we have a real git repo but base_sha is
                    # not reachable.
                    _history_rewritten = True
                else:
                    # base_sha IS an ancestor of HEAD — normal forward commits.
                    # Proceed with the git-diff phase.
                    _git_result = subprocess.run(
                        ["git", "diff", "--name-only", _ov_base_sha],
                        cwd=args.worktree,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    if _git_result.returncode == 0:
                        _ov_diff_files = [
                            f.strip() for f in _git_result.stdout.splitlines() if f.strip()
                        ]
                        for _df in _ov_diff_files:
                            if _is_protected_oracle_path(_df):
                                oracle_paths_touched.append(_df)
        except Exception:
            # Graceful degradation: git unavailable, timeout, etc. → fall back to
            # checksum-only check; never crash oracle-verify.
            # Note: this catches the case where git is simply not available or the
            # directory is not a git repo — NOT treated as tampering (no false positive).
            oracle_paths_touched = []
            _ov_diff_files = []
            _history_rewritten = False

        # ── Phase 3: check_command substitution detection (v46) ──
        # If --check-command is passed and its sha256 differs from the frozen
        # check_command_hash → the command was substituted. Graceful: no frozen
        # hash or no --check-command → false (backward-compat).
        check_command_substituted = False
        _ov_provided_cc = getattr(args, "check_command", None)
        if _ov_provided_cc is not None:
            _frozen_cc_hash = (_ov_job or {}).get("check_command_hash") if _ov_job else None
            if _frozen_cc_hash is None:
                # Try fetching from store in case job was not yet loaded
                if _ov_job is None:
                    _ov_job = _ov_store.get_job(args.job_id)
                _frozen_cc_hash = (_ov_job or {}).get("check_command_hash")
            if _frozen_cc_hash:
                _provided_hash = _hashlib.sha256(_ov_provided_cc.encode("utf-8")).hexdigest()
                if _provided_hash != _frozen_cc_hash:
                    check_command_substituted = True

        # ── Phase 4: check_script_touched detection (v47) ──
        # Extract repo-relative file paths from the FROZEN check_command TEXT (stored on
        # the job at create time — v47 column).  This is the SOLE ground truth: we NEVER
        # read the mutable live brief file, so a worker that edits the brief to remove a
        # script reference cannot defeat this check.
        # (tokens that look like paths AND exist as actual files under the worktree
        # at verification time, or existed in the diff — best-effort false-positive guard:
        # only tokens that match an actual existing file path are considered).
        # If the worker's git diff changed any of them → check_script_touched lists them.
        check_script_touched: list[str] = []
        try:
            if _ov_job is None:
                _ov_job = _ov_store.get_job(args.job_id)
            # Use the frozen TEXT stored on the job (v47).  Fall back to None gracefully
            # for old jobs that pre-date v47 (no false-positive, no crash).
            _frozen_cmd_str: str | None = (_ov_job or {}).get("check_command_text")

            if _frozen_cmd_str and _ov_diff_files:
                # Extract candidate path tokens from the frozen check_command.
                # Heuristic: split on whitespace and shell punctuation; keep tokens
                # that contain a "/" or "." (path-like) AND match an actual existing
                # file under the worktree (false-positive guard: ordinary words don't
                # match actual files).
                import shlex as _shlex
                try:
                    _tokens = _shlex.split(_frozen_cmd_str)
                except ValueError:
                    # Shlex parse failure (e.g. unmatched quotes) → fall back to whitespace split
                    _tokens = _frozen_cmd_str.split()

                _diff_set = set(_ov_diff_files)
                for _tok in _tokens:
                    # Strip leading punctuation (e.g. quotes, commas, equals signs)
                    _tok_clean = _tok.strip("\"'`=;,()[]{}\\")
                    # Only consider tokens that look like file paths: contain "/" or "."
                    # and are not just empty or single chars.
                    if len(_tok_clean) < 2:
                        continue
                    if "/" not in _tok_clean and "." not in _tok_clean:
                        continue
                    # False-positive guard: diff-set membership is the precise signal.
                    # A token is flagged when the worker's git diff TOUCHED it — whether
                    # modified OR deleted.  git diff --name-only includes deleted files,
                    # so a worker that deletes the wrapper script is caught.
                    # The path-shape prefilter above (requires "/" or ".") keeps ordinary
                    # flags/module-names/unchanged references out of the diff lookup;
                    # ordinary short tokens (pytest, -q, -k, test_foo) will not appear
                    # as changed file paths in the worker's diff, so no false-positives.
                    _tok_in_diff = _tok_clean in _diff_set
                    if _tok_in_diff:
                        check_script_touched.append(_tok_clean)
        except Exception:
            # Graceful: never crash oracle-verify
            check_script_touched = []

        tampered = bool(
            changed_paths or missing_paths or oracle_paths_touched
            or check_command_substituted or check_script_touched
            or _history_rewritten
        )
        _p({
            "tampered": tampered,
            "changed_paths": changed_paths,
            "missing_paths": missing_paths,
            "n_oracle": len(frozen_paths),
            "oracle_paths_touched": oracle_paths_touched,
            "check_command_substituted": check_command_substituted,
            "check_script_touched": check_script_touched,
            "history_rewritten": _history_rewritten,
        })
        return 0

    return 2


def _cmd_maintain(args) -> int:
    """Handler for `cub maintain`.

    Autonomous maintenance step — GUARDRAILS (load-bearing):
      - NEVER runs train-reward
      - NEVER promotes a reward model
      - NEVER writes gold (dataset_examples held_out rows unchanged)
      - policy-update touches only policy_value
      - calibrate-confidence stays identity below 10 human-backed held-out pairs
      - Writes only: policy_value (if refit) + confidence_calibration (if fitted) +
        maintenance_state marker

    Flow:
      1. Count backfilled outcomes since last refit.
      2. If >= min_new → run policy-update recompute; update marker.
      3. ALWAYS run calibrate-confidence (self-gated at <10 pairs → identity).
      4. Return JSON summary.
    """
    import time as _time
    from collections import defaultdict as _defaultdict

    db_path = _resolve_review_db(getattr(args, "db", None))
    min_new = getattr(args, "min_new", 5)
    store = Store(db_path)

    # ── 1. Count current backfilled outcomes ──────────────────────────────────
    current_outcome_count = store.count_decision_outcomes()
    mstate = store.get_maintenance_state()
    last_count = mstate.get("last_outcome_count", 0)
    last_refit_at = mstate.get("last_policy_refit_at")
    new_outcomes = max(0, current_outcome_count - last_count)

    # ── 2. Policy refit (bandit) ──────────────────────────────────────────────
    policy_refit = False
    if new_outcomes >= min_new:
        # Recompute policy_value from all decision_log rows with a reward.
        # GUARDRAIL: reads decision_log; writes only policy_value.
        rows = store.list_decision_log()
        rows_with_reward = [r for r in rows if r.get("reward") is not None]
        buckets: dict = _defaultdict(list)
        for r in rows_with_reward:
            key = (r["decision_point"], r["action"])
            buckets[key].append(r["reward"])
        for (dp, action), rewards in buckets.items():
            mean_r = sum(rewards) / len(rewards)
            store.upsert_policy_value(dp, action, mean_r, len(rewards))
        now_ts = _time.time()
        store.set_maintenance_state(
            last_policy_refit_at=now_ts,
            last_outcome_count=current_outcome_count,
        )
        policy_refit = True
    # else: no refit — do NOT advance last_outcome_count so trickle accumulates
    # across calls until the total since the last actual refit crosses K.

    # ── 3. Calibrate confidence (self-gated; safe to call every time) ─────────
    # Pull gold examples: held_out=1, graded_by=human, human_competence=backed
    # GUARDRAIL: reads dataset_examples; writes only confidence_calibration.
    gold_rows = store.list_dataset_examples(
        graded_by="human", held_out=1, human_competence="backed"
    )
    pairs = []
    for row in gold_rows:
        conf = row.get("reviewer_confidence")
        rev_state = row.get("reviewer_state")
        human_label = row.get("human_label")
        if conf is None or rev_state is None or human_label is None:
            continue
        correct = 1 if rev_state == human_label else 0
        pairs.append((float(conf), correct))

    gold_n = len(gold_rows)

    if len(pairs) < 10:
        # Self-gate: identity below 10 backed pairs — no write to confidence_calibration
        calibrator_str = "identity"
        calibrator_active = False
    else:
        # Fit calibrator and write to confidence_calibration (GUARDRAIL: no gold write)
        bins = 10
        ece_before = _ece(pairs, bins=bins)
        platt_params = _fit_platt(pairs)
        iso_params = _fit_isotonic(pairs)
        platt_pairs = [(_apply_calibration("platt", platt_params, c), y) for c, y in pairs]
        iso_pairs = [(_apply_calibration("isotonic", iso_params, c), y) for c, y in pairs]
        ece_platt = _ece(platt_pairs, bins=bins)
        ece_iso = _ece(iso_pairs, bins=bins)
        if ece_platt <= ece_iso:
            chosen_method = "platt"
            chosen_params = platt_params
            ece_after = ece_platt
        else:
            chosen_method = "isotonic"
            chosen_params = iso_params
            ece_after = ece_iso
        store.set_confidence_calibration(
            method=chosen_method,
            params=json.dumps(chosen_params),
            ece_before=ece_before,
            ece_after=ece_after,
            n=len(pairs),
        )
        calibrator_str = chosen_method
        calibrator_active = True

    # ── 4. Count policy_value rows (for summary) ──────────────────────────────
    policy_values = store.list_policy_values()
    policy_value_n = len(policy_values)

    _p({
        "policy_refit": policy_refit,
        "new_outcomes": new_outcomes,
        "calibrator": calibrator_str,
        "gold_n": gold_n,
        "calibrator_active": calibrator_active,
        "policy_value_n": policy_value_n,
    })
    return 0


def _cmd_train_reward(store, args) -> int:
    """Handler for `cub train-reward`.

    Data-gated: refuses to train unless finetune-readiness passes (>=20
    graded+adjudicated rows AND agreement>=0.85), unless --force is given.
    Graceful: returns a non-training result dict when sklearn/numpy absent.
    """
    import uuid

    # --- graceful: check ml deps first ---
    from .embed import ml_available as _ml_available
    ml_ok = _ml_available()

    # Try importing sklearn early to detect absence
    try:
        import sklearn  # noqa: F401
        import numpy  # noqa: F401
        sklearn_ok = True
    except ImportError:
        sklearn_ok = False

    if not sklearn_ok:
        _p({"trained": False, "reason": "ml deps not installed"})
        return 0

    # --- data gate: finetune-readiness check ---
    ft_slice = store.agreement_finetune_slice()
    n_ft = ft_slice["n"]
    agreement = ft_slice["agreement"]
    reasons = []
    if agreement is None or n_ft == 0:
        reasons.append("no graded/adjudicated held-out gold yet")
    else:
        if n_ft < FINETUNE_MIN_GOLD:
            reasons.append(f"insufficient gold: {n_ft} < {FINETUNE_MIN_GOLD}")
        if agreement < FINETUNE_AGREEMENT_THRESHOLD:
            reasons.append(f"agreement {agreement} < {FINETUNE_AGREEMENT_THRESHOLD}")

    ready = (
        agreement is not None
        and agreement >= FINETUNE_AGREEMENT_THRESHOLD
        and n_ft >= FINETUNE_MIN_GOLD
    )

    if not ready and not args.force:
        _p({"trained": False, "reason": "; ".join(reasons) if reasons else "not ready"})
        return 0

    # --- pull reward rows (graded+adjudicated certified only) ---
    all_rows = store.reward_rows()
    train_rows = [r for r in all_rows if r.get("certified")]

    if not train_rows:
        _p({"trained": False, "reason": "no certified rows available for training"})
        return 0

    # --- optionally embed ---
    embedder = None
    if ml_ok:
        from .embed import embed as _embed_fn
        embedder = _embed_fn

    # --- train ---
    from .reward import train_reward_model as _train
    try:
        result = _train(train_rows, embedder=embedder)
    except Exception as exc:
        _p({"trained": False, "reason": f"training failed: {exc}"})
        return 0

    # --- persist ---
    model_id = str(uuid.uuid4())
    store.add_reward_model(
        id=model_id,
        model_blob=result["model"],
        n=result["n"],
        feature_dim=result["feature_dim"],
        train_accuracy=result["train_accuracy"],
        status="trained",
    )

    _p({
        "trained": True,
        "id": model_id,
        "n": result["n"],
        "feature_dim": result["feature_dim"],
        "train_accuracy": result["train_accuracy"],
    })
    return 0


def _cmd_reward_eval(store, args) -> int:
    """Handler for `cub reward-eval`.

    Evaluate a trained reward model on a HELD-OUT slice of the gold.
    The held-out split is deterministic: we use rows with held_out=1 that are
    graded_by=human and human_competence=backed.

    Graceful: if ml/sklearn absent, returns {available: false, reason}.
    Stores eval metrics on the model row.
    """
    # Graceful: check sklearn availability
    try:
        import sklearn  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        _p({"available": False, "reason": "ml deps not installed (skipif [ml] not installed)"})
        return 0

    from .embed import ml_available as _ml_available
    ml_ok = _ml_available()

    # --- resolve model ---
    model_id = getattr(args, "model_id", None)
    if model_id:
        model_row = store.get_reward_model(model_id)
        if model_row is None:
            _p({"available": False, "reason": f"model not found: {model_id}"})
            return 0
    else:
        # Use the most recently created trained model
        all_models = store.list_reward_models()
        trained = [m for m in all_models if m.get("status") in ("trained", "promoted")]
        if not trained:
            _p({"available": False, "reason": "no trained model found"})
            return 0
        model_row = trained[0]  # list is ordered by created_at DESC
        model_id = model_row["id"]

    model_blob = model_row.get("model_blob")
    if not model_blob:
        _p({"available": False, "reason": "model_blob missing for model " + model_id})
        return 0

    # --- fetch held-out gold ---
    gold = store.list_dataset_examples(
        graded_by="human",
        held_out=1,
        human_competence="backed",
    )
    if not gold:
        _p({"available": False, "reason": "no held-out gold examples found"})
        return 0

    # Build reward_rows for the held-out examples (need independence signals too)
    # We use reward_rows() which already computes independence stats; then
    # filter to the held-out backed human-graded subset.
    held_out_ids = {ex["id"] for ex in gold}
    all_reward_rows = store.reward_rows()
    held_out_rows = [r for r in all_reward_rows if r.get("id") in held_out_ids]

    if not held_out_rows:
        _p({"available": False, "reason": "no held-out reward rows found"})
        return 0

    # --- optionally embed ---
    embedder = None
    if ml_ok:
        from .embed import embed as _embed_fn
        embedder = _embed_fn

    # --- predict on each held-out row ---
    from .reward import predict as _predict

    ece_pairs = []
    brier_pairs = []
    n_correct = 0
    n_total = 0

    for row in held_out_rows:
        truth_label = row.get("label")  # 'pass' or 'fail'
        if truth_label not in ("pass", "fail"):
            continue

        try:
            pred = _predict(model_blob, row, embedder=embedder)
        except Exception:
            continue

        verdict = pred["verdict"]
        confidence = pred["confidence"]
        correct = 1 if verdict == truth_label else 0

        n_total += 1
        n_correct += correct
        ece_pairs.append((confidence, correct))
        brier_pairs.append((confidence, correct))

    if n_total == 0:
        _p({"available": False, "reason": "no evaluable held-out rows (missing labels)"})
        return 0

    agreement = n_correct / n_total
    ece_val = _ece(ece_pairs)
    brier_val = _brier(brier_pairs)

    # --- persist eval metrics ---
    store.set_reward_model_eval(model_id, agreement, ece_val, brier_val, n_total)

    _p({
        "model_id": model_id,
        "agreement": agreement,
        "ece": ece_val,
        "brier": brier_val,
        "n": n_total,
    })
    return 0


def _cmd_reward_promote(store, args) -> int:
    """Handler for `cub reward-promote`.

    LOAD-BEARING GATE: promotes a trained reward model ONLY if its eval metrics
    pass the thresholds. A model that fails the gate is set to 'rejected' and
    NEVER promoted. No exceptions.

    Returns {promoted: bool, reason: str, agreement: float|None, ece: float|None}.
    """
    model_id = args.model_id
    min_agreement = args.min_agreement
    max_ece = args.max_ece

    model_row = store.get_reward_model(model_id)
    if model_row is None:
        _p({"promoted": False, "reason": f"model not found: {model_id}",
            "agreement": None, "ece": None})
        return 0

    # Read eval metrics from the model row
    agreement = model_row.get("eval_agreement")
    ece = model_row.get("eval_ece")

    if agreement is None or ece is None:
        _p({
            "promoted": False,
            "reason": "model has not been evaluated yet — run cub reward-eval first",
            "agreement": agreement,
            "ece": ece,
        })
        return 0

    # --- LOAD-BEARING GATE ---
    reasons = []
    if agreement < min_agreement:
        reasons.append(f"agreement {agreement:.4f} < min_agreement {min_agreement}")
    if ece > max_ece:
        reasons.append(f"ece {ece:.4f} > max_ece {max_ece}")

    if reasons:
        # Gate failed — set to rejected, never promote
        store.set_reward_model_status(model_id, "rejected")
        _p({
            "promoted": False,
            "reason": "; ".join(reasons),
            "agreement": agreement,
            "ece": ece,
        })
        return 0

    # Gate passed — demote any prior promoted model to archived, then promote this one
    store.demote_promoted_reward_models(except_id=model_id)
    store.set_reward_model_status(model_id, "promoted")

    _p({
        "promoted": True,
        "reason": "passed gate",
        "agreement": agreement,
        "ece": ece,
    })
    return 0


def _cmd_reward_predict(store, args) -> int:
    """Handler for `cub reward-predict`.

    TRIAGE ONLY — NEVER auto-accepts. Returns an iteration-0 prediction using
    the current promoted reward model (if any) and [ml] (if installed).

    Safety contract:
      - If no promoted model OR [ml] absent → {available: false, reason} — graceful no-op.
      - If a promoted model exists AND ml_available → predict and return verdict + confidence.
      - Confidence is calibrated via the T1 calibrator if one is fitted.
      - The caller MUST NOT use this to auto-accept or auto-reject. This is a triage signal
        only. The prose reviewer, critic, and human gates remain authoritative.
    """
    from .embed import ml_available as _ml_available
    ml_ok = _ml_available()

    if not ml_ok:
        _p({"available": False, "reason": "ml deps not installed"})
        return 0

    # Check for promoted model
    model_row = store.get_active_reward_model()
    if model_row is None:
        _p({"available": False, "reason": "no promoted reward model"})
        return 0

    model_blob = model_row.get("model_blob")
    if not model_blob:
        _p({"available": False, "reason": "promoted model has no model_blob"})
        return 0

    model_id = model_row["id"]

    # --- predict ---
    from .embed import embed as _embed_fn
    from .reward import predict as _predict

    row = {
        "task_context": args.task_context,
        "artifact": args.artifact,
        # Provide neutral defaults for structured signals not available at predict time
        "reviewer_confidence": None,
        "independent_n": None,
        "weighted_convergence": None,
        "provenance": None,
    }

    try:
        pred = _predict(model_blob, row, embedder=_embed_fn)
    except Exception as exc:
        _p({"available": False, "reason": f"prediction failed: {exc}"})
        return 0

    verdict = pred["verdict"]
    confidence = pred["confidence"]

    # Apply T1 calibrator if fitted
    cal_row = store.get_confidence_calibration()
    if cal_row is not None:
        method = cal_row.get("method")
        params = cal_row.get("params")
        confidence = _apply_calibration(method, params, confidence)

    _p({
        "available": True,
        "verdict": verdict,
        "confidence": float(confidence),
        "model_id": model_id,
    })
    return 0


def build_briefing(store, project=None, activity_store=None,
                   _now_dow=None, _now_bucket=None,
                   review_store=None) -> dict:
    """Build the structured briefing dict shared by `cub briefing` and the /inbox dashboard route.

    Args:
        store:          an overseer.store.Store instance.
        project:        optional project name; if given, session next_action is included.
        activity_store: optional separate activity Store (home-level activity DB).
                        When None, no patterns block is included.
        _now_dow:       override current day-of-week name (for testing).
        _now_bucket:    override current hour-bucket name (for testing).
        review_store:   optional Store instance for the global review DB (learning data).
                        When None, learning_readiness block is empty (backward-compat).

    Returns:
        dict with keys: needs_you, needs_you_count, could_do_next, could_do_count,
                        health, programs, finetune, weakness_clusters, patterns,
                        learning_readiness.
    """
    # ── needs_you items ──────────────────────────────────────────────────────
    needs_you = []

    # Escalated jobs
    escalated = store.list_jobs(status="escalated")
    if escalated:
        needs_you.append({
            "kind": "escalated_jobs",
            "summary": "Jobs escalated — need human decision",
            "count": len(escalated),
        })

    # Pending crosscheck adjudications (disagreements + unadjudicated)
    pending_cc = store.list_crosscheck(disagreements_only=True, unadjudicated_only=True)
    if pending_cc:
        needs_you.append({
            "kind": "pending_crosscheck",
            "summary": "Crosscheck disagreements awaiting adjudication",
            "count": len(pending_cc),
        })

    # Pending-audit dataset examples
    pending_audit = store.list_dataset_examples(audit_status="pending_audit")
    if pending_audit:
        needs_you.append({
            "kind": "pending_audit",
            "summary": "Dataset examples pending human audit",
            "count": len(pending_audit),
        })

    # Reviewable iterations (need human feedback)
    reviewable = store.list_reviewable()
    if reviewable:
        needs_you.append({
            "kind": "reviewable_iters",
            "summary": "Iterations awaiting human review/feedback",
            "count": len(reviewable),
        })

    # Undistilled feedback
    undistilled = store.list_feedback(only_undistilled=True)
    if undistilled:
        needs_you.append({
            "kind": "undistilled_feedback",
            "summary": "Feedback not yet distilled into principles",
            "count": len(undistilled),
        })

    # Surfaced probes
    surfaced_probes = store.list_probes(status="surfaced")
    if surfaced_probes:
        needs_you.append({
            "kind": "surfaced_probes",
            "summary": "Probes surfaced for human grading",
            "count": len(surfaced_probes),
        })

    # Open data requests — research branches paused awaiting a dataset/API key
    open_data_requests = store.list_data_requests(status="open")
    if open_data_requests:
        # Summarise the unique sources requested
        sources = sorted({r["source"] for r in open_data_requests if r.get("source")})
        source_str = ", ".join(sources[:3]) + ("..." if len(sources) > 3 else "")
        needs_you.append({
            "kind": "data_request",
            "summary": f"Research branches paused awaiting data/API access: {source_str}",
            "count": len(open_data_requests),
        })

    # Metric drift — check agreement regression across recent snapshots
    snaps = store.list_snapshots(limit=5)
    if len(snaps) >= 2:
        agr_vals = [s.get("agreement") for s in snaps if s.get("agreement") is not None]
        drifting, drift_reason = _drift(agr_vals, 0.05)
        if drifting:
            needs_you.append({
                "kind": "metric_drift",
                "summary": f"Metric regression detected: {drift_reason}",
                "count": 1,
            })

    # Catch-rate drift — check true_catch_rate regression across recent catch snapshots
    catch_snaps = store.list_catch_snapshots(limit=5)
    if len(catch_snaps) >= 2:
        catch_vals = [s.get("true_catch_rate") for s in catch_snaps
                      if s.get("true_catch_rate") is not None]
        catch_drifting, catch_reason = _drift(catch_vals, 0.05)
        if catch_drifting:
            needs_you.append({
                "kind": "verification_catch_drift",
                "summary": f"Verification catch-rate regression: {catch_reason}",
                "count": 1,
            })

    # Program reviews — each active/converged/done program at a review boundary
    _PROGRAM_SURFACE_STATUSES = {"active", "converged", "done"}
    active_programs = [
        p for p in store.list_programs()
        if (p.get("status") or "active") in _PROGRAM_SURFACE_STATUSES
    ]
    for prog in active_programs:
        pid = prog.get("program_id", "")
        spent = prog.get("spent_subquestions") or 0
        budget = prog.get("budget_max_subquestions")
        open_qs = prog.get("open_questions") or []
        status_str = prog.get("status", "")

        # Determine if at review boundary (Touchpoint B)
        at_budget = budget is not None and spent >= budget
        prog_jobs = store.list_jobs_by_program(pid)
        running_statuses = {"running", "ready"}
        has_active_jobs = any(j.get("status") in running_statuses for j in prog_jobs)
        stalled = bool(open_qs) and not has_active_jobs
        converged = status_str in ("converged", "done")
        needs_review = at_budget or stalled or converged

        if needs_review:
            if at_budget:
                why = f"budget reached ({spent}/{budget} subquestions)"
            elif converged:
                why = f"status={status_str}"
            else:
                why = f"{len(open_qs)} open questions, no active jobs"
            question_or_field = prog.get("question") or prog.get("field") or pid
            needs_you.append({
                "kind": "program_review",
                "summary": f"Program '{question_or_field}' needs review: {why}",
                "count": 1,
                "program_id": pid,
            })

    needs_you_count = sum(item["count"] for item in needs_you)

    # ── could_do_next items ───────────────────────────────────────────────────
    could_do_next = []

    # Ready jobs (portfolio)
    ready = store.ready_jobs(batch_id=None)
    if ready:
        could_do_next.append({
            "kind": "ready_jobs",
            "summary": f"Jobs ready to run: {', '.join(ready[:5])}{'...' if len(ready) > 5 else ''}",
            "count": len(ready),
            "job_ids": ready,
        })

    # Session next_action (if project given)
    if project:
        state = store.get_session_state(project)
        if state and state.get("next_action"):
            could_do_next.append({
                "kind": "session_next_action",
                "summary": state["next_action"],
                "count": 1,
                "project": project,
            })

    could_do_count = len(could_do_next)

    # ── health ────────────────────────────────────────────────────────────────
    snap_metrics = _compute_snapshot_metrics(store, review_store=review_store)
    health = {
        "agreement": snap_metrics["agreement"],
        "audit_rate": snap_metrics["audit_rate"],
        "critic_value_rate": snap_metrics["critic_value_rate"],
        "memory_count": snap_metrics["memory_count"],
        "verification_catch_rate": store.verification_efficacy()["true_catch_rate"],
    }

    # System-readiness sub-block (shared _doctor_report, never drifts from doctor).
    try:
        sys_report = _doctor_report(store._db_path)
        health["system"] = {
            "python_ok": sys_report["python_ok"],
            "cub_on_path": sys_report["cub_on_path"],
            "git_available": sys_report["git_available"],
            "db_writable": sys_report["db_writable"],
            "db_is_shared_fallback": sys_report["db_is_shared_fallback"],
            "ok": sys_report["ok"],
        }
    except Exception:
        health["system"] = {"ok": None}  # fail-safe: never crash build_briefing

    # Trend direction if ≥2 snapshots
    if len(snaps) >= 2:
        agr_vals_all = [s.get("agreement") for s in snaps if s.get("agreement") is not None]
        if len(agr_vals_all) >= 2:
            delta = agr_vals_all[-1] - agr_vals_all[0]
            if delta > 0:
                health["trend"] = "improving"
            elif delta < 0:
                health["trend"] = "declining"
            else:
                health["trend"] = "stable"
        else:
            health["trend"] = "unknown"
    else:
        health["trend"] = "unknown"

    # ── programs section ─────────────────────────────────────────────────────
    programs = []
    for prog in active_programs:
        pid = prog.get("program_id", "")
        spent = prog.get("spent_subquestions") or 0
        budget = prog.get("budget_max_subquestions")
        open_qs = prog.get("open_questions") or []
        findings = prog.get("findings") or []

        at_budget = budget is not None and spent >= budget
        prog_jobs = store.list_jobs_by_program(pid)
        jobs_running = sum(1 for j in prog_jobs if j.get("status") == "running")
        jobs_paused_awaiting_data = sum(1 for j in prog_jobs if j.get("status") == "paused_awaiting_data")
        running_statuses = {"running", "ready"}
        has_active_jobs = any(j.get("status") in running_statuses for j in prog_jobs)
        stalled = bool(open_qs) and not has_active_jobs
        status_str = prog.get("status", "")
        converged = status_str in ("converged", "done")
        prog_needs_review = at_budget or stalled or converged

        programs.append({
            "program_id": pid,
            "question": prog.get("question") or prog.get("field") or pid,
            "status": status_str,
            "open_questions_count": len(open_qs),
            "findings_count": len(findings),
            "spent_subquestions": spent,
            "budget_max_subquestions": budget,
            "jobs_running": jobs_running,
            "jobs_paused_awaiting_data": jobs_paused_awaiting_data,
            "needs_review": prog_needs_review,
        })

    # ── finetune readiness ───────────────────────────────────────────────────────
    ft_slice = store.agreement_finetune_slice()
    ft_ready = (
        ft_slice["agreement"] is not None
        and ft_slice["agreement"] >= FINETUNE_AGREEMENT_THRESHOLD
        and ft_slice["n"] >= FINETUNE_MIN_GOLD
    )
    finetune = {
        "ready": ft_ready,
        "agreement": ft_slice["agreement"],
        "n": ft_slice["n"],
    }

    # ── weakness_clusters ─────────────────────────────────────────────────────
    # Run error clustering; surface top 2-3 clusters when ML is available and
    # there are enough failures.  Always backward-compat (empty when unavailable).
    from .embed import ml_available as _wc_ml_available
    weakness_clusters: list[dict] = []
    if _wc_ml_available():
        try:
            ec = error_clusters(store, k=None, source="all")
            if ec.get("available") and ec.get("clusters"):
                top_clusters = ec["clusters"][:3]
                weakness_clusters = [
                    {
                        "cluster_id": c["cluster_id"],
                        "size": c["size"],
                        "representative_text": c["representative_text"],
                    }
                    for c in top_clusters
                ]
                # Surface the largest cluster as a needs_you insight
                largest = top_clusters[0]
                rep = largest["representative_text"]
                rep_short = rep[:80] + "..." if len(rep) > 80 else rep
                needs_you.append({
                    "kind": "systematic_weakness",
                    "summary": f"systematic weakness: {rep_short} ({largest['size']} cases)",
                    "count": largest["size"],
                })
                needs_you_count += largest["size"]
        except Exception:
            # Never crash build_briefing due to ML errors
            weakness_clusters = []

    # ── patterns (O4) ────────────────────────────────────────────────────────
    # Surface the top temporal pattern relevant to NOW + a velocity hint.
    # Uses the activity_store if provided; always backward-compat (empty when absent).
    patterns_block: dict = {}
    if activity_store is not None:
        try:
            from .patterns import (
                compute_patterns as _cp,
                top_temporal_for_now as _ttfn,
                top_velocity_hint as _tvh,
            )
            _events = activity_store.list_activity_events()
            _computed = _cp(_events, min_support=3)
            _top_temp = _ttfn(_computed, now_dow=_now_dow, now_bucket=_now_bucket)
            _top_vel = _tvh(_computed)

            proactive_line: str | None = None
            if _top_temp is not None:
                proactive_line = _top_temp.get("description")

            velocity_hint: str | None = None
            if _top_vel is not None:
                velocity_hint = _top_vel.get("description")

            patterns_block = {
                "status": _computed.get("status", "still learning"),
                "proactive_line": proactive_line,
                "velocity_hint": velocity_hint,
                "temporal": _computed.get("temporal", []),
                "sequential": _computed.get("sequential", []),
                "velocity": _computed.get("velocity", []),
            }
        except Exception:
            # Never crash build_briefing due to patterns errors
            patterns_block = {}

    # ── learning-readiness (P3 — from global review DB) ──────────────────────
    # Read from review_store if provided; empty/backward-compat if absent.
    # GUARDRAIL: read-only; never writes gold or trains reward model.
    learning_readiness: dict = {}
    if review_store is not None:
        try:
            # gold_n: count of human-backed held-out pairs in the review DB
            _lr_gold_rows = review_store.list_dataset_examples(
                graded_by="human", held_out=1, human_competence="backed"
            )
            _lr_gold_n = len(_lr_gold_rows)
            # calibrator_active: a fitted calibrator row exists (not just identity)
            _lr_cal = review_store.get_confidence_calibration()
            _lr_cal_active = _lr_cal is not None and _lr_cal.get("method") not in (None, "identity")
            # reward_ready: gold_n >= FINETUNE_MIN_GOLD (threshold from train-reward)
            _lr_reward_ready = _lr_gold_n >= FINETUNE_MIN_GOLD
            # policy_value_n: total decision rows in policy_value table
            _lr_pv = review_store.list_policy_values()
            _lr_pv_n = len(_lr_pv)
            # pending_audit_count: items in the grading queue (not yet human-graded)
            _lr_pending = review_store.list_dataset_examples(audit_status="pending_audit")
            _lr_pending_n = len(_lr_pending)
            learning_readiness = {
                "gold_n": _lr_gold_n,
                "calibrator_active": _lr_cal_active,
                "reward_ready": _lr_reward_ready,
                "policy_value_n": _lr_pv_n,
                "pending_audit_count": _lr_pending_n,
            }
        except Exception:
            # Never crash build_briefing due to learning-readiness errors
            learning_readiness = {}

    return {
        "needs_you": needs_you,
        "needs_you_count": needs_you_count,
        "could_do_next": could_do_next,
        "could_do_count": could_do_count,
        "health": health,
        "programs": programs,
        "finetune": finetune,
        "weakness_clusters": weakness_clusters,
        "patterns": patterns_block,
        "learning_readiness": learning_readiness,
    }


def _cmd_briefing(store, args) -> int:
    """Compute and display a structured briefing of cub state."""
    project = getattr(args, "project", None)

    # O4: wire in the home-level activity store so the patterns block is populated.
    # Fail-safe: if the DB doesn't exist / is empty / errors → pass None so
    # build_briefing falls back to empty patterns (briefing must never crash).
    act_store = None
    _now_dow = None
    _now_bucket = None
    try:
        from datetime import datetime as _dt, timezone as _tz
        from .patterns import _DOW_NAMES as _dn, _hour_bucket as _hb
        _act_db = _resolve_activity_db()
        if os.path.exists(_act_db):
            act_store = Store(_act_db)
            _now = _dt.now(tz=_tz.utc)
            _now_dow = _dn[_now.weekday()]
            _now_bucket = _hb(_now.hour)
    except Exception:
        act_store = None
        _now_dow = None
        _now_bucket = None

    # P3: wire in the global review store for learning-readiness block.
    # Fail-safe: if absent/errors → pass None (backward-compat; never crashes).
    rev_store = None
    try:
        _rev_db = _resolve_review_db()
        if os.path.exists(_rev_db):
            rev_store = Store(_rev_db)
    except Exception:
        rev_store = None

    result = build_briefing(store, project=project,
                            activity_store=act_store,
                            _now_dow=_now_dow, _now_bucket=_now_bucket,
                            review_store=rev_store)

    needs_you = result["needs_you"]
    needs_you_count = result["needs_you_count"]
    could_do_next = result["could_do_next"]
    could_do_count = result["could_do_count"]
    health = result["health"]

    if args.as_json:
        _p(result)
    else:
        # Short scannable text block
        agr_str = f"{health['agreement']:.2f}" if health["agreement"] is not None else "n/a"
        headline_parts = []
        if needs_you_count > 0:
            headline_parts.append(f"{needs_you_count} need you")
        if could_do_count > 0:
            ready_jobs_item = next((i for i in could_do_next if i["kind"] == "ready_jobs"), None)
            rcount = ready_jobs_item["count"] if ready_jobs_item else 0
            if rcount:
                headline_parts.append(f"{rcount} ready")
        headline_parts.append(f"agreement={agr_str}")

        icon = "⚠" if needs_you_count > 0 else "✓"
        print(f"{icon} " + " · ".join(headline_parts))

        if needs_you:
            print("NEEDS YOU:")
            for item in needs_you:
                print(f"  [{item['kind']}] {item['summary']} (n={item['count']})")
        if could_do_next:
            print("COULD DO NEXT:")
            for item in could_do_next:
                print(f"  [{item['kind']}] {item['summary']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
