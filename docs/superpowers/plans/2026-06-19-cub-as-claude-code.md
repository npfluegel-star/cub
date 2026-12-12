# CUB as a Claude Code Plugin — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Re-platform CUB so it runs as a Claude Code plugin on the user's plan (no Agent SDK, no API key): the session orchestrates `cub-worker`/`cub-reviewer` subagents, and the existing deterministic Python is exposed as a no-Claude `cub` CLI.

**Architecture:** Retire the SDK/auth substrate; refactor `overseer` into a deterministic `cub` CLI (thin wrappers over already-tested functions, zero Claude/network calls); author a `cub/` Claude Code plugin (manifest + 2 subagents + 3 skills + 6 commands) whose skills drive the orchestrator/intake/RI loops by dispatching subagents and calling the `cub` CLI via Bash.

**Tech Stack:** Python 3.11+ stdlib + existing `overseer` package + FastAPI (dashboard only) + pytest; Claude Code plugin format (Markdown + YAML frontmatter + `.claude-plugin/plugin.json`). Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-19-cub-as-claude-code-design.md`.
- **No Claude/network calls in the `cub` CLI or `overseer` package** — every CLI subcommand is pure-local. All Claude work happens via Claude Code subagent dispatch from the session (the plugin layer), never from Python.
- **Retire entirely:** `overseer/claude_backend.py`, `assert_subscription_auth`, `overseer/worker.py`, `orchestrator._loop`/`run_job`/`resume_job`, the model-calling functions in `evaluator` (`review_artifact`), `intake` (`decompose_notes`,`synthesize_check`,`_synth_or_none`), `probes` (`autograde`,`generate_probes`,`run_probe_cycle`), `learning` (`distill`,`amplify`), and `goldset.score_agreement`'s model path. Remove `anthropic` + `claude-agent-sdk` from `pyproject.toml`.
- **Keep + reuse (with their offline tests):** `store.py`, `worktree.py`, `brief.py`, `evaluator._run_check`, `intake.order_tasks`/`baseline_fails`/`_materialize`, `probes`/`goldset` pure math + the calibration store helpers, `dashboard/`.
- CLI name is `cub` (new `[project.scripts] cub="overseer.cli:main"`); JSON in/out for structured args so the session can parse results.
- Plugin lives at repo path `cub/` and is installed by sym/copy into `~/.claude/plugins` + enabled in `settings.json` (documented in T9).
- Preserve invariants: objective check gates each iteration; intake baseline guard; RI gold = human-only; worker uses repo-relative paths only.
- Commit after each task + `git push origin main`. Full offline suite green after every code task.

## File structure
- `overseer/cli.py` — REWRITE into the deterministic `cub` CLI (argparse subcommands; JSON I/O).
- `overseer/{store,worktree,brief,evaluator,intake,probes,goldset,dashboard}.py` — keep; delete only the model-calling functions named above.
- DELETE `overseer/claude_backend.py`, `overseer/worker.py`, `overseer/learning.py`; gut `overseer/orchestrator.py` (loop logic moves to the skill — file may be deleted if nothing pure remains).
- `pyproject.toml` — scripts (`cub`), drop SDK deps.
- `cub/.claude-plugin/plugin.json`, `cub/agents/*.md`, `cub/skills/*/SKILL.md`, `cub/commands/*.md` — NEW plugin.
- `cub/README.md` — install instructions.

---

### Task 1: `cub` CLI scaffold + retire SDK/auth substrate + core store subcommands

**Files:** Rewrite `overseer/cli.py`; delete `overseer/claude_backend.py`, `overseer/worker.py`; modify `pyproject.toml`; Test `tests/test_cli_core.py`.

**Interfaces — Produces:** a `main(argv)` argparse CLI named `cub` with subcommands that print JSON to stdout:
- `brief-show <path>` → JSON of the parsed `Brief`.
- `job-create --db --job-id --brief <path> [--batch-id]` → creates a git worktree + job row; prints `{"job_id","worktree_path","branch","base_sha"}`.
- `job-set-status --db --job-id --status`; `job-status --db --job-id` → job dict; `job-list --db [--batch-id]` → list; `iter-add --db --job-id --n --verdict --detail --commit-sha [--confidence][--diff][--checkpoint-sha]` → `{"needs_review":0|1}`; `iter-list --db --job-id` → list.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_core.py
import json, subprocess, sys
from overseer import cli

def _run(args):  # capture JSON stdout from cli.main
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()

def _brief(tmp_path):
    p = tmp_path / "b.yaml"
    p.write_text("goal: G\ncheck_command: 'true'\ntarget_dir: %s\nmax_iterations: 3\n" % _repo(tmp_path))
    return str(p)

def _repo(tmp_path):
    import subprocess
    r = tmp_path / "repo"; r.mkdir(exist_ok=True)
    g = lambda *a: subprocess.run(["git","-C",str(r),*a], check=True, capture_output=True)
    g("init","-q"); g("config","user.email","t@t.t"); g("config","user.name","t")
    (r/"s.txt").write_text("s"); g("add","-A"); g("commit","-q","-m","seed")
    return str(r)

def test_brief_show(tmp_path):
    rc, out = _run(["brief-show", _brief(tmp_path)])
    assert rc == 0 and json.loads(out)["goal"] == "G"

def test_job_create_and_status_and_iter(tmp_path):
    db = str(tmp_path/"o.db"); brief = _brief(tmp_path)
    rc, out = _run(["job-create","--db",db,"--job-id","j1","--brief",brief])
    info = json.loads(out); assert rc == 0 and info["job_id"] == "j1" and info["worktree_path"]
    rc, out = _run(["iter-add","--db",db,"--job-id","j1","--n","0","--verdict","fail",
                    "--detail","x","--commit-sha","abc","--confidence","0.3"])
    assert json.loads(out)["needs_review"] == 1  # 0.3 < 0.6 threshold
    rc, out = _run(["job-status","--db",db,"--job-id","j1"]); assert json.loads(out)["status"] == "running"
    rc, out = _run(["job-list","--db",db]); assert [j["job_id"] for j in json.loads(out)] == ["j1"]

def test_no_sdk_import():
    import importlib, overseer
    assert importlib.util.find_spec("overseer.claude_backend") is None
```

- [ ] **Step 2: Run → FAIL** `.venv/bin/python -m pytest tests/test_cli_core.py -q`
- [ ] **Step 3: Implement.** Delete `overseer/claude_backend.py` and `overseer/worker.py`. In `pyproject.toml` set `[project.scripts] cub = "overseer.cli:main"` (keep `overseer` alias optional) and remove `anthropic`,`claude-agent-sdk` from dependencies. Rewrite `overseer/cli.py` as an argparse dispatcher; each subcommand imports only deterministic modules. Core handlers:
```python
import argparse, json, sys
from .brief import load_brief
from .store import Store
from .worktree import create_worktree, commit_all, get_diff
from .evaluator import CONFIDENCE_THRESHOLD

def _p(obj): print(json.dumps(obj))

def main(argv=None):
    ap = argparse.ArgumentParser(prog="cub"); sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("brief-show"); s.add_argument("path")
    for name in ("job-create","job-set-status","job-status","job-list","iter-add","iter-list"):
        q = sub.add_parser(name); q.add_argument("--db", required=True)
    # (add per-subcommand args; see below)
    args = ap.parse_args(argv)
    if args.cmd == "brief-show":
        b = load_brief(args.path); _p(b.__dict__); return 0
    store = Store(args.db)
    if args.cmd == "job-create":
        b = load_brief(args.brief); branch = f"cub/{args.job_id}"; wt = f"{b.target_dir}-cub-{args.job_id}"
        base = create_worktree(b.target_dir, branch, wt)
        store.create_job(args.job_id, args.brief, b.goal, wt, branch, base, b.max_iterations, batch_id=args.batch_id)
        _p({"job_id": args.job_id, "worktree_path": wt, "branch": branch, "base_sha": base}); return 0
    if args.cmd == "iter-add":
        nr = int(float(args.confidence) < CONFIDENCE_THRESHOLD)
        store.add_iteration(args.job_id, int(args.n), "", args.verdict, args.detail, args.commit_sha,
                            confidence=float(args.confidence), needs_review=nr, diff=args.diff or "")
        _p({"needs_review": nr}); return 0
    # job-set-status/job-status/job-list/iter-list -> store calls + _p(...)
    ...
```
Add the exact `add_argument`s each handler reads (`--job-id`,`--brief`,`--status`,`--n`,`--verdict`,`--detail`,`--commit-sha`,`--confidence` default "1.0",`--diff`,`--checkpoint-sha`,`--batch-id`). Gut `overseer/orchestrator.py` (remove `_loop`/`run_job`/`resume_job` + the AgentSdkBackend import); if nothing remains, delete it and drop imports.

- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/test_cli_core.py -q` then full suite. Delete/trim now-broken old tests that referenced retired modules (`tests/test_*` importing claude_backend/worker/run_job) — they test retired code; remove those test files or the retired-symbol cases. Full suite green.
- [ ] **Step 5: Commit** `feat(cub): deterministic CLI scaffold + retire SDK/auth substrate` & push.

---

### Task 2: worktree + objective-check subcommands

**Files:** Modify `overseer/cli.py`; Test `tests/test_cli_worktree_check.py`.

**Interfaces — Produces:** `commit --worktree --message` → `{"sha":...}`; `diff --worktree --base` → `{"diff":...}`; `check --worktree --check-command` → `{"passed":bool,"output":str}` (wraps `evaluator._run_check`).

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_worktree_check.py
import json, subprocess
from tests.test_cli_core import _run, _repo  # reuse helpers

def test_check_pass_and_fail(tmp_path):
    repo = _repo(tmp_path)
    rc, out = _run(["check","--worktree",repo,"--check-command","true"]); assert json.loads(out)["passed"] is True
    rc, out = _run(["check","--worktree",repo,"--check-command","false"]); assert json.loads(out)["passed"] is False

def test_commit_and_diff(tmp_path):
    repo = _repo(tmp_path)
    (open(f"{repo}/new.py","w")).write("x=1\n")
    rc, out = _run(["commit","--worktree",repo,"--message","add"]); sha = json.loads(out)["sha"]; assert sha
    rc, out = _run(["diff","--worktree",repo,"--base",f"{sha}~1"]); assert "new.py" in json.loads(out)["diff"]
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the three handlers wrapping `commit_all`, `get_diff`, and `evaluator._run_check(worktree, check_command) -> (passed, output)`. (`_run_check` already exists; expose it.)
- [ ] **Step 4: Run** new test + full suite → green.
- [ ] **Step 5: Commit** `feat(cub): worktree + objective-check subcommands` & push.

---

### Task 3: intake deterministic subcommands + retire intake model functions

**Files:** Modify `overseer/cli.py`, `overseer/intake.py`; Test `tests/test_cli_intake.py`.

**Interfaces — Produces:** `order-tasks --tasks-json <json>` → `{"ordered":[ids]}` (wraps `order_tasks`); `baseline-guard --target --check-json <json>` → `{"fails":bool}` (wraps `baseline_fails`); `materialize --target --files-json <json>` → `{"ok":true}` (wraps `_materialize`). Keep `TaskSpec`/`CheckPlan`/`order_tasks`/`baseline_fails`/`_materialize`/`_parse_json`; DELETE `decompose_notes`,`synthesize_check`,`_synth_or_none`,`run_intake`,`_advance_target` (orchestration moves to the skill). `_advance_target` logic (ff-merge) becomes a new deterministic `cub advance-target --target --branch` subcommand.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_intake.py
import json
from tests.test_cli_core import _run, _repo

def test_order_tasks(tmp_path):
    tasks = json.dumps([{"id":"b","title":"b","goal":"g","constraints":[],"depends_on":["a"]},
                        {"id":"a","title":"a","goal":"g","constraints":[],"depends_on":[]}])
    rc, out = _run(["order-tasks","--tasks-json",tasks]); assert json.loads(out)["ordered"] == ["a","b"]

def test_baseline_guard(tmp_path):
    repo = _repo(tmp_path)
    cj = json.dumps({"check_command":"test -f solution.py","test_files":{}})
    rc, out = _run(["baseline-guard","--target",repo,"--check-json",cj]); assert json.loads(out)["fails"] is True
    cj2 = json.dumps({"check_command":"true","test_files":{}})
    rc, out = _run(["baseline-guard","--target",repo,"--check-json",cj2]); assert json.loads(out)["fails"] is False
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the subcommands (parse JSON args → `TaskSpec`/`CheckPlan` → call the kept functions). Add `advance-target` (ff-merge then fallback merge of `--branch` into `--target`, returns `{"merged":bool}`). Delete the retired intake functions + their tests (`tests/test_intake_run.py`, the decompose/synth/check-prompt tests) — they test retired model code; replace with the CLI tests above + keep `tests/test_intake_order.py` (still valid).
- [ ] **Step 4: Run** full suite → green.
- [ ] **Step 5: Commit** `feat(cub): intake deterministic subcommands; retire intake model fns` & push.

---

### Task 4: Reviewer-Intelligence deterministic subcommands + retire RI model code

**Files:** Modify `overseer/cli.py`, `overseer/probes.py`, `overseer/goldset.py`; delete `overseer/learning.py`; Test `tests/test_cli_ri.py`.

**Interfaces — Produces (all pure-local):** `feedback-add`, `principle-add`, `principles-list`, `principle-retire`, `gold-add`, `gold-list`, `probe-add`, `probe-grade` (wraps `probes.grade_probe`), `probe-list --status`, `clean-streak-bump/reset` + `set-calibrated`, and `score-tally --pairs-json <[[reviewer,human],...]>` → `{"overall":float,"n":int}` (pure agreement math the session feeds reviewer-vs-human verdict pairs into). DELETE `evaluator.review_artifact`, `probes.autograde`/`generate_probes`/`run_probe_cycle`, `goldset.score_agreement` (model path), `learning.py`. Keep `goldset.gold_from_feedback`, `probes.is_clean`/constants, all store calibration helpers.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_ri.py
import json
from overseer.store import Store
from tests.test_cli_core import _run

def test_score_tally():
    pairs = json.dumps([["pass","pass"],["fail","pass"],["fail","fail"]])
    rc, out = _run(["score-tally","--pairs-json",pairs])
    assert abs(json.loads(out)["overall"] - 2/3) < 1e-9 and json.loads(out)["n"] == 3

def test_principle_add_list(tmp_path):
    db = str(tmp_path/"o.db"); Store(db)
    _run(["principle-add","--db",db,"--id","p1","--text","x","--domain","stop-gate"])
    rc, out = _run(["principles-list","--db",db]); assert [p["id"] for p in json.loads(out)] == ["p1"]

def test_probe_grade_creates_gold(tmp_path):
    db = str(tmp_path/"o.db"); s = Store(db)
    s.add_principle("p1","x","stop-gate"); s.add_probe("pr1","p1","scn","cand","fail",1,"pass",0.4,"surfaced")
    rc, out = _run(["probe-grade","--db",db,"--probe-id","pr1","--verdict","fail"])
    assert rc == 0 and len(s.list_gold_items()) == 1
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the subcommands (thin wrappers over existing store/probes/goldset functions; `score-tally` computes `sum(r==h)/n`). Delete the retired functions + their tests (`tests/test_learning*`, `tests/test_probes_cycle.py` autograde/run_probe_cycle cases, `tests/test_goldset*` score_agreement-via-backend cases, evaluator review_artifact tests). Keep tests for kept math (is_clean, gold_from_feedback, store calibration).
- [ ] **Step 4: Run** full suite → green.
- [ ] **Step 5: Commit** `feat(cub): RI deterministic subcommands; retire RI model code` & push.

---

### Task 5: `cub doctor` + `cub dashboard` + final CLI cleanup

**Files:** Modify `overseer/cli.py`; Test `tests/test_cli_doctor.py`.

**Interfaces — Produces:** `dashboard --db [--port]` (lazy-imports + launches `overseer.dashboard.app`); `doctor` → prints checks and returns 0 iff: `claude_backend`/`worker` modules absent, `claude_agent_sdk` not importable/needed, no `run`/`resume` model subcommands remain. `doctor` must NOT require an API key or make any network call.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_doctor.py
import importlib
from tests.test_cli_core import _run

def test_doctor_ok():
    rc, out = _run(["doctor"])
    assert rc == 0 and "ok" in out.lower()

def test_retired_modules_absent():
    for m in ("overseer.claude_backend","overseer.worker","overseer.learning"):
        assert importlib.util.find_spec(m) is None

def test_dashboard_cli_launches(tmp_path, monkeypatch):
    import sys, types
    fake = types.ModuleType("uvicorn"); calls = {}
    fake.run = lambda app, host=None, port=None: calls.update(port=port)
    monkeypatch.setitem(sys.modules, "uvicorn", fake)
    rc, _ = _run(["dashboard","--db",str(tmp_path/"o.db"),"--port","9100"])
    assert rc == 0 and calls["port"] == 9100
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** `dashboard` (as the retired CLI had it — lazy import uvicorn + `create_app`) and `doctor` (filesystem/import checks only). Ensure NO subcommand named `run`/`resume`/`recover`/`intake`/`learn`/`eval-reviewer` that calls a model remains (those are now plugin commands). 
- [ ] **Step 4: Run** full suite → green. Confirm `grep -r "claude_agent_sdk\|claude_backend\|run_agent" overseer/` returns nothing.
- [ ] **Step 5: Commit** `feat(cub): doctor + dashboard; final deterministic-CLI cleanup` & push.

---

### Task 6: Plugin scaffold + worker/reviewer subagents

**Files:** Create `cub/.claude-plugin/plugin.json`, `cub/agents/cub-worker.md`, `cub/agents/cub-reviewer.md`; Test `tests/test_plugin_structure.py`.

**Interfaces — Produces:** a valid plugin manifest + two subagent definitions invoked by name from the skills.
- `plugin.json`: `{"name":"cub","version":"0.1.0","description":"...","agents":["./agents/cub-worker.md","./agents/cub-reviewer.md"],"commands":[...6...],"skills auto-discovered"}`.
- `cub-worker.md` frontmatter: `name: cub-worker`, `description`, `tools: Read, Write, Edit, Bash`, `model: sonnet`. Body: do the GOAL in the working directory; **use repo-root-relative paths only, never absolute**; honor constraints; when done, stop. (Mirrors retired `worker._system_prompt`.)
- `cub-reviewer.md` frontmatter: `name: cub-reviewer`, `description`, `tools: Read, Grep, Glob, Bash`, `model: sonnet`. Body: given a diff + active principles, return STRICT JSON `{"verdict":"pass|fail","confidence":0..1,"applied_principles":[ids],"revision_instructions":"..."}`; judge against the stated bar + principles, not taste. (Mirrors retired `evaluator.review_artifact` prompt.)

- [ ] **Step 1: Write the failing test**
```python
# tests/test_plugin_structure.py
import json, pathlib, re
ROOT = pathlib.Path("cub")
def _front(p):
    t = p.read_text(); m = re.search(r"^---\n(.*?)\n---", t, re.DOTALL); return m.group(1) if m else ""
def test_manifest_valid():
    m = json.loads((ROOT/".claude-plugin"/"plugin.json").read_text())
    assert m["name"] == "cub" and m["agents"]
def test_worker_agent_frontmatter():
    f = _front(ROOT/"agents"/"cub-worker.md")
    assert "name: cub-worker" in f and "Bash" in f
def test_reviewer_agent_frontmatter():
    f = _front(ROOT/"agents"/"cub-reviewer.md")
    assert "name: cub-reviewer" in f
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the manifest + two `.md` agents with the frontmatter + bodies described above (full prose, no placeholders — port the retired system prompts).
- [ ] **Step 4: Run** `tests/test_plugin_structure.py` + full suite → green.
- [ ] **Step 5: Commit** `feat(cub): plugin manifest + worker/reviewer subagents` & push.

---

### Task 7: Skills (orchestrator, intake, reviewer-intelligence)

**Files:** Create `cub/skills/cub-orchestrator/SKILL.md`, `cub/skills/cub-intake/SKILL.md`, `cub/skills/cub-reviewer-intelligence/SKILL.md`; Test extend `tests/test_plugin_structure.py`.

**Interfaces — Produces:** three skills whose bodies are step-by-step procedures the session follows, each citing exact `cub` CLI calls + subagent dispatches.
- `cub-orchestrator`: the loop — `cub job-create` → for n in range(max_iterations): dispatch `cub-worker` (goal + prior revision) → `cub commit` → `cub check` (fail ⇒ record fail iteration, continue) → dispatch `cub-reviewer` with `cub diff` + `cub principles-list` → `cub iter-add` → pass ⇒ `cub job-set-status passed`, stop; identical repeated failure ⇒ escalate. Resume: read `cub job-status`/`iter-list` + worktree.
- `cub-intake`: decompose notes → tasks (session reasoning, repo-relative paths only) → `cub order-tasks` → per task: synthesize a check (session) → `cub baseline-guard` (regenerate once, else mark check_unverified + skip dependents) → `cub materialize` → run via the orchestrator skill → on pass `cub advance-target`; halt dependents on failure; group by batch_id.
- `cub-reviewer-intelligence`: `/cub-learn` = distill feedback → candidate principles (session) → `cub principle-add` (dedup) → probe cycle: generate contrast probes (session) → autograde each by dispatching `cub-reviewer` → `cub probe-add`/clean-streak/`set-calibrated`; `/cub-review` = surface low-confidence iters (`cub iter-list` where needs_review) + contested probes (`cub probe-list --status surfaced`) for human grading; eval = dispatch `cub-reviewer` over `cub gold-list` items → `cub score-tally`. Invariant: only human grades call `cub gold-add` (synthetic never).

- [ ] **Step 1: Write the failing test**
```python
# tests/test_plugin_structure.py (add)
import pathlib, re
ROOT = pathlib.Path("cub")
def test_skills_present_and_reference_cli():
    for slug in ("cub-orchestrator","cub-intake","cub-reviewer-intelligence"):
        body = (ROOT/"skills"/slug/"SKILL.md").read_text()
        assert re.search(r"^---\nname: %s" % slug, body)
        assert "cub " in body  # cites the cub CLI
    orch = (ROOT/"skills"/"cub-orchestrator"/"SKILL.md").read_text()
    assert "cub-worker" in orch and "cub-reviewer" in orch and "cub check" in orch
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the three `SKILL.md` files (frontmatter `name`/`description`; full procedural bodies as above, with exact CLI invocations + subagent dispatch instructions + the preserved invariants).
- [ ] **Step 4: Run** `tests/test_plugin_structure.py` + full suite → green.
- [ ] **Step 5: Commit** `feat(cub): orchestrator/intake/reviewer-intelligence skills` & push.

---

### Task 8: Slash commands + install README

**Files:** Create `cub/commands/{cub-run,cub-intake,cub-review,cub-learn,cub-status,cub-dashboard}.md`, `cub/README.md`; Test extend `tests/test_plugin_structure.py`.

**Interfaces — Produces:** six commands; each frontmatter has `description` (+ `allowed-tools` where useful) and a body that invokes the matching skill with `$ARGUMENTS`:
- `cub-run` → run `cub-orchestrator` on the brief in `$ARGUMENTS`.
- `cub-intake` → run `cub-intake` on `<notes> <target>` from `$ARGUMENTS`.
- `cub-review`/`cub-learn` → the RI skill's review/learn procedures.
- `cub-status` → `!`cub job-list --db <db>`` summary.
- `cub-dashboard` → `cub dashboard --db <db>`.
`README.md`: how to install (copy/symlink `cub/` into `~/.claude/plugins/cub` or add the repo as a local marketplace) and enable in `settings.json`; states it runs on the Claude plan, no API key, no `claude-agent-sdk`.

- [ ] **Step 1: Write the failing test**
```python
# tests/test_plugin_structure.py (add)
import pathlib
ROOT = pathlib.Path("cub")
def test_commands_present():
    for c in ("cub-run","cub-intake","cub-review","cub-learn","cub-status","cub-dashboard"):
        p = ROOT/"commands"/(c+".md"); assert p.exists() and "description" in p.read_text()
def test_manifest_lists_all_commands():
    import json
    m = json.loads((ROOT/".claude-plugin"/"plugin.json").read_text())
    assert len(m["commands"]) == 6
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the six command files + README; update `plugin.json` `commands` to list all six.
- [ ] **Step 4: Run** full suite → green.
- [ ] **Step 5: Commit** `feat(cub): slash commands + install README` & push.

---

### Task 9: Live verification (Claude Code, on the plan)

**Files:** none (verification); record results in `cub/VERIFICATION.md`.

- [ ] **Step 1:** Install/enable the `cub` plugin (per README) in this Claude Code.
- [ ] **Step 2:** `/cub-run briefs/warmup.yaml` on a fresh throwaway repo → `cub-worker` builds it → `cub check` + `cub-reviewer` → job `passed` (confirm via `/cub-status`).
- [ ] **Step 3:** `/cub-intake` on a 2-task sample notes file + fresh repo → ordered briefs, baseline-guarded, both built; dependent built on the first.
- [ ] **Step 4:** `/cub-learn` then `/cub-review` → a principle distilled + a probe surfaced/graded; `/cub-dashboard` shows jobs.
- [ ] **Step 5:** Record outcomes + any fixes in `cub/VERIFICATION.md`; confirm no API key set and `grep -ri claude_agent_sdk overseer/ cub/` is empty. Commit `docs(cub): live verification on the plan` & push.

---

## Verification (end-to-end)
Offline: `.venv/bin/python -m pytest -q` green (deterministic CLI + plugin-structure tests; no network). Live (Claude Code on the plan): the Task 9 steps. No `claude-agent-sdk`/API key anywhere.

## Self-review notes
- Spec coverage: deterministic CLI (T1–T5) reuses store/worktree/check/intake-det/RI-math/dashboard; retires SDK/auth/model code (T1,T3,T4,T5); plugin manifest+subagents (T6); skills for loop/intake/RI (T7); commands+install (T8); live proof (T9). Dashboard reused (T5). Out-of-scope (ops/Phase-3, unattended-cloud) excluded.
- Invariants preserved: objective check gate (T2 `check`, T7 orchestrator), baseline guard (T3,T7), RI human-only gold (T4 `gold-add` only via probe-grade/feedback, T7 invariant), repo-relative paths (T6 worker prompt).
- Type consistency: subcommand names + JSON shapes are referenced identically across the CLI tasks and the skills (T7) that call them.
- Tests for retired modules are deleted in the task that retires them (T1,T3,T4) to keep the suite green and honest.
