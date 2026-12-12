# Reviewer Intelligence v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the evaluator learn from the user's feedback over time — a teach-and-measure substrate (rubric of distilled principles, confidence/needs-review, a review→learn loop, a human-labeled gold set with an agreement metric) plus synthetic amplification.

**Architecture:** Extend the SQLite `Store` with principles/feedback/gold_items tables and enriched iteration columns. The evaluator loads active principles into its review prompt and now returns a `confidence` + the principle ids it applied. New pure-ish modules — `rubric.py` (format principles for the prompt + dedupe), `learning.py` (distill feedback→principle, amplify→synthetic principles), `goldset.py` (build gold items, score agreement) — sit on top of `Store` + the existing injectable `ClaudeBackend`. New CLI commands (`review`, `feedback`, `learn`, `eval-reviewer`) drive the loop. Every LLM call routes through `ClaudeBackend.run_oneshot`, so all tests stay offline with a fake backend.

**Tech Stack:** Python 3.11+, stdlib `sqlite3`/`json`/`uuid`/`argparse`, existing `overseer` package, `pytest`. Repo: `C-U-B/` (repo root) (venv `.venv`; tests `.venv/bin/python -m pytest -q`).

## Global Constraints

- Spec: `docs/superpowers/specs/2026-06-18-reviewer-intelligence-design.md`. v1 = components 1–5 + amplification; deferred items in the spec stay out.
- **Three principle domains, exact strings:** `bad-guardrail`, `stop-gate`, `quality-tier`.
- **Synthetic data NEVER enters `gold_items`** (measurement stays human-labeled). Amplification writes principles with `is_synthetic=1` only.
- **Objective-check gate unchanged:** a non-zero `check_command` exit returns `fail` with no model call, `confidence=1.0`, `applied_principles=[]`.
- `CONFIDENCE_THRESHOLD = 0.6`; `needs_review = 1` when `confidence < CONFIDENCE_THRESHOLD`.
- No API key: all LLM calls go through `ClaudeBackend.run_oneshot`; tests inject a fake backend (offline, no `claude-agent-sdk` needed). Commit after each task and `git push origin main`.
- Backward compatibility: new `Verdict` fields and new `add_iteration`/`evaluate` params get defaults so the existing 36 tests keep passing.

## Shared shapes (agreed across tasks)
- Principle dict: `{"id": str, "text": str, "domain": str, "source_feedback_id": str|None, "is_synthetic": int(0/1), "status": "active"|"retired", "created_at": float}`.
- Feedback dict: `{"id": str, "job_id": str, "n": int, "human_verdict": "pass"|"fail", "note": str, "structured_scores": dict|None, "distilled": int(0/1), "created_at": float}`.
- Gold item dict: `{"id": str, "job_id": str, "n": int, "human_verdict": str, "source_feedback_id": str, "created_at": float}` (artifact/context are read by joining to `iterations`/`jobs`).
- `Verdict` (extended): `result, revision_instructions, check_passed, check_output, confidence: float = 1.0, applied_principles: list[str] = []`.

## File structure
- `overseer/store.py` — MODIFY: add iteration columns (`confidence`, `needs_review`, `applied_principles`, `diff`); add tables + CRUD for principles/feedback/gold_items; `list_reviewable`.
- `overseer/rubric.py` — NEW: `format_principles`, `normalize`, `is_duplicate`.
- `overseer/evaluator.py` — MODIFY: extract `review_artifact`; enrich `Verdict`; accept/inject principles; return confidence + applied_principles.
- `overseer/orchestrator.py` — MODIFY: load active principles, persist enriched verdict + diff.
- `overseer/learning.py` — NEW: `distill`, `amplify`.
- `overseer/goldset.py` — NEW: `gold_from_feedback`, `score_agreement`.
- `overseer/cli.py` — MODIFY: `review`, `feedback`, `learn`, `eval-reviewer`.
- Tests alongside each in `tests/`.

---

### Task 1: Store schema + CRUD for the substrate

**Files:**
- Modify: `overseer/store.py`
- Test: `tests/test_store_reviewer.py`

**Interfaces:**
- Consumes: existing `Store` (`overseer/store.py`).
- Produces:
  - `add_iteration(self, job_id, n, worker_report, verdict, verdict_detail, commit_sha, confidence=1.0, needs_review=0, applied_principles=None, diff="")` — `applied_principles` stored as JSON; `get_iterations`/`latest_iteration` rows include `confidence, needs_review, applied_principles (json str), diff`.
  - `add_principle(self, principle_id, text, domain, source_feedback_id=None, is_synthetic=0)` ; `list_active_principles(self) -> list[dict]` (status `active`, order by created_at); `retire_principle(self, principle_id)`.
  - `add_feedback(self, feedback_id, job_id, n, human_verdict, note="", structured_scores=None)` (json-encodes scores; `distilled=0`); `list_feedback(self, only_undistilled=False) -> list[dict]`; `mark_feedback_distilled(self, feedback_id)`.
  - `add_gold_item(self, gold_id, job_id, n, human_verdict, source_feedback_id)` ; `list_gold_items(self) -> list[dict]`.
  - `list_reviewable(self) -> list[dict]` — iterations with no feedback row yet, joined to jobs (`goal`), ordered `needs_review DESC, created_at ASC`; each row has `job_id, n, verdict, confidence, needs_review, goal`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_store_reviewer.py
