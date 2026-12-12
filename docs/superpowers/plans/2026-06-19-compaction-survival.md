# Compaction / Session-State Survival — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A `cub` SessionStart hook re-injects a project's durable working-state on every reset (including **compaction**), so long Claude Code runs recover their thread instead of losing it — backed by a deterministic `cub state` CLI + a discipline skill.

**Architecture:** Add session-state tables to the `Store` (migration v4); a deterministic `cub state-*` CLI keyed by project (cwd), defaulting to a shared state DB (`CUB_STATE_DB` env or `~/.cub/state.db`); a fail-safe `cub` SessionStart hook (`startup|resume|compact`) that emits the active project's state as `additionalContext`; a `cub-session` skill (the upkeep discipline) + a `/cub-resume` manual trigger.

**Tech Stack:** Python 3.11+ stdlib + existing `overseer` package + pytest; Claude Code plugin (hooks.json + bash/py hook script). Repo `C-U-B/` (repo root); tests `.venv/bin/python -m pytest -q`; CLI entry `cub`.

## Global Constraints
- Spec: `docs/superpowers/specs/2026-06-19-compaction-survival-design.md`.
- `cub state-*` is **pure-local** (sqlite only, no Claude/network). Owns migration **version 4**.
- State DB path = `os.environ.get("CUB_STATE_DB", os.path.expanduser("~/.cub/state.db"))` (create parent dir if missing). The hook + CLI must agree on this default so they share the DB without config.
- **Project key = cwd** (the hook uses `$CLAUDE_PROJECT_DIR`, falling back to `$PWD`).
- Hook is **fail-safe**: any error / no active state → exit 0 with NO additionalContext (never break a session). Injects ONLY when an `status='active'` record exists for the project.
- Backward-compat: migration v4 additive; existing 106 tests stay green. Commit + `git push origin main` after each task.
- Ground every `cub` call in the skill/command against the real CLI (extend the coherence guard).

## File structure
- `overseer/store.py` — MODIFY: migration v4 (`session_state`, `session_plan`, `session_decision`) + methods.
- `overseer/cli.py` — MODIFY: `state-set`/`state-plan-add`/`state-plan-check`/`state-decision-add`/`state-get`/`state-list` (default DB via `CUB_STATE_DB`).
- `cub/hooks/hooks.json` + `cub/hooks/session-start.sh` — NEW.
- `cub/skills/cub-session/SKILL.md`, `cub/commands/cub-resume.md` — NEW; `cub/.claude-plugin/plugin.json` — add the command + (hooks auto-discovered via hooks.json).
- Tests: new `tests/test_cli_state.py`, `tests/test_session_hook.py`; extend `tests/test_plugin_structure.py`/`test_plugin_cli_coherence.py`.

---

### Task 1: `cub state` CLI + migration v4

**Files:** Modify `overseer/store.py`, `overseer/cli.py`; Test `tests/test_cli_state.py`.

**Interfaces — Produces (pure-local, default DB via `CUB_STATE_DB`):**
- Migration v4: `session_state(project TEXT PRIMARY KEY, goal TEXT, current_focus TEXT, next_action TEXT, status TEXT NOT NULL DEFAULT 'active', updated_at REAL)`; `session_plan(id TEXT PRIMARY KEY, project TEXT, item TEXT, done INTEGER NOT NULL DEFAULT 0, created_at REAL)`; `session_decision(id TEXT PRIMARY KEY, project TEXT, text TEXT, created_at REAL)`.
- `Store.set_session_state(project, goal=None, current_focus=None, next_action=None, status=None)` (upsert; only overwrites provided fields; stamps updated_at); `get_session_state(project) -> dict|None`; `add_plan_item(project, item) -> id`; `check_plan_item(project, item) -> int` (mark matching item done, return count); `list_plan(project) -> list`; `add_decision(project, text) -> id`; `list_decisions(project) -> list`; `list_active_projects() -> list`.
- CLI subcommands (default `--db` resolves to `CUB_STATE_DB`): `state-set --project [--goal --current-focus --next-action --status]`; `state-plan-add --project --item`; `state-plan-check --project --item`; `state-decision-add --project --text`; `state-get --project [--format text|json]`; `state-list`. `state-get --format text` returns the injection blob (see Step 3).

