# CUB — Installation Quickstart

CUB works in both **Claude Code** (terminal) and **Claude Cowork** (desktop knowledge-work app).
The plugin uses the same format for both; the only difference is that hooks fire automatically
in Claude Code but must be invoked manually in Cowork (see below).

> **Non-technical teammates:** see [docs/COWORK-QUICKSTART.md](docs/COWORK-QUICKSTART.md) for a plain-language walkthrough.
> Before broad team handoff, verify the setup works in a real Cowork session using [docs/COWORK-SMOKETEST.md](docs/COWORK-SMOKETEST.md).

## Requirements

- **Python 3.11+** — required to run the `cub` CLI.
- **git** — OPTIONAL. Only needed for coding / git-mode tasks; knowledge-work programs
  run on a plain folder with no git repo required (plain-files mode coming soon).
- Run `cub doctor` at any time to check your environment (Python version, cub on PATH,
  git availability, and DB path).

---

## Claude Code (terminal)

Install the plugin from the remote marketplace and bootstrap the CLI in four steps:

```text
/plugin marketplace add npfluegel-star/cub
/plugin install cub@cub
/reload-plugins
/cub-setup
```

Then verify the install:

```text
/cub-status
```

**What each step does:**

| Step | What happens |
|------|--------------|
| `/plugin marketplace add npfluegel-star/cub` | Registers the C-U-B GitHub repo as a marketplace source |
| `/plugin install cub@cub` | Installs the `cub` plugin from that marketplace |
| `/reload-plugins` | Activates skills, commands, and hooks without a full restart |
| `/cub-setup` | Installs the `cub` CLI (see install order below) |
| `/cub-status` | Confirms the plugin + CLI are working |

> **Health check:** run `cub doctor` in a terminal at any time to verify Python version,
> whether `cub` is on PATH, git availability, and the active database path.

**Session continuity:** the `SessionStart` hook fires automatically in Claude Code and
re-injects saved session state after compaction. If you ever need to trigger it manually,
use `/cub-resume`.

---

## How `/cub-setup` installs `cub`

`/cub-setup` is non-technical-friendly and offline-first. It tries the following in order:

1. **Already installed** — if `cub` is already on PATH, just runs `cub doctor` and reports.
2. **Bundled wheel (PRIMARY)** — installs from the pre-built wheel shipped inside the plugin:
   ```bash
   pip install --user "$CLAUDE_PLUGIN_ROOT"/dist/overseer-*.whl
   ```
   This works **offline**, requires **no git** and **no PyPI** access. The wheel is committed
   directly in the plugin at `cub/dist/overseer-*.whl`.
3. **Fallback — pipx from git** — if the bundled wheel path is not resolvable:
   ```bash
   pipx install git+https://github.com/npfluegel-star/cub.git
   ```
4. **Fallback — pip from git** — if pipx is not available:
   ```bash
   pip install --user git+https://github.com/npfluegel-star/cub.git
   ```
5. **Clear error** — if all fallbacks fail, a clear actionable message is shown. No crash.

> **Base install is LIGHT.** The `[ml]` extra is **optional** (numpy, scikit-learn, sentence-transformers)
> and NOT installed by default. Power users can add it with:
> ```bash
> pip install --user "$CLAUDE_PLUGIN_ROOT"/dist/overseer-*.whl"[ml]"
> ```

---

## Claude Cowork (desktop)

Claude Cowork supports the same plugin format, skills, and slash commands.
The install steps are the same but the workflow has one important difference:
**hooks do not run automatically in Cowork**, so the proactive briefing is
invoked manually via `/cub-briefing` instead of firing on session start.

**Install steps:**

1. Add the marketplace: in the plugin manager, add `npfluegel-star/cub` as a marketplace source.
2. Install the plugin: install `cub` from that marketplace.
3. Run `/cub-setup` — this installs the `cub` CLI from the bundled wheel (offline) or falls back to git.
4. Verify with `/cub-briefing` — this shows your project state and any pending jobs.

> **Note:** hooks are Claude-Code-only. In Cowork the proactive session briefing does not
> fire automatically — use `/cub-briefing` to invoke it on demand.

> **Note:** git is optional. Knowledge-work programs run on a plain folder with no git
> repository required. Git is only needed for coding / git-tracked tasks.

> **Pip / git availability in Cowork VM:** whether `pip` and `git` are available in the
> Cowork runtime environment is currently unconfirmed. The smoke-test checklist at
> `docs/COWORK-SMOKETEST.md` resolves this. `/cub-setup` handles both cases gracefully.

---

## Shared / multi-user infrastructure

On shared machines (CI servers, team VMs, shared dev boxes) each teammate must
point `cub` at their **own** database to avoid state collisions:

```bash
export CUB_STATE_DB=~/.cub/<your-username>/state.db
```

Add this line to your shell profile (`.bashrc`, `.zshrc`, etc.) so it persists
across sessions.

**Why this matters:** if `$CUB_STATE_DB` is not set and the current directory
is not writable, `cub` falls back to `~/.cub/state.db`. On a single-user
machine this is fine; on a shared machine all users would share the same database.
`cub doctor` will flag this situation and emit a warning when the shared fallback
is in use.

```bash
# Verify your DB path
cub doctor
# Look for: db_is_shared_fallback and the READY / NOT READY verdict
```

---

## Author / developer install

If you have cloned the repo locally and want an editable development install:

```bash
cd /path/to/C-U-B
pip install -e ".[dev]"
python -m pytest -q
```

The editable install is for authors who modify the CLI source. Non-authors should use
`/cub-setup` (above), which installs from the bundled wheel (offline) or the published
GitHub source.

### Rebuilding the bundled wheel

Whenever `overseer` source changes and you want to cut a new release, rebuild and
re-commit the bundled wheel:

```bash
./scripts/make-wheel.sh
# then commit: git add cub/dist/overseer-*.whl && git commit -m "chore: refresh bundled wheel"
```

The bundled wheel must be rebuilt when `overseer` source changes — it is not auto-updated.
