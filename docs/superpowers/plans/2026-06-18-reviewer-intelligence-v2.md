# Reviewer Intelligence v2 — Practice-Problem Generator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When `learn` distills a principle, generate synthetic contrast "probes" that test it, auto-grade them, surface only the contested/uncertain ones for the human to grade, and let principles self-calibrate (stop probing after M clean probes in a row).

**Architecture:** A new `overseer/probes.py` (generate → auto-grade via v1's `review_artifact` → record clean/surfaced → update per-principle clean streak / calibrated flag; `grade_probe` turns a human grade into a gold item and resets the streak on disagreement). The Store gains a `probes` table, calibration columns on `principles`, and self-contained `context`/`artifact` columns on `gold_items` (probe gold has no iteration). `goldset.score_agreement` learns to score both iteration-backed and artifact-backed gold. `learn`/`review`/new `grade` CLI commands wire it up. Every LLM call routes through `ClaudeBackend.run_oneshot`; all unit tests stay offline with a fake backend.

**Tech Stack:** Python 3.11+, stdlib, existing `overseer` package, `pytest`. Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-18-reviewer-intelligence-v2-design.md`.
- Constants in `overseer/probes.py`: `PROBE_K = 5`, `CLEAN_STREAK_TARGET = 3`, `DAILY_SURFACE_CAP = 20`. Reuse `CONFIDENCE_THRESHOLD = 0.6` from `overseer/evaluator.py`.
- `intended_verdict` ∈ {`pass`,`fail`} (generator's hypothesis, never ground truth). Probe `status` ∈ {`clean`,`surfaced`,`pending`,`human_graded`}.
- **Integrity (load-bearing):** a probe becomes a `gold_item` ONLY via `grade_probe` (human grade). Auto-grading never writes gold. (Tests assert this.)
- **Clean-streak rules:** a `clean` probe (auto-verdict == intended_verdict AND confidence ≥ CONFIDENCE_THRESHOLD) increments the principle's `clean_streak`; reaching `CLEAN_STREAK_TARGET` sets `calibrated=1`. A non-clean (surfaced/pending) probe resets `clean_streak` to 0. A human disagreement in `grade_probe` resets `clean_streak=0` and `calibrated=0`.
- A `calibrated` principle generates no probes. Surfacing respects `DAILY_SURFACE_CAP` (excess → `pending`, never dropped).
- v2 core probes are synthesized only; the real-worker-re-run tier is deferred (roadmap). Re-probing of non-calibrated principles is deferred (each principle gets one eager cycle on `learn`).
- Backward compatibility: new Store params/columns are defaulted; existing 60 tests stay green.

## Shared shapes
- Probe dict: `{"id","principle_id","scenario","candidate_answer","intended_verdict","is_contrast":int,"reviewer_verdict":str|None,"reviewer_confidence":float|None,"status","human_verdict":str|None,"created_at"}`.
- Principle dict (v1 + v2): now also `clean_streak:int`, `calibrated:int`.
- Gold item (v1 + v2): v1 feedback gold has `job_id,n` set + `context,artifact` NULL; probe gold has `job_id,n` NULL + `context` (scenario) + `artifact` (candidate_answer) set.

## File structure
- `overseer/store.py` — MODIFY: `probes` table; `principles` += `clean_streak,calibrated`; `gold_items` += `context,artifact`; CRUD.
- `overseer/probes.py` — NEW: constants, `generate_probes`, `autograde`, `run_probe_cycle`, `grade_probe`.
- `overseer/goldset.py` — MODIFY: `score_agreement` handles artifact-backed gold.
- `overseer/cli.py` — MODIFY: `learn` runs probe cycles; `review` lists surfaced probes; new `grade`.

---

### Task 1: Store — probes table, calibration columns, gold artifact columns + CRUD

**Files:**
- Modify: `overseer/store.py`
- Test: `tests/test_store_probes.py`

**Interfaces:**
- Produces:
  - `principles` gains `clean_streak INTEGER NOT NULL DEFAULT 0`, `calibrated INTEGER NOT NULL DEFAULT 0` (so `list_active_principles` rows include them); `get_principle(self, principle_id) -> dict|None`.
  - `bump_clean_streak(self, principle_id) -> int` (increments, returns new value); `reset_clean_streak(self, principle_id)` (sets streak=0, calibrated=0); `set_calibrated(self, principle_id, value=1)`.
  - `gold_items` gains `context TEXT`, `artifact TEXT` (nullable); `job_id`/`n` made nullable. `add_gold_item(self, gold_id, job_id, n, human_verdict, source_feedback_id, context=None, artifact=None)` — backward compatible (v1 calls pass 5 positional args; context/artifact default None).
  - `probes` table + `add_probe(self, probe_id, principle_id, scenario, candidate_answer, intended_verdict, is_contrast, reviewer_verdict, reviewer_confidence, status)`; `get_probe(self, probe_id) -> dict|None`; `list_probes(self, status=None) -> list[dict]`; `set_probe_grade(self, probe_id, human_verdict)` (sets human_verdict + status='human_graded'); `count_surfaced_today(self) -> int` (probes with status='surfaced' created since UTC midnight).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_store_probes.py
import time
from overseer.store import Store


def _store(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.add_principle("p1", "complete error handling is required", "stop-gate")
    return s


def test_principle_calibration_columns_and_helpers(tmp_path):
    s = _store(tmp_path)
    p = s.get_principle("p1")
    assert p["clean_streak"] == 0 and p["calibrated"] == 0
    assert s.bump_clean_streak("p1") == 1
    assert s.bump_clean_streak("p1") == 2
    s.set_calibrated("p1", 1)
    assert s.get_principle("p1")["calibrated"] == 1
    s.reset_clean_streak("p1")
    p = s.get_principle("p1")
    assert p["clean_streak"] == 0 and p["calibrated"] == 0


def test_probe_crud_and_grade(tmp_path):
    s = _store(tmp_path)
    s.add_probe("pr1", "p1", "scenario text", "candidate code", "fail", 1, "fail", 0.9, "clean")
    s.add_probe("pr2", "p1", "scn2", "cand2", "pass", 1, "fail", 0.5, "surfaced")
    assert {p["id"] for p in s.list_probes()} == {"pr1", "pr2"}
    assert [p["id"] for p in s.list_probes(status="surfaced")] == ["pr2"]
    s.set_probe_grade("pr2", "pass")
    pr2 = s.get_probe("pr2")
    assert pr2["human_verdict"] == "pass" and pr2["status"] == "human_graded"


def test_count_surfaced_today(tmp_path):
    s = _store(tmp_path)
    s.add_probe("pr1", "p1", "a", "b", "fail", 1, "pass", 0.4, "surfaced")
    s.add_probe("pr2", "p1", "a", "b", "fail", 1, "fail", 0.9, "clean")
    assert s.count_surfaced_today() == 1


def test_gold_artifact_columns_backward_compatible(tmp_path):
    s = _store(tmp_path)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    s.add_gold_item("g1", "j1", 0, "pass", "f1")  # v1-style
    s.add_gold_item("g2", None, None, "fail", None, context="scn", artifact="cand")  # probe-style
    items = {g["id"]: g for g in s.list_gold_items()}
    assert items["g1"]["context"] is None and items["g1"]["job_id"] == "j1"
    assert items["g2"]["artifact"] == "cand" and items["g2"]["job_id"] is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_store_probes.py -q`
Expected: FAIL — new columns/methods missing.

- [ ] **Step 3: Implement**

In `overseer/store.py`: add the two `principles` columns and two `gold_items` columns to their `CREATE TABLE`s in `_SCHEMA`; append a `probes` CREATE; add methods.

```python
# in _SCHEMA: principles gets `clean_streak INTEGER NOT NULL DEFAULT 0, calibrated INTEGER NOT NULL DEFAULT 0`
#             gold_items gets `context TEXT, artifact TEXT` and job_id/n declared without NOT NULL
# add table:
# CREATE TABLE IF NOT EXISTS probes (
#   id TEXT PRIMARY KEY, principle_id TEXT NOT NULL, scenario TEXT NOT NULL,
#   candidate_answer TEXT NOT NULL, intended_verdict TEXT NOT NULL, is_contrast INTEGER NOT NULL,
#   reviewer_verdict TEXT, reviewer_confidence REAL, status TEXT NOT NULL,
#   human_verdict TEXT, created_at REAL NOT NULL);

def get_principle(self, principle_id):
    with self._connect() as conn:
        row = conn.execute("SELECT * FROM principles WHERE id=?", (principle_id,)).fetchone()
    return dict(row) if row else None

def bump_clean_streak(self, principle_id) -> int:
    with self._connect() as conn:
        conn.execute("UPDATE principles SET clean_streak = clean_streak + 1 WHERE id=?", (principle_id,))
        row = conn.execute("SELECT clean_streak FROM principles WHERE id=?", (principle_id,)).fetchone()
    return row["clean_streak"]

def reset_clean_streak(self, principle_id):
    with self._connect() as conn:
        conn.execute("UPDATE principles SET clean_streak=0, calibrated=0 WHERE id=?", (principle_id,))

def set_calibrated(self, principle_id, value=1):
    with self._connect() as conn:
        conn.execute("UPDATE principles SET calibrated=? WHERE id=?", (int(value), principle_id))

def add_gold_item(self, gold_id, job_id, n, human_verdict, source_feedback_id, context=None, artifact=None):
    with self._connect() as conn:
        conn.execute("INSERT INTO gold_items (id,job_id,n,human_verdict,source_feedback_id,context,artifact,created_at)"
                     " VALUES (?,?,?,?,?,?,?,?)",
                     (gold_id, job_id, n, human_verdict, source_feedback_id, context, artifact, time.time()))

def add_probe(self, probe_id, principle_id, scenario, candidate_answer, intended_verdict, is_contrast,
              reviewer_verdict, reviewer_confidence, status):
    with self._connect() as conn:
        conn.execute("INSERT INTO probes (id,principle_id,scenario,candidate_answer,intended_verdict,"
                     "is_contrast,reviewer_verdict,reviewer_confidence,status,human_verdict,created_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?,NULL,?)",
                     (probe_id, principle_id, scenario, candidate_answer, intended_verdict, int(is_contrast),
                      reviewer_verdict, reviewer_confidence, status, time.time()))

def get_probe(self, probe_id):
    with self._connect() as conn:
        row = conn.execute("SELECT * FROM probes WHERE id=?", (probe_id,)).fetchone()
    return dict(row) if row else None

def list_probes(self, status=None):
    q = "SELECT * FROM probes" + (" WHERE status=?" if status else "") + " ORDER BY created_at ASC"
    with self._connect() as conn:
        rows = conn.execute(q, (status,) if status else ()).fetchall()
    return [dict(r) for r in rows]

def set_probe_grade(self, probe_id, human_verdict):
    with self._connect() as conn:
        conn.execute("UPDATE probes SET human_verdict=?, status='human_graded' WHERE id=?",
                     (human_verdict, probe_id))

def count_surfaced_today(self) -> int:
    import datetime
    midnight = datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    with self._connect() as conn:
        row = conn.execute("SELECT COUNT(*) c FROM probes WHERE status='surfaced' AND created_at>=?", (midnight,)).fetchone()
    return row["c"]
```

- [ ] **Step 4: Run tests**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_store_probes.py -q && .venv/bin/python -m pytest -q`
Expected: new file passes; full suite green (gold/iteration defaults preserve v1 tests).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer-v2): Store probes table + calibration + gold artifact columns" && git push -q origin main
```

---

### Task 2: `probes.py` — generation + auto-grading

**Files:**
- Create: `overseer/probes.py`
- Test: `tests/test_probes_gen.py`

**Interfaces:**
- Consumes: `review_artifact`, `CONFIDENCE_THRESHOLD` (`overseer/evaluator.py`); `ClaudeBackend`.
- Produces:
  - Constants `PROBE_K=5`, `CLEAN_STREAK_TARGET=3`, `DAILY_SURFACE_CAP=20`.
  - `generate_probes(principle: dict, backend, k: int = PROBE_K) -> list[dict]` — LLM → up to k dicts `{"scenario","candidate_answer","intended_verdict","is_contrast"}`; drops any malformed entry (missing keys, intended_verdict not in {pass,fail}); returns `[]` on unusable output (never raises).
  - `autograde(probe: dict, principles: list[dict], backend) -> tuple[str, float]` — `r = review_artifact(probe["scenario"], [], probe["candidate_answer"], principles, backend)`; returns `(r["result"], r["confidence"])`.
  - `is_clean(reviewer_verdict, reviewer_confidence, intended_verdict) -> bool` — `reviewer_verdict == intended_verdict and reviewer_confidence >= CONFIDENCE_THRESHOLD`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_probes_gen.py
import json
from overseer.probes import generate_probes, autograde, is_clean, PROBE_K, CLEAN_STREAK_TARGET


class _FB:
    def __init__(self, text): self.text = text
    def run_oneshot(self, prompt): return self.text


def _principle():
    return {"id": "p1", "text": "complete error handling is required", "domain": "stop-gate"}


def test_generate_probes_parses_and_caps():
    payload = json.dumps([
        {"scenario": "write f", "candidate_answer": "no try/except", "intended_verdict": "fail", "is_contrast": True},
        {"scenario": "write g", "candidate_answer": "full handling", "intended_verdict": "pass", "is_contrast": True},
    ])
    out = generate_probes(_principle(), _FB(payload), k=PROBE_K)
    assert len(out) == 2
    assert out[0]["intended_verdict"] == "fail" and out[1]["intended_verdict"] == "pass"


def test_generate_probes_drops_malformed_and_bad_verdict():
    payload = json.dumps([
        {"scenario": "ok", "candidate_answer": "c", "intended_verdict": "fail", "is_contrast": False},
        {"scenario": "missing verdict", "candidate_answer": "c"},
        {"scenario": "bad", "candidate_answer": "c", "intended_verdict": "maybe", "is_contrast": False},
    ])
    out = generate_probes(_principle(), _FB(payload), k=PROBE_K)
    assert len(out) == 1 and out[0]["scenario"] == "ok"


def test_generate_probes_unusable_returns_empty():
    assert generate_probes(_principle(), _FB("not json"), k=PROBE_K) == []


def test_autograde_uses_review_artifact():
    fb = _FB('{"result":"fail","revision_instructions":"x","confidence":0.95,"applied_principles":[]}')
    verdict, conf = autograde({"scenario": "s", "candidate_answer": "c"}, [], fb)
    assert verdict == "fail" and conf == 0.95


def test_is_clean():
    assert is_clean("fail", 0.9, "fail") is True
    assert is_clean("fail", 0.5, "fail") is False   # low confidence
    assert is_clean("pass", 0.9, "fail") is False   # disagrees with intended
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_probes_gen.py -q`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

```python
# overseer/probes.py
import json
from .evaluator import review_artifact, CONFIDENCE_THRESHOLD

PROBE_K = 5
CLEAN_STREAK_TARGET = 3
DAILY_SURFACE_CAP = 20


def _extract_json(text):
    s, e = text.find("["), text.rfind("]")
    return text[s:e + 1] if s != -1 and e > s else text


def generate_probes(principle, backend, k: int = PROBE_K) -> list[dict]:
    prompt = (
        f"You are creating up to {k} test cases ('probes') to check whether a code reviewer correctly "
        "applies this principle. Include CONTRAST cases: some where a candidate VIOLATES the principle "
        "(so the correct verdict is \"fail\") and some where the candidate is fine (correct verdict "
        "\"pass\"). Respond with ONLY a JSON array of objects: "
        "{\"scenario\":\"<task description>\", \"candidate_answer\":\"<a candidate solution/diff>\", "
        "\"intended_verdict\":\"pass\"|\"fail\", \"is_contrast\":true|false}.\n\n"
        f"PRINCIPLE ({principle['domain']}): {principle['text']}")
    try:
        raw = json.loads(_extract_json(backend.run_oneshot(prompt)))
        if not isinstance(raw, list):
            return []
    except (json.JSONDecodeError, TypeError):
        return []
    out = []
    for item in raw[:k]:
        if not isinstance(item, dict):
            continue
        if not all(key in item for key in ("scenario", "candidate_answer", "intended_verdict")):
            continue
        if item["intended_verdict"] not in ("pass", "fail"):
            continue
        out.append({"scenario": str(item["scenario"]), "candidate_answer": str(item["candidate_answer"]),
                    "intended_verdict": item["intended_verdict"], "is_contrast": bool(item.get("is_contrast", False))})
    return out


def autograde(probe, principles, backend):
    r = review_artifact(probe["scenario"], [], probe["candidate_answer"], principles, backend)
    return r["result"], r["confidence"]


def is_clean(reviewer_verdict, reviewer_confidence, intended_verdict) -> bool:
    return reviewer_verdict == intended_verdict and reviewer_confidence >= CONFIDENCE_THRESHOLD
```

- [ ] **Step 4: Run tests**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_probes_gen.py -q`
Expected: PASS (5).

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer-v2): probe generation + auto-grading" && git push -q origin main
```

---

### Task 3: `probes.py` — `run_probe_cycle` + `grade_probe`; `goldset` artifact-aware scoring

**Files:**
- Modify: `overseer/probes.py`, `overseer/goldset.py`
- Test: `tests/test_probes_cycle.py`, `tests/test_goldset.py` (extend)

**Interfaces:**
- Consumes: Store (Task 1); `generate_probes`/`autograde`/`is_clean`/constants (Task 2); `review_artifact`.
- Produces:
  - `run_probe_cycle(principle_id, store, backend, k=PROBE_K) -> dict` — returns `{"generated","clean","surfaced","calibrated"}`. Skips (all zeros, `calibrated` = current flag) if the principle is calibrated or missing. Else: generate probes; for each in order: autograde; if `is_clean` → status `clean`, `bump_clean_streak`, and if streak ≥ `CLEAN_STREAK_TARGET` set `calibrated=1`; else → `reset_clean_streak`, status `surfaced` if `count_surfaced_today() < DAILY_SURFACE_CAP` else `pending`; persist via `add_probe`. Stop early once calibrated.
  - `grade_probe(probe_id, human_verdict, store) -> str` — `set_probe_grade`; create a probe-backed gold item (`add_gold_item(gid, None, None, human_verdict, None, context=probe["scenario"], artifact=probe["candidate_answer"])`); if `human_verdict != probe["intended_verdict"]` → `reset_clean_streak(probe["principle_id"])`. Returns gold id.
  - `goldset.score_agreement` (modified): for each gold item, if `g["artifact"]` is not None → `review_artifact(g["context"], [], g["artifact"], principles, backend)`; else the existing iteration-backed path. Everything else unchanged.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_probes_cycle.py
import json
from overseer.store import Store
from overseer.probes import run_probe_cycle, grade_probe, CLEAN_STREAK_TARGET


def _store(tmp_path):
    s = Store(str(tmp_path / "o.db"))
    s.add_principle("p1", "complete error handling is required", "stop-gate")
    return s


class _Backend:
    """Generates 3 fail-probes; auto-grades每 per `grade_seq`."""
    def __init__(self, grade_seq):
        self._grade = list(grade_seq); self._i = 0; self._gen = True
    def run_oneshot(self, prompt):
        if "test cases" in prompt:  # generate_probes
            return json.dumps([{"scenario": f"s{i}", "candidate_answer": "c",
                                "intended_verdict": "fail", "is_contrast": True} for i in range(5)])
        v, c = self._grade[self._i]; self._i += 1   # autograde via review_artifact
        return f'{{"result":"{v}","revision_instructions":"","confidence":{c},"applied_principles":[]}}'


def test_cycle_calibrates_after_clean_streak(tmp_path):
    s = _store(tmp_path)
    # 3 clean (fail@0.9) in a row -> calibrate, stop early
    res = run_probe_cycle("p1", s, _Backend([("fail", 0.9)] * 5))
    assert res["clean"] == CLEAN_STREAK_TARGET and res["calibrated"] is True
    assert s.get_principle("p1")["calibrated"] == 1
    assert res["generated"] == CLEAN_STREAK_TARGET  # stopped early


def test_cycle_surfaces_contested_and_resets_streak(tmp_path):
    s = _store(tmp_path)
    res = run_probe_cycle("p1", s, _Backend([("pass", 0.9), ("fail", 0.9), ("fail", 0.9)]))
    # first probe contested (reviewer said pass, intended fail) -> surfaced, streak reset
    assert res["surfaced"] >= 1 and res["calibrated"] is False
    assert s.get_principle("p1")["clean_streak"] == 2  # two cleans after the reset


def test_calibrated_principle_skips(tmp_path):
    s = _store(tmp_path); s.set_calibrated("p1", 1)
    res = run_probe_cycle("p1", s, _Backend([]))
    assert res == {"generated": 0, "clean": 0, "surfaced": 0, "calibrated": True}


def test_grade_probe_makes_gold_and_resets_on_disagreement(tmp_path):
    s = _store(tmp_path)
    s.add_probe("pr1", "p1", "scn", "cand", "fail", 1, "fail", 0.9, "surfaced")
    s.bump_clean_streak("p1")
    gid = grade_probe("pr1", "pass", s)  # human says pass, intended fail -> disagreement
    assert gid in {g["id"] for g in s.list_gold_items()}
    g = next(g for g in s.list_gold_items() if g["id"] == gid)
    assert g["artifact"] == "cand" and g["job_id"] is None
    assert s.get_principle("p1")["clean_streak"] == 0  # reset on disagreement
```