- [ ] **Step 1: Write the failing test**
```python
# tests/test_cli_state.py
import json, os
from overseer import cli

def _run(args, db):
    import io, contextlib
    os.environ["CUB_STATE_DB"] = db
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(args)
    return rc, buf.getvalue().strip()

def test_set_get_roundtrip(tmp_path):
    db = str(tmp_path/"s.db"); P = "/proj/a"
    _run(["state-set","--project",P,"--goal","ship X","--next-action","write tests"], db)
    rc, out = _run(["state-get","--project",P,"--format","json"], db)
    d = json.loads(out); assert d["goal"]=="ship X" and d["next_action"]=="write tests" and d["status"]=="active"

def test_plan_and_decisions(tmp_path):
    db = str(tmp_path/"s.db"); P = "/proj/b"
    _run(["state-set","--project",P,"--goal","g"], db)
    _run(["state-plan-add","--project",P,"--item","step one"], db)
    _run(["state-plan-add","--project",P,"--item","step two"], db)
    _run(["state-plan-check","--project",P,"--item","step one"], db)
    _run(["state-decision-add","--project",P,"--text","use sqlite"], db)
    rc, out = _run(["state-get","--project",P,"--format","json"], db)
    d = json.loads(out)
    assert [(p["item"],p["done"]) for p in d["plan"]] == [("step one",1),("step two",0)]
    assert d["decisions"][0]["text"] == "use sqlite"

def test_text_blob_and_active_only(tmp_path):
    db = str(tmp_path/"s.db")
    _run(["state-set","--project","/proj/a","--goal","GA","--next-action","NA"], db)
    _run(["state-set","--project","/proj/done","--goal","GD","--status","done"], db)
    rc, out = _run(["state-get","--project","/proj/a","--format","text"], db)
    assert "GA" in out and "NA" in out
    rc, out = _run(["state-list"], db)
    assert "/proj/a" in out and "/proj/done" not in out  # state-list shows ACTIVE only

def test_state_get_missing_is_empty(tmp_path):
    rc, out = _run(["state-get","--project","/nope","--format","text"], str(tmp_path/"s.db"))
    assert rc == 0 and out == ""  # no record -> empty (hook relies on this)

def test_migration_v4(tmp_path):
    import sqlite3
    from overseer.store import Store
    db = str(tmp_path/"s.db"); Store(db)
    tabs = {r[0] for r in sqlite3.connect(db).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"session_state","session_plan","session_decision"} <= tabs
```

- [ ] **Step 2: Run → FAIL** `.venv/bin/python -m pytest tests/test_cli_state.py -q`
- [ ] **Step 3: Implement.** Add `_MIGRATIONS[4]` with the three CREATE TABLEs (match the existing migration pattern). Add the Store methods. In `cli.py`, add the subcommands; resolve default db: `db = args.db or os.environ.get("CUB_STATE_DB") or os.path.expanduser("~/.cub/state.db")` (and `os.makedirs(os.path.dirname(db), exist_ok=True)` if a parent exists). `state-get --format text` builds the injection blob, e.g.:
```
=== CUB session state: {project} (updated {ago}) ===
GOAL: {goal}
PLAN:
  [x] step one
  [ ] step two
DECISIONS:
  - use sqlite
CURRENT FOCUS: {current_focus}
NEXT ACTION: {next_action}
```
Missing record → print nothing, return 0. `state-list` prints active project paths (status='active'), one per line.

- [ ] **Step 4: Run** `pytest tests/test_cli_state.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(cub): session-state CLI + migration v4` & push.

---

### Task 2: SessionStart hook (fires on compaction)

**Files:** Create `cub/hooks/hooks.json`, `cub/hooks/session-start.sh`; Test `tests/test_session_hook.py`.

**Interfaces — Produces:** a hook that, on `startup|resume|compact`, prints `{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"<blob>"}}` when the project has an active state, else nothing (exit 0).

- `hooks.json`:
```json
{"hooks":{"SessionStart":[{"matcher":"startup|resume|compact","hooks":[{"type":"command","command":"bash \"${CLAUDE_PLUGIN_ROOT}/hooks/session-start.sh\"","async":false}]}]}}
```
- `session-start.sh` (fail-safe):
```bash
#!/usr/bin/env bash
dir="${CLAUDE_PROJECT_DIR:-$PWD}"
blob="$(cub state-get --project "$dir" --format text 2>/dev/null)" || exit 0
[ -z "$blob" ] && exit 0
python3 -c 'import json,sys; print(json.dumps({"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":sys.stdin.read()}}))' <<< "$blob" 2>/dev/null || exit 0
```

- [ ] **Step 1: Write the failing test**
```python
# tests/test_session_hook.py
import json, os, subprocess, sys, pathlib

HOOK = str(pathlib.Path("cub/hooks/session-start.sh").resolve())

def _env(db, proj):
    e = dict(os.environ); e["CUB_STATE_DB"]=db; e["CLAUDE_PROJECT_DIR"]=proj
    # ensure `cub` resolves to the venv entry
    e["PATH"] = str(pathlib.Path(sys.executable).parent) + os.pathsep + e.get("PATH","")
    return e

def test_hook_emits_context_for_active_project(tmp_path):
    db = str(tmp_path/"s.db"); proj = "/proj/x"
    from overseer import cli
    os.environ["CUB_STATE_DB"]=db
    cli.main(["state-set","--project",proj,"--goal","ship X","--next-action","do Y"])
    out = subprocess.run(["bash",HOOK], env=_env(db,proj), capture_output=True, text=True).stdout.strip()
    payload = json.loads(out)
    assert payload["hookSpecificOutput"]["hookEventName"]=="SessionStart"
    assert "ship X" in payload["hookSpecificOutput"]["additionalContext"]

def test_hook_silent_when_no_state(tmp_path):
    db = str(tmp_path/"s.db")
    r = subprocess.run(["bash",HOOK], env=_env(db,"/proj/none"), capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == ""

def test_hooks_json_matcher_includes_compact():
    j = json.loads(pathlib.Path("cub/hooks/hooks.json").read_text())
    m = j["hooks"]["SessionStart"][0]["matcher"]
    assert "compact" in m and "startup" in m
```
(Note: the test needs `cub` installed — `.venv/bin/pip install -e .` — or the implementer adjusts the hook test to call `python -m overseer.cli`. Prefer installing `cub`.)