from overseer.store import Store


def _store(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "build X", "/wt", "br", "sha", 5)
    return s


def test_enriched_iteration_roundtrip(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0",
                    confidence=0.4, needs_review=1, applied_principles=["p1", "p2"], diff="a diff")
    it = s.latest_iteration("j1")
    assert it["confidence"] == 0.4 and it["needs_review"] == 1 and it["diff"] == "a diff"
    assert it["applied_principles"] == '["p1", "p2"]'


def test_iteration_defaults_backward_compatible(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0")  # old-style call
    it = s.latest_iteration("j1")
    assert it["confidence"] == 1.0 and it["needs_review"] == 0 and it["diff"] == ""


def test_principles_crud(tmp_path):
    s = _store(tmp_path)
    s.add_principle("p1", "incomplete error handling is not done", "stop-gate", source_feedback_id="f1")
    s.add_principle("p2", "syn variant", "stop-gate", is_synthetic=1)
    active = s.list_active_principles()
    assert {p["id"] for p in active} == {"p1", "p2"}
    assert next(p for p in active if p["id"] == "p2")["is_synthetic"] == 1
    s.retire_principle("p1")
    assert {p["id"] for p in s.list_active_principles()} == {"p2"}


def test_feedback_and_distilled_flag(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0")
    s.add_feedback("f1", "j1", 0, "pass", note="actually fine", structured_scores={"correctness": 5})
    assert [f["id"] for f in s.list_feedback(only_undistilled=True)] == ["f1"]
    fb = s.list_feedback()[0]
    assert fb["human_verdict"] == "pass" and fb["structured_scores"] == {"correctness": 5}
    s.mark_feedback_distilled("f1")
    assert s.list_feedback(only_undistilled=True) == []


def test_gold_items_crud(tmp_path):
    s = _store(tmp_path)
    s.add_gold_item("g1", "j1", 0, "pass", "f1")
    assert [g["id"] for g in s.list_gold_items()] == ["g1"]


def test_list_reviewable_pins_needs_review_and_excludes_reviewed(tmp_path):
    s = _store(tmp_path)
    s.add_iteration("j1", 0, "rep", "pass", "ok", "sha0", confidence=0.9, needs_review=0)
    s.add_iteration("j1", 1, "rep", "fail", "x", "sha1", confidence=0.3, needs_review=1)
    rows = s.list_reviewable()
    assert [r["n"] for r in rows] == [1, 0]  # needs_review pinned first
    s.add_feedback("f1", "j1", 1, "fail")
    assert [r["n"] for r in s.list_reviewable()] == [0]  # reviewed one drops out
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_store_reviewer.py -q`
Expected: FAIL — new params/methods don't exist.

- [ ] **Step 3: Implement**

In `overseer/store.py`: extend `_SCHEMA` and add methods.

```python
# add to _SCHEMA (new columns on iterations + new tables)
#   ALTER not needed — iterations is created fresh; add columns to its CREATE TABLE:
#     confidence REAL NOT NULL DEFAULT 1.0,
#     needs_review INTEGER NOT NULL DEFAULT 0,
#     applied_principles TEXT NOT NULL DEFAULT '[]',
#     diff TEXT NOT NULL DEFAULT ''
# plus these tables:
_SCHEMA_ADDITIONS = """
CREATE TABLE IF NOT EXISTS principles (
    id TEXT PRIMARY KEY, text TEXT NOT NULL, domain TEXT NOT NULL,
    source_feedback_id TEXT, is_synthetic INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL, n INTEGER NOT NULL,
    human_verdict TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    structured_scores TEXT, distilled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS gold_items (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL, n INTEGER NOT NULL,
    human_verdict TEXT NOT NULL, source_feedback_id TEXT NOT NULL, created_at REAL NOT NULL);
"""
```

Add the four columns to the existing `iterations` `CREATE TABLE` in `_SCHEMA`, append `_SCHEMA_ADDITIONS` to the schema executed in `__init__` (existing Task-1 split-statement migration loop handles them), then:

```python
import json  # already imported in module? ensure present

def add_iteration(self, job_id, n, worker_report, verdict, verdict_detail, commit_sha,
                  confidence=1.0, needs_review=0, applied_principles=None, diff=""):
    with self._connect() as conn:
        conn.execute(
            "INSERT INTO iterations (job_id, n, worker_report, verdict, verdict_detail, commit_sha,"
            " created_at, confidence, needs_review, applied_principles, diff)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, n, worker_report, verdict, verdict_detail, commit_sha, time.time(),
             confidence, int(needs_review), json.dumps(applied_principles or []), diff))

def add_principle(self, principle_id, text, domain, source_feedback_id=None, is_synthetic=0):
    with self._connect() as conn:
        conn.execute("INSERT INTO principles (id,text,domain,source_feedback_id,is_synthetic,status,created_at)"
                     " VALUES (?,?,?,?,?, 'active', ?)",
                     (principle_id, text, domain, source_feedback_id, int(is_synthetic), time.time()))

def list_active_principles(self):
    with self._connect() as conn:
        rows = conn.execute("SELECT * FROM principles WHERE status='active' ORDER BY created_at ASC").fetchall()
    return [dict(r) for r in rows]

def retire_principle(self, principle_id):
    with self._connect() as conn:
        conn.execute("UPDATE principles SET status='retired' WHERE id=?", (principle_id,))

def add_feedback(self, feedback_id, job_id, n, human_verdict, note="", structured_scores=None):
    with self._connect() as conn:
        conn.execute("INSERT INTO feedback (id,job_id,n,human_verdict,note,structured_scores,distilled,created_at)"
                     " VALUES (?,?,?,?,?,?,0,?)",
                     (feedback_id, job_id, n, human_verdict, note,
                      json.dumps(structured_scores) if structured_scores is not None else None, time.time()))

def list_feedback(self, only_undistilled=False):
    q = "SELECT * FROM feedback" + (" WHERE distilled=0" if only_undistilled else "") + " ORDER BY created_at ASC"
    with self._connect() as conn:
        rows = conn.execute(q).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["structured_scores"] = json.loads(d["structured_scores"]) if d["structured_scores"] else None
        out.append(d)
    return out

def mark_feedback_distilled(self, feedback_id):
    with self._connect() as conn:
        conn.execute("UPDATE feedback SET distilled=1 WHERE id=?", (feedback_id,))

def add_gold_item(self, gold_id, job_id, n, human_verdict, source_feedback_id):
    with self._connect() as conn:
        conn.execute("INSERT INTO gold_items (id,job_id,n,human_verdict,source_feedback_id,created_at)"
                     " VALUES (?,?,?,?,?,?)",
                     (gold_id, job_id, n, human_verdict, source_feedback_id, time.time()))

def list_gold_items(self):
    with self._connect() as conn:
        rows = conn.execute("SELECT * FROM gold_items ORDER BY created_at ASC").fetchall()
    return [dict(r) for r in rows]

def list_reviewable(self):
    with self._connect() as conn:
        rows = conn.execute(
            "SELECT i.job_id, i.n, i.verdict, i.confidence, i.needs_review, j.goal "
            "FROM iterations i JOIN jobs j ON j.job_id=i.job_id "
            "WHERE NOT EXISTS (SELECT 1 FROM feedback f WHERE f.job_id=i.job_id AND f.n=i.n) "
            "ORDER BY i.needs_review DESC, i.created_at ASC").fetchall()
    return [dict(r) for r in rows]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_store_reviewer.py -q && .venv/bin/python -m pytest -q`
Expected: new file passes; full suite still green (the `add_iteration` defaults preserve existing tests).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer): Store schema + CRUD for principles/feedback/gold + enriched iterations" && git push -q origin main
```

---

### Task 2: `rubric.py` — principle formatting + dedupe

**Files:**
- Create: `overseer/rubric.py`
- Test: `tests/test_rubric.py`

**Interfaces:**
- Produces:
  - `format_principles(principles: list[dict]) -> str` — returns a "LEARNED PRINCIPLES" block grouped by the three domains, each principle as `- [<id>] <text>`; returns `""` for an empty list.
  - `normalize(text: str) -> str` — lowercase, collapse whitespace, strip trailing punctuation.
  - `is_duplicate(text: str, existing: list[dict]) -> bool` — True if `normalize(text)` equals any `normalize(p["text"])` in `existing`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_rubric.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_rubric.py -q`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

```python
# overseer/rubric.py
import re

DOMAINS = ["bad-guardrail", "stop-gate", "quality-tier"]


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower().rstrip(".!,; ")


def is_duplicate(text: str, existing: list[dict]) -> bool:
    norm = normalize(text)
    return any(normalize(p["text"]) == norm for p in existing)


def format_principles(principles: list[dict]) -> str:
    if not principles:
        return ""
    lines = ["LEARNED PRINCIPLES (apply these; cite the [id]s you used):"]
    for domain in DOMAINS:
        group = [p for p in principles if p["domain"] == domain]
        if not group:
            continue
        lines.append(f"\n[{domain}]")
        lines.extend(f"- [{p['id']}] {p['text']}" for p in group)
    return "\n".join(lines)
```

- [ ] **Step 4: Run tests**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_rubric.py -q`
Expected: PASS (3).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer): rubric formatting + normalized dedupe" && git push -q origin main
```

---

### Task 3: Evaluator enrichment (confidence, applied principles, `review_artifact`) + orchestrator persistence

**Files:**
- Modify: `overseer/evaluator.py`, `overseer/orchestrator.py`
- Test: `tests/test_evaluator.py` (extend), `tests/test_orchestrator.py` (extend)

**Interfaces:**
- Consumes: `format_principles` (Task 2); `ClaudeBackend` (`run_oneshot`).
- Produces:
  - `Verdict` gains `confidence: float = 1.0` and `applied_principles: list[str] = field(default_factory=list)`.
  - `review_artifact(goal: str, criteria: list[str], diff: str, principles: list[dict], backend) -> dict` — the LLM-review-only step (no objective check); returns `{"result","revision_instructions","confidence","applied_principles"}`, degrading to `{"result":"fail","revision_instructions":<degraded>,"confidence":0.0,"applied_principles":[]}` on empty/invalid output.
  - `evaluate(worktree_path, brief, diff, backend=None, principles=None) -> Verdict` — runs the objective gate (unchanged; on fail → `confidence=1.0`), else calls `review_artifact` with `principles or []` and returns an enriched `Verdict`.
  - Orchestrator persists `confidence`, `needs_review = int(confidence < CONFIDENCE_THRESHOLD)`, `applied_principles`, and `diff`, and loads `store.list_active_principles()` to pass into `evaluator_fn`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_evaluator.py  (add to existing file)
from overseer.evaluator import evaluate, review_artifact, Verdict, CONFIDENCE_THRESHOLD


class _FB:
    def __init__(self, text): self.text = text
    def run_agent(self, *a, **k): raise AssertionError("no run_agent")
    def run_oneshot(self, prompt): return self.text


def test_review_artifact_parses_confidence_and_applied():
    fb = _FB('{"result":"pass","revision_instructions":"","confidence":0.9,"applied_principles":["p1"]}')
    out = review_artifact("g", ["c"], "diff", [{"id":"p1","text":"x","domain":"stop-gate"}], fb)
    assert out["result"] == "pass" and out["confidence"] == 0.9 and out["applied_principles"] == ["p1"]


def test_review_artifact_degrades_to_low_confidence_fail():
    out = review_artifact("g", [], "diff", [], _FB(""))
    assert out["result"] == "fail" and out["confidence"] == 0.0


def test_evaluate_failing_check_is_certain(tmp_path):
    from overseer.brief import Brief
    v = evaluate(str(tmp_path), Brief("g", ["c"], "false", "/r", [], 5), "diff", backend=_FB("{}"))
    assert v.result == "fail" and v.check_passed is False and v.confidence == 1.0
```