```python
# tests/test_goldset.py  (add)
def test_score_agreement_uses_artifact_backed_gold(tmp_path):
    from overseer.store import Store
    from overseer.goldset import score_agreement
    s = Store(str(tmp_path / "o.db"))
    s.add_gold_item("g1", None, None, "fail", None, context="scn", artifact="bad code")

    class FB:
        def run_oneshot(self, prompt):
            assert "bad code" in prompt  # artifact fed to the reviewer
            return '{"result":"fail","revision_instructions":"","confidence":0.9,"applied_principles":[]}'
    assert score_agreement(s, FB())["overall"] == 1.0
```

- [ ] **Step 2: Run to verify failure**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_probes_cycle.py tests/test_goldset.py -q`
Expected: FAIL — functions/behavior missing.

- [ ] **Step 3: Implement**

Append to `overseer/probes.py`:

```python
import uuid


def run_probe_cycle(principle_id, store, backend, k: int = PROBE_K) -> dict:
    p = store.get_principle(principle_id)
    if p is None or p["calibrated"]:
        return {"generated": 0, "clean": 0, "surfaced": 0, "calibrated": bool(p["calibrated"]) if p else False}
    probes = generate_probes(p, backend, k)
    generated = clean = surfaced = 0
    calibrated = False
    for probe in probes:
        verdict, conf = autograde(probe, store.list_active_principles(), backend)
        generated += 1
        if is_clean(verdict, conf, probe["intended_verdict"]):
            status = "clean"; clean += 1
            streak = store.bump_clean_streak(principle_id)
            if streak >= CLEAN_STREAK_TARGET:
                store.set_calibrated(principle_id, 1); calibrated = True
        else:
            store.reset_clean_streak(principle_id)
            if store.count_surfaced_today() < DAILY_SURFACE_CAP:
                status = "surfaced"; surfaced += 1
            else:
                status = "pending"
        store.add_probe("pr_" + uuid.uuid4().hex[:10], principle_id, probe["scenario"],
                        probe["candidate_answer"], probe["intended_verdict"], probe["is_contrast"],
                        verdict, conf, status)
        if calibrated:
            break
    return {"generated": generated, "clean": clean, "surfaced": surfaced, "calibrated": calibrated}


