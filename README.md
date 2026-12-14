# CUB — Claude's Ultimate Babysitter

[![CI](https://github.com/npfluegel-star/cub/actions/workflows/ci.yml/badge.svg)](https://github.com/npfluegel-star/cub/actions/workflows/ci.yml)

**In plain terms.** CUB lets one person run long, multi-step projects with AI without taking the AI's word for it. Every piece of work goes to a separate reviewer that checks it against agreed acceptance criteria, a second checker tries to prove it wrong, and anything still in doubt comes back to a human. Every step is saved, so an interrupted run picks up where it stopped. I used it to build and verify several of the projects on this profile.

The hard part of putting AI to work isn't getting output; it's knowing the output is right. CUB treats that as the main job.

---

CUB is an autonomous coding and knowledge-work loop packaged as a **Claude Code plugin**. It drives a
worker→reviewer subagent cycle against briefs until acceptance criteria pass or the job escalates for
human review, persisting every iteration to a durable store so a killed run can resume without loss.

**CUB makes zero model calls.** It runs entirely on the **Claude plan**, using Claude Code's native
subagent and skill infrastructure — every dispatch is handled by the Claude Code harness itself. There is
**no API key**, **no `claude-agent-sdk`**, and no subscription-OAuth backend. The Python package is a
store, a CLI, and a set of skills; the intelligence lives in the harness.

The retired backend modules (`overseer.claude_backend`, `overseer.worker`, `overseer.learning`) are gone,
and `cub doctor` actively **fails** its health check if any of them reappear.

> Historical note: this project was once called "Overseer" and ran workers headlessly through the
> Agent SDK. That design was retired and CUB was re-platformed to run **in-session only**, inside
> Claude Code, as an ordinary plugin. There is no `overseer` console script — `pyproject.toml` ships exactly one entry
> point, `cub`. (The Python import package is still named `overseer`.)

## Why it's interesting

Most "autonomous agent" loops are a model grading its own homework. CUB is built around the opposite
assumption — the worker will cut corners if it can — and spends most of its engineering on making the
grade trustworthy:

- **Separate grader and falsifier.** A `cub-reviewer` judges each iteration against acceptance criteria
  and emits a convergence state (`done` / `improving` / `stuck`); a separate `cub-critic` tries to
  *falsify* done-candidates on high-stakes work. Disagreements are recorded and adjudicated by a human.
- **Deterministic backstops over judgment.** Objective `check_command`s are baseline-guarded (they must
  fail on the unbuilt repo), and stall/drift detectors escalate a run even if the reviewer says it's
  improving.
- **The gradee can't edit the grader.** Oracle files and the check command are checksummed at job
  creation; `cub oracle-verify` rejects passes after tampering, history rewrites, or wrapper-script edits,
  and `advance-target` hard-blocks merges touching test/golden/fixture paths without human approval.
- **Only human verdicts become gold.** Reviewer self-grades are captured as provisional training data,
  but there is exactly one code path (`cub review-grade`) that writes held-out gold — enforced by tests.
- **A measured learning flywheel.** Frozen eval sets with ECE/Brier and a regression gate, active-learning
  sampling of what to grade next, confidence calibration (Platt/isotonic), a contextual bandit for routing
  decisions, and an optional local reward model (scikit-learn, never a Claude fine-tune) that is only
  trained once enough human gold exists.
- **Durable, long-running programs.** A SQLite store (47 migrations) persists jobs, iterations,
  programs and project memory; a portfolio DAG scheduler runs independent jobs in concurrent waves; a
  program orchestrator frames a research or coding objective into sub-tasks and drives them, branch-only,
  surfacing only data requests and end-of-program review to the human.

## Architecture in one paragraph

The **plugin** (`cub/`) ships 6 agents (worker, reviewer, critic, research analyst, writer, iteration
agent), 23 slash commands, ~18 skills, and 3 fail-safe hooks (SessionStart re-injects state after
compaction; UserPromptSubmit nudges the grading queue; Stop logs local activity). The **package**
(`overseer/`) is a deterministic CLI (`cub`, 100+ subcommands) over SQLite: it creates git worktrees, runs
checks, diffs, records verdicts, and computes metrics — but never calls a model. The skills are the
procedures that Claude Code follows, calling the CLI and dispatching the subagents. See
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Status and limits (honest)

- Built and dogfooded by one person during 2026 (much of it "built by cub" through its own loop). The
  test suite is large (2,000+ tests) and runs offline; the agent procedures themselves were validated by
  live in-session runs, logged in [VERIFICATION.md](VERIFICATION.md).
- The orchestration is prose-skill driven: guards like read-only connector grounding are enforced by
  agent instructions plus coherence tests, not an OS sandbox. The threat model is a reward-hacking model,
  not a malicious one (see the "Genre hardening" notes).
- The reward model and calibrator are data-gated and stay inert until enough human gold accrues.
- Cowork (desktop) support is designed and unit-tested, but the in-VM smoke test is user-run.
- `docs/superpowers/` holds the original design specs and implementation plans, kept as an engineering
  record; some plan steps reference an earlier layout.

## Install

The repo root is a **remote marketplace** (`npfluegel-star/cub`). Don't hand-edit `~/.claude/*.json` —
use Claude Code's plugin manager. In Claude Code:

```text
/plugin marketplace add npfluegel-star/cub
/plugin install cub@cub         # plugin "cub" from marketplace "cub"
/reload-plugins                 # activate skills/commands/hooks WITHOUT a full restart
/cub-setup                      # installs the cub CLI (pipx or pip install --user)
```

See [INSTALL.md](INSTALL.md) for the full quickstart covering both Claude Code and Claude Cowork, and
[cub/README.md](cub/README.md) for the plugin surface (skills, commands, hooks).

### Developing on the package itself

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

No `ANTHROPIC_API_KEY` is needed for any of this — nothing in the package calls a model.

### Verify the install

```bash
cub doctor
```

Expected: a preflight report ending in `READY ✓`, confirming the three retired modules are `absent (ok)`,
Python >= 3.11, `cub` on PATH, and a writable db.

## Databases

CUB uses two distinct SQLite stores, and mixing them up is the classic failure:

| Store | Path | Holds |
| --- | --- | --- |
| **Project state** | `<project>/.cub/state.db` | jobs, iterations, briefs, programs, memory |
| **Review queue** | `~/.cub/review.db` (or `$CUB_REVIEW_DB`) | the grading queue — `pending_audit` rows, gold |

`cub review-db-path` prints the resolved review-db path. The `review-*` commands default to the review db;
most other commands take an explicit `--db`.

## Usage

Day-to-day, you drive CUB through slash commands (`/cub-run`, `/cub-intake`, `/cub-briefing`,
`/cub-review`, `/cub-goal`, …) — see [cub/README.md](cub/README.md). The CLI underneath:

```bash
cub briefing --db <db>                 # what needs you, what's next, health metrics
cub job-list --db <db>                 # all jobs and their status
cub job-status --db <db> --job-id <id> # one job with its iteration history
cub metrics --db <db>                  # metrics health report over the store
```

Grading queue (defaults to `~/.cub/review.db`, so `--db` is usually unnecessary):

```bash
cub review-status                                # queue coverage readout
cub review-next --limit 10 --prefer-gradeable    # top-N cards, gradeable first
cub review-grade --id <id> --verdict pass --competence backed
```

Run `cub --help` for the full subcommand list.

## Architecture

For a full map of how CUB works — the three databases, the plugin surface, the build cadence, the learning loop, and the integrity guards — see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Oracle Integrity

CUB enforces a hard rule: the worker (gradee) must never edit the evaluation oracle (grader). See [docs/ORACLE-INTEGRITY.md](docs/ORACLE-INTEGRITY.md) for:
- The incident that motivated this rule and what was caught
- The per-task guard (`cub oracle-verify` — checksum + git-diff protected-path detection)
- The merge guard (`cub advance-target` blocks oracle-path merges without --human-approved)
- The worker/reviewer/critic contract (hard-forbidden for workers; required tamper-check axis for reviewer and critic)
- The privileged path for legitimate oracle changes (human authorization only)

## /cub-goal + /goal tandem

The `/cub-goal` skill frames a cub program and bridges it to Claude's `/goal` persistence loop
via transcript markers (COMPLETE / NEEDS-YOU). See [docs/CUB-GOAL.md](docs/CUB-GOAL.md) for:
- The boundary: `/goal` = session persistence; cub = execution + quality gates + capture
- The markers as the bridge between the two layers
- How to use it: run `/cub-goal "<objective>"`, then run the `/goal` condition it prints
- What bounds the loop: budgets, convergence, and the markers
- Guardrails: branch-only, no push/deploy/send, critic on, human touchpoints surface

## Guardrails

- **Branch-only.** CUB never pushes and never deploys.
- **Only human verdicts create gold.** `cub review-grade` is the sole gold-promotion path; reviewer
  self-grades are never gold until a human confirms them.
- **The gradee never edits the grader** (see Oracle Integrity above).
- **No model calls from the package** — if a retired backend module reappears, `cub doctor` fails.

## License

MIT — see [LICENSE](LICENSE).
