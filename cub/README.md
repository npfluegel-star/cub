# CUB — Claude's Ultimate Babysitter (Claude Code Plugin)

CUB is an autonomous coding loop packaged as a Claude Code plugin. It drives a worker→reviewer subagent cycle against YAML briefs until acceptance criteria pass or the job escalates for human review.

## How it works

CUB runs entirely on the **Claude plan** — it uses Claude Code's native subagent and skill infrastructure. No API key and no `claude-agent-sdk` are required; every subagent dispatch is handled by the Claude Code harness itself.

---

## Installing the plugin

> **Non-authors:** see [INSTALL.md](../INSTALL.md) for the full quickstart covering both
> Claude Code and Claude Cowork. The short version: add the marketplace, install the plugin,
> then run `/cub-setup` once to install the `cub` CLI.

The repo root is a **remote marketplace** (`npfluegel-star/cub`). Don't hand-edit
`~/.claude/*.json` — use Claude Code's plugin manager so everything stays consistent.
In Claude Code, run:

```text
/plugin marketplace add npfluegel-star/cub
/plugin install cub@cub         # plugin "cub" from marketplace "cub"
/reload-plugins                 # activate skills/commands/hooks WITHOUT a full restart
/cub-setup                      # installs the cub CLI (pipx or python3 -m pip install --user)
```

A plain directory works (no git remote needed for knowledge-work tasks); the SessionStart
compaction-survival hook loads automatically on `/reload-plugins`. The slash commands
listed below then become available.

> **`cub` CLI on PATH:** run `/cub-setup` once — it installs the `cub` CLI via `pipx`
> (preferred) or `python3 -m pip install --user` from GitHub. Verify with `cub doctor`.

---

## Installing the `cub` CLI

Run `/cub-setup` in Claude Code or Claude Cowork — it installs the CLI automatically:

```text
/cub-setup
```

Then verify:

```text
cub doctor
```

**Author / developer editable install:** if you have cloned the repo and want to develop
against the source:

```bash
cd /path/to/C-U-B
python3 -m pip install -e ".[dev]"
```

This exposes the `cub` entrypoint locally. Verify with `cub --help`.

---

## Slash commands

| Command | Description |
|---------|-------------|
| `/cub-do <task>` | **Zero-assembly:** describe a task in natural language → CUB constructs + baseline-guards the check, runs to the convergence reviewer's `done`, and reports (the "give it a task and it just does it" entry point) |
| `/cub-run <brief_path>` | Run the cub-orchestrator on a brief (autonomous loop) |
| `/cub-intake <notes> <target>` | Decompose notes into jobs and drive each through the orchestrator |
| `/cub-resume [project]` | Manually re-load a project's saved session-state (the same blob the SessionStart hook injects after compaction) |
| `/cub-review [db]` | Surface low-confidence iterations and contested probes for human grading |
| `/cub-learn [feedback] [db]` | Distill human feedback into principles; validate with synthetic probes |
| `/cub-status [db]` | Summarize all jobs and their current status |
| `/cub-dashboard [db]` | Open the local web dashboard at `http://127.0.0.1:8000` |

Default database path for all commands: `cub.db` in the current working directory.

---

## Learning loop

CUB captures every gradeable verdict into a private home-level database
(`~/.cub/review.db`). Grade a few runs via `/cub-review` or `cub review-next`
/ `cub review-grade` to calibrate the reviewer and refit the routing bandit.
At 20 gold labels, reward-model training is unlocked (manual + eval-gated).

See **[docs/LEARNING-LOOP.md](../docs/LEARNING-LOOP.md)** for the full operator
guide: grading workflow, thresholds, where data lives, and the guardrails that
keep auto-promotion off.

---

## Architecture

For a full map of CUB's internals — the three databases, the plugin surface, the build cadence, the learning loop, and the integrity guards — see [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).

## Running tests

```bash
python3 -m pip install -e ".[dev]"
python -m pytest -q
```
