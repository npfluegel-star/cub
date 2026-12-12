---
name: cub-setup
description: "Bootstrap the cub CLI on any machine. Idempotent and fail-safe: checks PATH, installs from the bundled wheel first (no git needed; DOES require network), falls back to git, and reports success or a clear actionable error."
---

# CUB Setup Skill

Bootstrap `cub` for use on this machine. This skill is idempotent -- safe to run on a machine where `cub` is already installed.

## Step 1 -- Check if `cub` is already on PATH

Run:

```bash
command -v cub
```

If `cub` is found (exit 0):
- Run `cub doctor` to confirm the installation is healthy.
- Report: `cub is ready. DB location: <path from cub doctor>`.
- **Stop -- nothing else to do.**

## Step 2 -- Install `cub`

`cub` is not on PATH. Attempt installation in the following order:

### 2a -- PREFERRED: Install from the bundled wheel (offline, no git, no PyPI)

The plugin ships a pre-built wheel at `$CLAUDE_PLUGIN_ROOT/dist/overseer-*.whl`.
The base install is LIGHT (no [ml] extras) so it is fast and safe for non-technical users.

> **This is genuinely offline as of 2026-07-30 — and was not before.** The earlier claim was false: the
> wheel declared five runtime dependencies, none were vendored, and `--no-index` failed on the first.
> With network it pulled ~17 packages including compiled `pydantic-core`, so it could not install at all
> on a laptop that blocks PyPI — which is the machine a colleague at a firm is most likely to have.
> Fixed by moving the four web packages to a `dashboard` extra (they are imported lazily and only
> `cub dashboard` ever needed them) and vendoring `pyyaml` beside the wheel. **Verified: a clean venv
> with `--no-index` installs 2 packages and reports `READY ✓`.**

Use `python3 -m pip`, never bare `pip` -- stock macOS ships `pip3` and **no `pip` at all**, so a bare
`pip` here is the single most likely reason setup silently fails:

```bash
python3 -m pip install --user --no-index --find-links "$CLAUDE_PLUGIN_ROOT"/dist "$CLAUDE_PLUGIN_ROOT"/dist/overseer-*.whl
```

`--no-index --find-links` is what makes this work with no network: it tells pip to resolve every
dependency from the plugin's own `dist/` directory and never reach out. Drop both flags only if the
vendored `pyyaml` does not match your Python version, in which case pip will fetch just that one.

If that fails with `externally-managed-environment` (PEP 668 -- Homebrew and python.org builds), use
pipx, which is the supported route on a modern Mac:

```bash
python3 -m pip install --user pipx || brew install pipx
python3 -m pipx install "$CLAUDE_PLUGIN_ROOT"/dist/overseer-*.whl
```

If `$CLAUDE_PLUGIN_ROOT` is not set or the wheel path is not resolvable (glob expands to nothing), skip to step 2b.

If the wheel install succeeds, go to Step 3.

> **Power-user note:** the `[ml]` extra (numpy, scikit-learn, sentence-transformers) is
> OPTIONAL and NOT installed by default. To add it:
> ```bash
> python3 -m pip install --user "$CLAUDE_PLUGIN_ROOT"/dist/overseer-*.whl"[ml]"
> ```
> Or from git: `python3 -m pip install --user "git+https://github.com/npfluegel-star/cub.git[ml]"`

### 2b -- Fallback: install from git via `pipx`

If the bundled wheel path is not resolvable, fall back to a network install.

Try `pipx` first (preferred for isolation):

```bash
pipx install git+https://github.com/npfluegel-star/cub.git
```

If `pipx` is not available (command not found), skip to step 2c.

If `pipx install` succeeds, go to Step 3.

### 2c -- Fallback: `python3 -m pip install --user` from git

```bash
python3 -m pip install --user git+https://github.com/npfluegel-star/cub.git
```

If `pip` is also unavailable, report the failure clearly (see Step 4 -- Failure handling) and stop. Do NOT crash or raise an exception.

## Step 3 -- Verify installation

Verify that `cub` is now usable:

```bash
cub --help
```

If that fails (e.g. PATH not yet updated), try the `python -m overseer` fallback:

```bash
python -m overseer --help
```

If either succeeds, proceed to Step 3b.

## Step 3b -- Run `cub doctor` and show the readiness verdict

After a successful install, always run the health check:

```bash
cub doctor
```

**If `cub: command not found`, this is the single most common failure and it is silent** — the plugin
installs, its commands appear in the menu, and every hook is `command -v cub || exit 0`, so nothing
errors and nothing works. `python3 -m pip install --user` puts `cub` in a directory macOS does **not**
have on PATH. Fix it explicitly:

```bash
# find where it landed, then put that directory on PATH permanently (macOS uses zsh)
PYBIN="$(python3 -c 'import site,os;print(os.path.join(site.USER_BASE,"bin"))')"
echo "export PATH=\"$PYBIN:\$PATH\"" >> ~/.zshrc
export PATH="$PYBIN:$PATH"
cub doctor
```

Then **restart Claude Code** so its hooks pick up the new PATH. Until you do, `python3 -m overseer
doctor` works as a stand-in:

```bash
python3 -m overseer doctor
```

Show the last line of the output to the user — it will be either:
- `READY ✓` — the install is healthy and the user can start using cub.
- `NOT READY: <issue>` — surface the issue so the user can fix it before proceeding.

This is the **final step** of setup. Always display the readiness verdict.

## Step 4 -- Report outcome

### Success

Report:
- Installation method used (already present / bundled wheel / pipx / pip from git)
- CUB version (from `cub --help` if available)
- Resolved DB path: run `cub doctor --json` and extract `db_path` (or note that it defaults to `<cwd>/.cub/state.db` for the current directory, falling back to `~/.cub/state.db`)
- **Readiness verdict** from `cub doctor` (the `READY ✓` or `NOT READY: <issue>` line).
- **If `cub` installed but is not on PATH, do not report success.** Walk the user through the PATH
  fix in Step 3 and re-run `cub doctor` — a plugin whose hooks all no-op is indistinguishable from a
  working one, which is the worst outcome this skill can produce.

### Failure

Report a clear, actionable message. Do NOT crash. Always report gracefully:
- Which step failed (bundled wheel / pipx / pip / network)
- What the user can do to fix it:
  - Ensure `$CLAUDE_PLUGIN_ROOT` is set to the plugin root (the `cub/` directory)
  - Install pipx: `python3 -m pip install --user pipx`
  - Or clone the repo and run: `python3 -m pip install -e .`
  - Or check network access and retry

## Invariants

- Idempotent: running this skill multiple times is always safe.
- Fail-safe: every network or tool failure is caught and reported, not re-raised.
- Install order: bundled wheel FIRST (offline), then pipx from git, then pip from git, then clear error.
- Base install is LIGHT: no [ml] extras in the primary path. [ml] is optional/power-user only.
- `python -m overseer` works as a fallback when `cub` shebang PATH issues arise.
- The DB path is per-project: `<cwd>/.cub/state.db` when the `.cub/` dir is writable in the current directory, otherwise `~/.cub/state.db`.
- `CUB_STATE_DB` env var overrides the default DB path.
- `--db` flag overrides everything.