```python
# tests/test_orchestrator.py  (add)
def test_orchestrator_persists_confidence_and_loads_principles(tmp_path):
    import subprocess
    from overseer.brief import load_brief
    from overseer.store import Store
    from overseer.evaluator import Verdict
    from overseer.orchestrator import run_job
    repo = tmp_path / "repo"; repo.mkdir()
    r = lambda *a: subprocess.run(["git","-C",str(repo),*a], check=True, capture_output=True)
    r("init","-q"); r("config","user.email","t@t.t"); r("config","user.name","t")
    (repo/"s.txt").write_text("s"); r("add","-A"); r("commit","-q","-m","i")
    bp = tmp_path/"b.yaml"; bp.write_text(f"goal: G\ncheck_command: 'true'\ntarget_dir: {repo}\nmax_iterations: 1\n")
    store = Store(str(tmp_path/"o.db"))
    store.add_principle("p1", "always add docs", "stop-gate")
    seen = {}
    def worker_fn(*a, **k): return "w"
    def evaluator_fn(wt, brief, diff, backend=None, principles=None):
        seen["principles"] = [p["id"] for p in (principles or [])]
        return Verdict("pass", "", True, "exit=0\n", confidence=0.4, applied_principles=["p1"])
    run_job(load_brief(str(bp)), store, job_id="j1", brief_path=str(bp),
            worker_fn=worker_fn, evaluator_fn=evaluator_fn)
    assert seen["principles"] == ["p1"]
    it = store.latest_iteration("j1")
    assert it["confidence"] == 0.4 and it["needs_review"] == 1 and it["applied_principles"] == '["p1"]'
```

