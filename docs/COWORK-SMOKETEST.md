# CUB — Cowork Smoke-Test Checklist

**USER-RUN.** This checklist is for a person running a real Claude Cowork session. It takes approximately 10 minutes. Work through each step, record the actual result in the box, and report back when done. Your results are the gate before broad team handoff.

---

## Before you start

- You need an active Claude Cowork session.
- Have a small test folder ready (a folder with a few text files, notes, or documents — any content is fine).
- For each step: read the **Expected result**, do the action, then fill in **Actual result**.

---

## Step 1 — Install the plugin

**Action:** In the Cowork plugin manager, add `npfluegel-star/cub` as a marketplace source, then install the `cub` plugin.

**Expected result:** The `cub` plugin appears in your installed plugins list.

**Actual result:**
```
[ ] Plugin appeared in installed list
[ ] Plugin did NOT appear
Notes:
```

---

## Step 2 — Run `/cub-setup` (bundled-wheel install)

**Action:** In your Cowork session, run `/cub-setup`.

**Expected result:** The skill installs the `cub` CLI from the bundled wheel that ships inside the plugin (`pip install --user .../overseer-*.whl`). This is an offline install — no git or PyPI required. It should report success and show a READY verdict. Record whether it worked and note any error.

**Key question this step answers:** Does Cowork have `pip` available in its VM?

**Actual result:**
```
[ ] Bundled-wheel install succeeded — READY verdict shown
[ ] Install FAILED
pip available in Cowork VM?  [ ] Yes   [ ] No
Python version shown (if any):
Error message (if any):
```

---

## Step 3 — Run `cub doctor` — verify READY verdict

**Action:** After `/cub-setup`, either read the health check it ran automatically, or run `cub doctor` yourself in the Cowork session.

**Expected result:** A health report covering:
- `python_version` — should be 3.11 or higher
- `cub_on_path` — true (cub CLI is reachable)
- `git_available` — true or false (either is fine here; git is optional for knowledge work)
- `db_path` — the path to the active database
- Overall verdict: **READY**

**Actual result:**
```
python_version:
cub_on_path:    [ ] true   [ ] false
git_available:  [ ] true   [ ] false
db_path:
Verdict:        [ ] READY   [ ] NOT READY
Issues noted (if any):
```

---

## Step 4 — Run `/cub-briefing`

**Action:** In your Cowork session, run `/cub-briefing`.

**Expected result:** The command fires and returns a briefing — project state, pending jobs, any items that need your attention. This is the manual version of the session-start hook (hooks do not auto-fire in Cowork; you invoke `/cub-briefing` yourself when you want an update).

**Actual result:**
```
[ ] Command fired and returned output
[ ] Command failed / error
Output summary (one line):
```

---

## Step 5 — Run a `kind=cowork` program on your test folder

**Action:** Point your Cowork session at the small test folder you prepared. Then run:

```
/cub-program --kind cowork "Summarise the documents in this folder"
```

**Expected result:** The program runs end-to-end on plain files (no git required). It produces at least one output file artifact (a memo, summary, or note) in the folder. The program should complete without errors.

**Key questions this step answers:** Does `kind=cowork` run on plain files with no git? Does CUB produce file artifacts?

**Actual result:**
```
[ ] Program ran end-to-end without errors
[ ] Program failed / errored
Artifact produced?  [ ] Yes — filename:                   [ ] No
Notes:
```

---

## Step 6 — Check git availability in the Cowork VM

**Action:** From within the Cowork session (using a Bash tool call or any terminal access), run:

```
git --version
```

**Expected result:** This tells us whether git is available in the Cowork runtime. This is currently unconfirmed and is a key input for Phase B (git-decoupling / plain-files mode). Git is NOT required for knowledge-work programs (`kind=cowork`), but the answer matters for the handoff.

**Actual result:**
```
[ ] git is available   Version:
[ ] git is NOT available   Error:
```

---

## Done — report back

Copy this completed checklist (or take a screenshot) and share it. Key findings to report:

1. Does `/cub-setup` succeed? Does Cowork have `pip`?
2. What does `cub doctor` report (python version, cub on PATH, READY verdict)?
3. Does `/cub-briefing` fire correctly?
4. Does a `kind=cowork` program run on plain files and produce an artifact?
5. Is git available in the Cowork VM?

These results will be used to finalise Phase B (git-decoupling / plain-files mode) and confirm which CUB features are available in Cowork, and to clear the gate for broad team handoff.