def grade_probe(probe_id, human_verdict, store) -> str:
    probe = store.get_probe(probe_id)
    store.set_probe_grade(probe_id, human_verdict)
    gid = "g_" + uuid.uuid4().hex[:10]
    store.add_gold_item(gid, None, None, human_verdict, None,
                        context=probe["scenario"], artifact=probe["candidate_answer"])
    if human_verdict != probe["intended_verdict"]:
        store.reset_clean_streak(probe["principle_id"])
    return gid
```

In `overseer/goldset.py`, modify `score_agreement`'s per-item loop to branch on artifact:

```python
for g in gold:
    principles = principles  # already loaded once above
    if g.get("artifact") is not None:
        result = review_artifact(g["context"], [], g["artifact"], principles, backend)["result"]
    else:
        job = store.get_job(g["job_id"]); it = _iteration(store, g["job_id"], g["n"])
        diff = it["diff"] if it else ""
        result = review_artifact(job["goal"], [], diff, principles, backend)["result"]
    # ... existing agreement accounting unchanged ...
```

(Keep the empty-gold sentinel and the rest of `score_agreement` unchanged; `principles = store.list_active_principles()` stays fetched once before the loop.)

- [ ] **Step 4: Run tests**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_probes_cycle.py tests/test_goldset.py -q && .venv/bin/python -m pytest -q`
Expected: PASS; full suite green.

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer-v2): probe cycle + grade_probe + artifact-backed gold scoring" && git push -q origin main
```

---

### Task 4: CLI — `learn` probe cycle, `review` probes, `grade`

**Files:**
- Modify: `overseer/cli.py`
- Test: `tests/test_cli.py` (extend)

**Interfaces:**
- Consumes: `run_probe_cycle`, `grade_probe` (Task 3); existing `distill`/`amplify`/`Store`/`AgentSdkBackend`/`assert_subscription_auth`.
- Produces:
  - `learn` — after distilling+amplifying each undistilled feedback, if a principle id was created, also call `run_probe_cycle(pid, store, backend)`; accumulate and print `... ; probed: <generated> (<surfaced> surfaced)`.
  - `review` — after the iteration queue, also print surfaced probes: `probe <id> [<principle_id>] intended=<v> :: <scenario first 60 chars>`.
  - `grade <probe_id> --verdict pass|fail [--db]` — calls `grade_probe`; prints the gold id. No subscription guard (no model call).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_cli.py (add)
def test_grade_command_records_gold(tmp_path, capsys):
    import overseer.cli as cli
    from overseer.store import Store
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_principle("p1", "x", "stop-gate")
    s.add_probe("pr1", "p1", "scn", "cand", "fail", 1, "fail", 0.9, "surfaced")
    assert cli.main(["grade", "pr1", "--verdict", "pass", "--db", db]) == 0
    assert len(Store(db).list_gold_items()) == 1


def test_review_lists_surfaced_probes(tmp_path, capsys):
    import overseer.cli as cli
    from overseer.store import Store
    db = str(tmp_path / "o.db"); s = Store(db)
    s.add_principle("p1", "x", "stop-gate")
    s.add_probe("pr1", "p1", "scenario-here", "cand", "fail", 1, "pass", 0.4, "surfaced")
    assert cli.main(["review", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "probe pr1" in out and "scenario-here" in out


def test_learn_runs_probe_cycle(tmp_path, monkeypatch, capsys):
    import overseer.cli as cli
    from overseer.store import Store
    db = str(tmp_path / "o.db"); s = Store(db)
    s.create_job("j1", "b.yaml", "g", "/wt", "br", "sha", 5)
    s.add_iteration("j1", 0, "rep", "fail", "x", "sha0")
    s.add_feedback("f1", "j1", 0, "pass", note="fine")
    monkeypatch.setattr(cli, "assert_subscription_auth", lambda: None)
    class FB:
        def __init__(self): self.calls = 0
        def run_oneshot(self, prompt):
            self.calls += 1
            if "ONE durable" in prompt or "principle" in prompt and "domain" in prompt and "[" not in prompt:
                pass
            if "test cases" in prompt:  # probe generation
                import json
                return json.dumps([{"scenario": "s", "candidate_answer": "c",
                                    "intended_verdict": "fail", "is_contrast": True}])
            if '"principle"' in prompt or "durable" in prompt:  # distill
                return '{"principle":"complete error handling is required","domain":"stop-gate"}'
            if prompt.strip().startswith("Generate up to"):  # amplify
                return '[]'
            return '{"result":"fail","revision_instructions":"","confidence":0.9,"applied_principles":[]}'
    monkeypatch.setattr(cli, "AgentSdkBackend", lambda: FB())
    assert cli.main(["learn", "--db", db]) == 0
    assert len(Store(db).list_probes()) >= 1  # a probe was generated+graded
```