- [ ] **Step 2: Run to verify failure**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_evaluator.py tests/test_orchestrator.py -q`
Expected: FAIL — `review_artifact`/new params/`CONFIDENCE_THRESHOLD` missing.

- [ ] **Step 3: Implement**

`overseer/evaluator.py` — add fields, constant, and refactor:

```python
import json, subprocess
from dataclasses import dataclass, field
from .brief import Brief
from .claude_backend import AgentSdkBackend, ClaudeBackend
from .rubric import format_principles

CONFIDENCE_THRESHOLD = 0.6
_DEGRADED = ("Evaluator could not obtain a usable structured review of the diff; please re-attempt "
             "and ensure the changes clearly satisfy the acceptance criteria.")

@dataclass
class Verdict:
    result: str
    revision_instructions: str
    check_passed: bool
    check_output: str
    confidence: float = 1.0
    applied_principles: list = field(default_factory=list)

def _run_check(worktree_path, command):
    proc = subprocess.run(command, shell=True, cwd=worktree_path, capture_output=True, text=True, timeout=600)
    return proc.returncode == 0, f"exit={proc.returncode}\n{proc.stdout}{proc.stderr}"

def _extract_json(text):
    start, end = text.find("{"), text.rfind("}")
    return text[start:end+1] if start != -1 and end > start else text

def review_artifact(goal, criteria, diff, principles, backend) -> dict:
    crit = "\n".join(f"- {c}" for c in criteria) or "- (none stated)"
    learned = format_principles(principles)
    prompt = (
        "You are a strict reviewer. Decide whether the diff satisfies ALL acceptance criteria. "
        "Respond with ONLY JSON: {\"result\":\"pass\"|\"fail\", \"revision_instructions\":\"...\", "
        "\"confidence\":0.0-1.0, \"applied_principles\":[\"<principle id>\"...]}. confidence = how sure "
        "you are in this verdict.\n\n"
        f"{learned}\n\nGOAL:\n{goal}\n\nACCEPTANCE CRITERIA:\n{crit}\n\nDIFF:\n{diff}")
    text = backend.run_oneshot(prompt)
    if not text:
        return {"result": "fail", "revision_instructions": _DEGRADED, "confidence": 0.0, "applied_principles": []}
    try:
        data = json.loads(_extract_json(text))
        if data["result"] not in ("pass", "fail"):
            raise ValueError("bad result")
        conf = float(data.get("confidence", 0.0))
        applied = list(data.get("applied_principles", []))
    except (json.JSONDecodeError, KeyError, ValueError, TypeError):
        return {"result": "fail", "revision_instructions": _DEGRADED, "confidence": 0.0, "applied_principles": []}
    return {"result": data["result"], "revision_instructions": data.get("revision_instructions", ""),
            "confidence": conf, "applied_principles": applied}

