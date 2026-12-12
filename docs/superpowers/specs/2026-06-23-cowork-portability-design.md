# Make cub a Universal, Cowork-Ready Plugin (portable + git-decoupled) — Design

## Problem
The user wants cub to be a universal plugin a **non-technical coworker** downloads in their **Claude Cowork** to
get better results on long projects — like it works in the terminal (Claude Code). Two blockers: cub is
**author-locked** (CLI is an editable install with a shebang hardcoded to the author's `.venv`; not on PyPI; DB
defaults to a shared `~/.cub/state.db`) and **git-bound** (every program creates a git worktree per task — a
non-coder pointing at a folder of notes has no repo).

## Research facts (Claude Cowork)
- Cowork (GA ~2026-04) = desktop knowledge-work companion to Claude Code; **same file-based plugin format**
  (plugin.json + skills/ + commands/ + .mcp.json); **Skills portable** across Code/Cowork/web; local VM with
  bash/filesystem/python/MCP.
- **Hooks are Claude-Code-only** → the SessionStart briefing won't fire in Cowork; the briefing must be a
  command/skill there.
- **UNCONFIRMED:** whether Cowork's VM allows `pip install` and `git`. → resolved by a user-run smoke-test.

## Decisions (user)
1. Coworker = **non-technical knowledge worker** → **git-decoupling required** (plain-folders, no worktrees).
2. **Package the CLI + smoke-test Cowork FIRST** (keep the deterministic CLI; make it installable; learn the
   runtime before the deep refactor) — not an MCP rewrite (revisit later).

## Phase A — Distribution & Portability (Claude-Code-verifiable now)
- PA1 distributable CLI: real version; clean `pip install` entry point (no author-path shebang); a one-step
  `/cub-setup` bootstrap so a non-author gets `cub` on PATH (bundle `overseer` with the plugin or pip-from-git).
- PA2 per-project DB isolation (default `<project>/.cub/state.db` or `cub.db`; document `CUB_STATE_DB`).
- PA3 `cub doctor`/`cub setup` env/health check (python, cub-on-PATH, git present?, DB writable, plugin wiring).
- PA4 remote marketplace (`/plugin marketplace add npfluegel-star/cub` from GitHub) + INSTALL.md for Code+Cowork;
  note hooks are Code-only → Cowork uses `/cub-briefing`.
- PA5 Cowork smoke-test checklist (USER-RUN): install in real Cowork, run `/cub-setup`, fire a skill + CLI +
  `/cub-briefing`, report what works (pip? git? commands/skills?). Resolves the unconfirmed facts.

## Phase B — Git-decoupled knowledge work
- PB1 **plain-files mode**: a job runs on a working FOLDER with no git worktree/branch; orchestrator commit/
  advance-target become no-ops in plain mode; state in the store. Git-mode stays intact for coding.
- PB2 `cub-cowork-framer`: knowledge-work objective → plain-files tasks (research/writing/diligence), kind=cowork,
  no git. (Outward-action drafts OUT of scope; read-only grounding guard already blocks connector writes.)
- PB3 cowork kind in cub-program-orchestrator (replace the deferred stub; drive plain-files; kind-aware report).
- PB4 briefing as a command/skill independent of the Code-only hook (Cowork proactive surface).
- PB5 live verification: a knowledge-work program on a plain folder, no git, end-to-end.

## Constraints / integrity
Additive/backward-compat (git-mode untouched for Claude Code coding/self-build; plain-files + cowork are new
modes); existing 682 tests stay green; pure-local deterministic CLI/store; read-only grounding stays enforced
(cowork safe by construction); commit+push per task; built BY cub.

## Testing
Offline: installable CLI (entry point, no author path) + per-project DB + doctor/setup; remote marketplace +
INSTALL docs; plain-files mode (job runs on a folder, no git) + cowork-framer + cowork kind + briefing-as-command.
Live: PB5 plain-folder knowledge-work program (no git). USER-RUN: PA5 Cowork smoke-test.

## Out of scope
MCP rewrite (deferred); outward-action drafts/sends (read-only only); publishing to PyPI (optional later — git/
bundle install is enough); driving Cowork from here (user verifies).