> Note for the implementer: the `learn` test's fake backend must answer three prompt kinds — distill (returns a principle JSON object), amplify (returns a JSON array), probe-generation (contains "test cases"), and autograde (returns a review JSON). Branch on stable substrings of each prompt; adjust the fake to match the actual prompt wording in `learning.py`/`probes.py` if these substrings drift. Keep the assertion: after `learn`, at least one probe row exists.

- [ ] **Step 2: Run to verify failure**

Run: `cd C-U-B && .venv/bin/python -m pytest tests/test_cli.py -q`
Expected: FAIL — `grade` missing, `review` doesn't list probes, `learn` doesn't probe.

- [ ] **Step 3: Implement**

In `overseer/cli.py`:

```python
from .probes import run_probe_cycle, grade_probe   # add import

# register: p_grade = sub.add_parser("grade"); p_grade.add_argument("probe_id")
#           p_grade.add_argument("--verdict", choices=["pass","fail"], required=True)
#           p_grade.add_argument("--db", default="overseer.db")

# in the `learn` branch, augment the per-feedback loop:
probed = surfaced = 0
for fb in store.list_feedback(only_undistilled=True):
    pid = distill(fb, store, backend)
    if pid:
        distilled += 1
        synth += len(amplify(pid, store, backend, k=args.amplify_k))
        cyc = run_probe_cycle(pid, store, backend)
        probed += cyc["generated"]; surfaced += cyc["surfaced"]
    store.mark_feedback_distilled(fb["id"])
print(f"distilled {distilled} principle(s), {synth} synthetic variant(s); probed {probed} ({surfaced} surfaced)")

# in the `review` branch, after printing reviewable iterations:
for pr in store.list_probes(status="surfaced"):
    print(f"probe {pr['id']} [{pr['principle_id']}] intended={pr['intended_verdict']} :: {pr['scenario'][:60]}")

# new branch:
if args.cmd == "grade":
    store = Store(args.db)
    gid = grade_probe(args.probe_id, args.verdict, store)
    print(f"recorded grade -> gold {gid}")
    return 0
```