- [ ] **Step 2: Run → FAIL** (`chmod +x` the script).
- [ ] **Step 3: Implement** the two files (+ `.venv/bin/pip install -e .` so `cub` is on PATH for the hook test).
- [ ] **Step 4: Run** `pytest tests/test_session_hook.py -q && pytest -q` → green.
- [ ] **Step 5: Commit** `feat(cub): SessionStart hook re-injects session state on compaction` & push.

---

### Task 3: `cub-session` skill (the upkeep discipline)

**Files:** Create `cub/skills/cub-session/SKILL.md`; Test extend `tests/test_plugin_structure.py`.

**Interfaces — Produces:** a skill instructing the agent, during any long task: at start, `cub state-set --project $PWD --goal ... ` + `cub state-plan-add` the steps; as work proceeds, `cub state-plan-check`, `cub state-decision-add`, and update `--current-focus`/`--next-action`; on finish, `cub state-set --status done`. Explains the payoff (the SessionStart hook re-injects this on compaction). Cites only real `cub state-*` subcommands.

- [ ] **Step 1: Failing test**
```python
# tests/test_plugin_structure.py (add)
import pathlib
def test_cub_session_skill_present():
    body = pathlib.Path("cub/skills/cub-session/SKILL.md").read_text()
    assert "name: cub-session" in body
    for cmd in ("cub state-set","cub state-plan-add","cub state-plan-check","cub state-decision-add"):
        assert cmd in body
    assert "compact" in body  # explains the payoff
```
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the skill (frontmatter `name: cub-session` + description; full procedural body; exact CLI calls).
- [ ] **Step 4: Run** `pytest -q` → green.
- [ ] **Step 5: Commit** `feat(cub): cub-session upkeep skill` & push.

---

### Task 4: `/cub-resume` command + manifest

**Files:** Create `cub/commands/cub-resume.md`; Modify `cub/.claude-plugin/plugin.json`; Test extend `tests/test_plugin_structure.py`.

**Interfaces — Produces:** `/cub-resume` prints/ingests the current project's state via `!cub state-get --project <cwd> --format text` so the human (or agent) can manually reload the thread; `plugin.json` `commands` array lists it (now 7 commands).

- [ ] **Step 1: Failing test**
```python
# tests/test_plugin_structure.py (add)
import json, pathlib
def test_cub_resume_command_and_manifest():
    assert "cub state-get" in pathlib.Path("cub/commands/cub-resume.md").read_text()
    m = json.loads(pathlib.Path("cub/.claude-plugin/plugin.json").read_text())
    assert any("cub-resume" in c for c in m["commands"]) and len(m["commands"]) == 7
```
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement** the command file (frontmatter `description` + body invoking `cub state-get`) + add `./commands/cub-resume.md` to the manifest.
- [ ] **Step 4: Run** `pytest -q` → green.
- [ ] **Step 5: Commit** `feat(cub): /cub-resume command` & push.

---

### Task 5: Live verification

**Files:** append to `cub/VERIFICATION.md`.

- [ ] **Step 1:** `cub state-set` a goal+plan for a temp project; `cub state-get --format text` shows the blob.
- [ ] **Step 2:** Run the hook script with `CLAUDE_PROJECT_DIR` = that project (`CUB_STATE_DB` set) → confirm it emits the SessionStart additionalContext JSON; run it for an unknown project → confirm empty/exit 0.
- [ ] **Step 3 (if installing the plugin):** enable `cub`, set a state, trigger a real compaction or `/clear`, confirm the state re-appears in context. (If not feasible in-session, document the hook-script proof from Step 2 as the mechanism evidence + note install+restart needed for the live in-session firing.)
- [ ] **Step 4:** Note Cowork: whether it loads the hook (verify if possible; else document `/cub-resume` as the manual fallback there).
- [ ] **Step 5:** Record results; commit `docs(cub): compaction-survival live verification` & push.

---

## Verification (end-to-end)
Offline: `.venv/bin/python -m pytest -q` green (state CLI + migration v4 + hook script + plugin structure + coherence). Live: Task 5 — the hook emits the saved state as additionalContext for an active project and stays silent otherwise.

## Self-review notes
- Spec coverage: `cub state` CLI + v4 (T1); SessionStart-hook-on-compact (T2); upkeep skill (T3); `/cub-resume` (T4); live proof (T5). Cowork-hook verification is in T5 (flagged unverified in the spec).
- Fail-safe hook (exit 0 on error/none) + active-only + project-scoped — enforced in T2 script + tested.
- Determinism: `cub state-*` pure-local; default DB via `CUB_STATE_DB`/`~/.cub/state.db` shared by CLI + hook.
- Phantom-flag guard extended to the new skill/command (T3/T4 cite only real `cub state-*` subcommands).
