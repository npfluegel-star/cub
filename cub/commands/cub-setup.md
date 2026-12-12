---
description: Bootstrap the cub CLI on any machine -- installs from the bundled wheel first (fully offline), falls back to git, verifies, and reports the resolved DB path
argument-hint: (no arguments needed)
allowed-tools: Bash
---

# CUB Setup

Bootstrap `cub` for use on this machine. Idempotent: safe to run on an already-configured machine.

## Inputs

`$ARGUMENTS` is ignored. No arguments are required.

## Procedure

Invoke the **cub-setup** skill.

Install order:
1. If `cub` is already on PATH -- done (run `cub doctor` and report).
2. Install from the bundled wheel: `python3 -m pip install --user "$CLAUDE_PLUGIN_ROOT"/dist/overseer-*.whl` (fully offline -- no git, no PyPI).
3. Fallback: `pipx install git+https://github.com/npfluegel-star/cub.git`
4. Fallback: `python3 -m pip install --user git+https://github.com/npfluegel-star/cub.git`
5. If all fail: report a clear actionable error. Do NOT crash.

The base install is LIGHT (no [ml] extras). The `[ml]` extra is optional for power users.

Report success (cub version + DB location) or a clear actionable error if installation fails.