def evaluate(worktree_path, brief, diff, backend=None, principles=None) -> Verdict:
    check_passed, check_output = _run_check(worktree_path, brief.check_command)
    if not check_passed:
        return Verdict("fail", f"The objective check command failed:\n{check_output}", False, check_output,
                       confidence=1.0, applied_principles=[])
    backend = backend or AgentSdkBackend()
    r = review_artifact(brief.goal, brief.acceptance_criteria, diff, principles or [], backend)
    return Verdict(r["result"], r["revision_instructions"], True, check_output,
                   confidence=r["confidence"], applied_principles=r["applied_principles"])
```

`overseer/orchestrator.py` — in `_loop`, load principles once and persist enriched fields. Change the call + store:

```python
import json
from .evaluator import evaluate, CONFIDENCE_THRESHOLD
# inside _loop, before the for-loop:
principles = store.list_active_principles()
# inside the loop, replace the evaluate + add_iteration lines:
verdict = evaluator_fn(worktree_path, brief, diff, backend=backend, principles=principles)
store.add_iteration(job_id, n, report, verdict.result, verdict.revision_instructions, commit_sha,
                    confidence=verdict.confidence,
                    needs_review=int(verdict.confidence < CONFIDENCE_THRESHOLD),
                    applied_principles=verdict.applied_principles, diff=diff)
```

(Keep the rest of `_loop` — pass/fail/escalation logic — unchanged.)

- [ ] **Step 4: Run tests**

Run: `cd C-U-B && .venv/bin/python -m pytest -q`
Expected: full suite green (existing evaluator/orchestrator tests still pass via defaults).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer): evaluator emits confidence + applied principles; orchestrator persists + loads rubric" && git push -q origin main
```

---

### Task 4: `learning.py` — distillation + amplification

**Files:**
- Create: `overseer/learning.py`
- Test: `tests/test_learning.py`

**Interfaces:**
- Consumes: `is_duplicate` (Task 2); `Store` (Task 1); `ClaudeBackend`.
- Produces:
  - `distill(feedback: dict, store, backend) -> str | None` — LLM-distills the feedback into one principle `{text, domain}`; if valid and not a duplicate of an active principle, inserts it (`add_principle`, `is_synthetic=0`, `source_feedback_id=feedback["id"]`) and returns the new principle id; returns `None` if the model output is unusable or a duplicate. Domain must be one of the three.
  - `amplify(principle_id: str, store, backend, k: int = 4) -> list[str]` — generates up to `k` synthetic variation principles in the same domain, inserts non-duplicates (`is_synthetic=1`, `source_feedback_id=None`), returns their ids. Never touches `gold_items`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_learning.py
import json
from overseer.store import Store
from overseer.learning import distill, amplify


class _FB:
    def __init__(self, text): self.text = text
    def run_oneshot(self, prompt): return self.text