(Keep all existing branches and the run/resume/doctor auth preflight unchanged.)

- [ ] **Step 4: Run the full suite**

Run: `cd C-U-B && .venv/bin/python -m pytest -q`
Expected: full suite green.

- [ ] **Step 5: Commit**

```bash
cd C-U-B && git add -A && git commit -q -m "feat(reviewer-v2): CLI learn probe cycle + review probes + grade" && git push -q origin main
```

---

## Verification (end-to-end)
**Offline:** `.venv/bin/python -m pytest -q` — all green (probe gen/grade, cycle calibration + reset, artifact-backed gold, CLI) with fake backends, no key.
**Live (subscription):** `overseer feedback …` then `overseer learn` (watch `probed N (M surfaced)`); `overseer review` shows surfaced probes; `overseer grade <probe_id> --verdict …` records gold; `overseer eval-reviewer` reflects the enlarged gold set. Confirms the practice-problem loop on real Claude calls.

## Self-review notes
- **Spec coverage:** eager-on-learn trigger (T4) ✓; K contrast probes + intended_verdict (T2) ✓; auto-grade clean/surfaced (T2 `is_clean`, T3 cycle) ✓; M-clean-in-a-row calibration + reset-on-non-clean + reset-on-human-disagreement (T3) ✓; daily surface cap → pending (T3) ✓; human-only gold via grade_probe, artifact-backed (T1 cols, T3) ✓; integrity (auto-grade never writes gold — only grade_probe does) ✓; calibrated principle skipped (T3) ✓.
- **Type consistency:** probe dict keys, `intended_verdict` domain, `add_gold_item` extended signature, and constants are used identically across T1–T4.
- **Backward compatibility:** `add_gold_item` keeps its v1 positional call valid; new columns defaulted; full suite re-run in T1/T3/T4.
- **Deferred (per spec/roadmap):** real-worker-re-run probe tier; re-probing of non-calibrated principles (each principle gets one eager cycle); per-principle dashboard; info-gain ranking of the surface queue (v2 uses recency under the cap).