def _store(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0")
    s.add_feedback("f1", "j1", 0, "pass", note="error handling was actually fine")
    return s


def test_distill_inserts_principle(tmp_path):
    s = _store(tmp_path)
    fb = s.list_feedback()[0]
    backend = _FB('{"principle":"complete error handling counts as done","domain":"stop-gate"}')
    pid = distill(fb, s, backend)
    assert pid is not None
    ps = s.list_active_principles()
    assert len(ps) == 1 and ps[0]["domain"] == "stop-gate" and ps[0]["is_synthetic"] == 0
    assert ps[0]["source_feedback_id"] == "f1"


def test_distill_skips_duplicate(tmp_path):
    s = _store(tmp_path)
    s.add_principle("p0", "complete error handling counts as done", "stop-gate")
    fb = s.list_feedback()[0]
    backend = _FB('{"principle":"Complete error handling counts as done.","domain":"stop-gate"}')
    assert distill(fb, s, backend) is None
    assert len(s.list_active_principles()) == 1  # no duplicate added


def test_distill_rejects_bad_domain_or_garbage(tmp_path):
    s = _store(tmp_path)
    fb = s.list_feedback()[0]
    assert distill(fb, s, _FB("not json")) is None
    assert distill(fb, s, _FB('{"principle":"x","domain":"nonsense"}')) is None
    assert s.list_active_principles() == []


def test_amplify_creates_synthetic_only_and_no_gold(tmp_path):
    s = _store(tmp_path)
    s.add_principle("p1", "complete error handling counts as done", "stop-gate", source_feedback_id="f1")
    backend = _FB(json.dumps(["handle network errors before marking done",
                              "handle file-not-found before marking done"]))
    ids = amplify("p1", s, backend, k=4)
    assert len(ids) == 2
    syn = [p for p in s.list_active_principles() if p["is_synthetic"] == 1]
    assert len(syn) == 2 and all(p["domain"] == "stop-gate" for p in syn)
    assert s.list_gold_items() == []  # amplification never writes gold
```

- [ ] **Step 2: Run to verify failure**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_learning.py -q`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

```python
# overseer/learning.py
import json
import uuid
from .rubric import DOMAINS, is_duplicate


def _extract_json(text):
    for open_c, close_c in (("{", "}"), ("[", "]")):
        s, e = text.find(open_c), text.rfind(close_c)
        if s != -1 and e > s:
            return text[s:e + 1]
    return text


def distill(feedback, store, backend) -> str | None:
    prompt = (
        "Turn this reviewer feedback into ONE durable, general principle a code reviewer should apply "
        "in the future. Respond with ONLY JSON: {\"principle\":\"<imperative one-liner>\", "
        f"\"domain\":one of {DOMAINS}}}.\n\n"
        f"HUMAN VERDICT: {feedback['human_verdict']}\nNOTE: {feedback.get('note','')}\n"
        f"STRUCTURED: {json.dumps(feedback.get('structured_scores'))}")
    try:
        data = json.loads(_extract_json(backend.run_oneshot(prompt)))
        text, domain = data["principle"].strip(), data["domain"]
    except (json.JSONDecodeError, KeyError, AttributeError, TypeError):
        return None
    if not text or domain not in DOMAINS:
        return None
    if is_duplicate(text, store.list_active_principles()):
        return None
    pid = "p_" + uuid.uuid4().hex[:10]
    store.add_principle(pid, text, domain, source_feedback_id=feedback["id"], is_synthetic=0)
    return pid


def amplify(principle_id, store, backend, k: int = 4) -> list[str]:
    seed = next((p for p in store.list_active_principles() if p["id"] == principle_id), None)
    if seed is None:
        return []
    prompt = (
        f"Generate up to {k} alternative phrasings / adjacent edge-case variants of this code-review "
        "principle, same intent and domain. Respond with ONLY a JSON array of one-line strings.\n\n"
        f"PRINCIPLE: {seed['text']}")
    try:
        variants = json.loads(_extract_json(backend.run_oneshot(prompt)))
        if not isinstance(variants, list):
            return []
    except (json.JSONDecodeError, TypeError):
        return []
    created = []
    for v in variants[:k]:
        if not isinstance(v, str) or not v.strip():
            continue
        if is_duplicate(v, store.list_active_principles()):
            continue
        pid = "p_" + uuid.uuid4().hex[:10]
        store.add_principle(pid, v.strip(), seed["domain"], source_feedback_id=None, is_synthetic=1)
        created.append(pid)
    return created
```

- [ ] **Step 4: Run tests**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_learning.py -q`
Expected: PASS (4).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer): feedback->principle distillation + synthetic amplification" && git push -q origin main
```

---

### Task 5: `goldset.py` — gold items + agreement metric

**Files:**
- Create: `overseer/goldset.py`
- Test: `tests/test_goldset.py`

**Interfaces:**
- Consumes: `Store` (Task 1); `review_artifact` (Task 3); `ClaudeBackend`.
- Produces:
  - `gold_from_feedback(feedback: dict, store) -> str` — creates a `gold_items` row from a human feedback record (`add_gold_item`, `human_verdict = feedback["human_verdict"]`, `source_feedback_id = feedback["id"]`), returns the gold id. Human-only by construction.
  - `score_agreement(store, backend) -> dict` — for each gold item, re-runs `review_artifact` using the stored iteration's `diff` + the job's `goal`/criteria + current active principles, compares the model's `result` to the gold `human_verdict`; returns `{"overall": float, "by_domain": {domain: float}, "n": int}` (agreement fractions; `by_domain` keyed by the gold item's iteration's first applied-principle domain, or `"unknown"`). Empty gold set → `{"overall": 0.0, "by_domain": {}, "n": 0}`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_goldset.py
from overseer.store import Store
from overseer.goldset import gold_from_feedback, score_agreement


class _FB:
    def __init__(self, result): self.result = result
    def run_oneshot(self, prompt):
        return f'{{"result":"{self.result}","revision_instructions":"","confidence":0.9,"applied_principles":[]}}'


def _seed(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.create_job("j1", "b.yaml", "build X", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0", diff="some diff")
    s.add_feedback("f1", "j1", 0, "pass", note="actually fine")
    return s


def test_gold_from_feedback_is_human_only(tmp_path):
    s = _seed(tmp_path)
    gid = gold_from_feedback(s.list_feedback()[0], s)
    items = s.list_gold_items()
    assert len(items) == 1 and items[0]["id"] == gid and items[0]["human_verdict"] == "pass"


def test_score_agreement_matches_and_mismatches(tmp_path):
    s = _seed(tmp_path)
    gold_from_feedback(s.list_feedback()[0], s)  # human said pass
    assert score_agreement(s, _FB("pass"))["overall"] == 1.0   # model agrees
    assert score_agreement(s, _FB("fail"))["overall"] == 0.0   # model disagrees


def test_score_agreement_empty(tmp_path):
    s = _seed(tmp_path)
    assert score_agreement(s, _FB("pass")) == {"overall": 0.0, "by_domain": {}, "n": 0}
```

- [ ] **Step 2: Run to verify failure**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_goldset.py -q`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

```python
# overseer/goldset.py
import uuid
from .evaluator import review_artifact


def gold_from_feedback(feedback, store) -> str:
    gid = "g_" + uuid.uuid4().hex[:10]
    store.add_gold_item(gid, feedback["job_id"], feedback["n"], feedback["human_verdict"], feedback["id"])
    return gid


def _iteration(store, job_id, n):
    return next((it for it in store.get_iterations(job_id) if it["n"] == n), None)


def score_agreement(store, backend) -> dict:
    gold = store.list_gold_items()
    if not gold:
        return {"overall": 0.0, "by_domain": {}, "n": 0}
    principles = store.list_active_principles()
    by_domain_hits, by_domain_tot, hits = {}, {}, 0
    for g in gold:
        job = store.get_job(g["job_id"])
        it = _iteration(store, g["job_id"], g["n"])
        diff = it["diff"] if it else ""
        result = review_artifact(job["goal"], [], diff, principles, backend)["result"]
        agree = int(result == g["human_verdict"])
        hits += agree
        dom = "unknown"  # v1: domain bucketing refined later; keep an overall + placeholder bucket
        by_domain_hits[dom] = by_domain_hits.get(dom, 0) + agree
        by_domain_tot[dom] = by_domain_tot.get(dom, 0) + 1
    return {"overall": hits / len(gold),
            "by_domain": {d: by_domain_hits[d] / by_domain_tot[d] for d in by_domain_tot},
            "n": len(gold)}
```

- [ ] **Step 4: Run tests**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_goldset.py -q`
Expected: PASS (3).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer): gold items + agreement metric (human-labeled only)" && git push -q origin main
```

---

### Task 6: CLI — `review`, `feedback`, `learn`, `eval-reviewer`

**Files:**
- Modify: `overseer/cli.py`
- Test: `tests/test_cli.py` (extend)

**Interfaces:**
- Consumes: `Store`, `distill`/`amplify` (Task 4), `gold_from_feedback`/`score_agreement` (Task 5), `AgentSdkBackend` + `assert_subscription_auth` (existing).
- Produces CLI subcommands (all take `--db`):
  - `review` — prints `list_reviewable()` rows (uncertain pinned), one per line: `job_id n verdict conf=<c> needs_review=<0/1> :: <goal>`.
  - `feedback <job_id> --iter N --verdict pass|fail [--note ...] [--score k=v ...]` — records a feedback row AND a gold item (`gold_from_feedback`). Prints the feedback id. (Subscription guard not required — no model call.)
  - `learn [--amplify-k K]` — for each undistilled feedback: `distill` it; if a principle was created, `amplify` it; mark feedback distilled. Prints counts. Calls `assert_subscription_auth()` first (uses the backend).
  - `eval-reviewer` — runs `score_agreement` and prints `agreement: <overall> (n=<n>)` + per-domain. Calls `assert_subscription_auth()` first.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_cli.py (add)
import overseer.cli as cli
from overseer.store import Store


def _seed_db(tmp_path):
    db = str(tmp_path / "o.db"); s = Store(db)
    s.create_job("j1", "b.yaml", "build X", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0", confidence=0.3, needs_review=1, diff="d")
    return db


def test_review_lists_reviewable(tmp_path, capsys):
    db = _seed_db(tmp_path)
    assert cli.main(["review", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "j1" in out and "needs_review=1" in out and "build X" in out


def test_feedback_records_feedback_and_gold(tmp_path, capsys):
    db = _seed_db(tmp_path)
    rc = cli.main(["feedback", "j1", "--iter", "0", "--verdict", "pass", "--note", "fine", "--db", db])
    assert rc == 0
    s = Store(db)
    assert s.list_feedback()[0]["human_verdict"] == "pass"
    assert len(s.list_gold_items()) == 1


def test_learn_distills_and_amplifies(tmp_path, monkeypatch, capsys):
    db = _seed_db(tmp_path)
    Store(db).add_feedback("f1", "j1", 0, "pass", note="error handling fine")
    monkeypatch.setattr(cli, "assert_subscription_auth", lambda: None)
    class FakeBackend:
        def __init__(self): self.calls = 0
        def run_oneshot(self, prompt):
            self.calls += 1
            return ('{"principle":"complete error handling counts as done","domain":"stop-gate"}'
                    if self.calls == 1 else '["handle network errors before done"]')
    monkeypatch.setattr(cli, "AgentSdkBackend", lambda: FakeBackend())
    assert cli.main(["learn", "--db", db]) == 0
    ps = Store(db).list_active_principles()
    assert any(p["is_synthetic"] == 0 for p in ps) and any(p["is_synthetic"] == 1 for p in ps)
    assert Store(db).list_feedback(only_undistilled=True) == []


def test_eval_reviewer_prints_agreement(tmp_path, monkeypatch, capsys):
    db = _seed_db(tmp_path)
    s = Store(db); s.add_feedback("f1", "j1", 0, "pass"); 
    from overseer.goldset import gold_from_feedback
    gold_from_feedback(s.list_feedback()[0], s)
    monkeypatch.setattr(cli, "assert_subscription_auth", lambda: None)
    class FB:
        def run_oneshot(self, prompt):
            return '{"result":"pass","revision_instructions":"","confidence":0.9,"applied_principles":[]}'
    monkeypatch.setattr(cli, "AgentSdkBackend", lambda: FB())
    assert cli.main(["eval-reviewer", "--db", db]) == 0
    assert "agreement: 1.0" in capsys.readouterr().out
```

- [ ] **Step 2: Run to verify failure**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_cli.py -q`
Expected: FAIL — new subcommands missing.

- [ ] **Step 3: Implement**

In `overseer/cli.py` add imports and subparsers/branches:

```python
import uuid
from .learning import distill, amplify
from .goldset import gold_from_feedback, score_agreement
from .claude_backend import AgentSdkBackend  # assert_subscription_auth already imported

# register subparsers in main():
p_review = sub.add_parser("review"); p_review.add_argument("--db", default="overseer.db")
p_fb = sub.add_parser("feedback")
p_fb.add_argument("job_id"); p_fb.add_argument("--iter", type=int, required=True)
p_fb.add_argument("--verdict", choices=["pass", "fail"], required=True)
p_fb.add_argument("--note", default=""); p_fb.add_argument("--score", action="append", default=[])
p_fb.add_argument("--db", default="overseer.db")
p_learn = sub.add_parser("learn"); p_learn.add_argument("--amplify-k", type=int, default=4)
p_learn.add_argument("--db", default="overseer.db")
p_eval = sub.add_parser("eval-reviewer"); p_eval.add_argument("--db", default="overseer.db")

# branches (after the store = Store(args.db) preflight logic; note review/feedback need a store but no auth):
if args.cmd == "review":
    store = Store(args.db)
    for r in store.list_reviewable():
        print(f"{r['job_id']} {r['n']} {r['verdict']} conf={r['confidence']} "
              f"needs_review={r['needs_review']} :: {r['goal']}")
    return 0
if args.cmd == "feedback":
    store = Store(args.db)
    scores = {}
    for kv in args.score:
        k, _, v = kv.partition("="); scores[k] = v
    fid = "f_" + uuid.uuid4().hex[:10]
    store.add_feedback(fid, args.job_id, args.iter, args.verdict, note=args.note,
                       structured_scores=scores or None)
    gold_from_feedback({"id": fid, "job_id": args.job_id, "n": args.iter,
                        "human_verdict": args.verdict}, store)
    print(f"recorded feedback {fid}")
    return 0
if args.cmd == "learn":
    try: assert_subscription_auth()
    except RuntimeError as e: print(str(e)); return 1
    store = Store(args.db); backend = AgentSdkBackend()
    distilled = synth = 0
    for fb in store.list_feedback(only_undistilled=True):
        pid = distill(fb, store, backend)
        if pid:
            distilled += 1
            synth += len(amplify(pid, store, backend, k=args.amplify_k))
        store.mark_feedback_distilled(fb["id"])
    print(f"distilled {distilled} principle(s), {synth} synthetic variant(s)")
    return 0
if args.cmd == "eval-reviewer":
    try: assert_subscription_auth()
    except RuntimeError as e: print(str(e)); return 1
    store = Store(args.db); res = score_agreement(store, AgentSdkBackend())
    print(f"agreement: {res['overall']} (n={res['n']})")
    for d, v in res["by_domain"].items():
        print(f"  {d}: {v}")
    return 0
```

> Note: keep the existing `run`/`resume`/`doctor`/`status` branches and the `assert_subscription_auth()` preflight for `run`/`resume` exactly as they are. The new `--db` is per-subparser (matches the existing pattern).

- [ ] **Step 4: Run the full suite**

Run: `cd C-U-B && .venv/bin/python -m pytest -q`
Expected: full suite green (existing + new).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer): CLI review/feedback/learn/eval-reviewer" && git push -q origin main
```

---

## Verification (end-to-end, after all tasks)

**Offline (CI-safe):** `.venv/bin/python -m pytest -q` — all green. The reviewer substrate is fully exercised with fake backends (no key/network).

**Live (on the subscription):** run a real job (`overseer run briefs/warmup.yaml …`); `overseer review` shows it; record a correction `overseer feedback <job> --iter 0 --verdict <…> --note "…"`; `overseer learn` (watch it distill + amplify into principles); `overseer eval-reviewer` prints an agreement number; give a few more corrections and confirm agreement moves. Confirms the teach→measure loop on real Claude calls, subscription-billed.

## Self-review notes
- **Spec coverage:** verdict enrichment + needs_review (T3) ✓; rubric store (T1 CRUD + T2 format) ✓; review queue + feedback capture (T1 `list_reviewable` + T6 `review`/`feedback`) ✓; distillation (T4) ✓; gold set + agreement (T5 + T6 `eval-reviewer`) ✓; synthetic amplification, never-in-gold (T4 + T5 tests assert it) ✓; three exact domain strings (T2 `DOMAINS`) ✓; objective gate unchanged (T3) ✓.
- **Backward compatibility:** `Verdict` new fields and `add_iteration`/`evaluate` new params all have defaults → the existing 36 tests pass unchanged (asserted by running the full suite in T1/T3).
- **Deferred (not in this plan, per spec):** exemplar retrieval, auto prompt-optimization, convergence detector, dashboard UI, the RI v2 practice-problem generator, reward-model fine-tuning. `by_domain` bucketing in `score_agreement` is a v1 placeholder (`"unknown"`) — per-principle/per-domain calibration is an RI v2 concern.
