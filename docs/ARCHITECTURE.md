# CUB — Architecture & Runbook Map

This document is a navigable map of how CUB works and how to operate it. Read this instead of the whole codebase. For deep-dives, see the [See Also](#see-also) table at the bottom.

---

## What CUB is

CUB is a Claude Code / Cowork plugin that combines a deterministic local CLI (`cub`, ~117 subcommands) with a set of skills, agents, slash commands, and hooks. Together they form an autonomous **worker→reviewer→critic** loop: given a brief with a goal, acceptance criteria, and a check command, the loop runs until the check passes or the job escalates for human review. The loop self-improves via a local learning loop (capture→grade→calibrate→reward-model). Everything runs on the Claude plan with no API key; agents are Claude Code subagents. Nothing leaves the machine.

---

## The three databases

This is the load-bearing architecture. The separation — per-project operational, home-level learning, home-level watcher — is intentional: it lets the single home-level grader span all projects while keeping job state isolated per project.

| Database | Location | Resolver | What it holds | Who reads/writes |
|---|---|---|---|---|
| **state.db** | `<cwd>/.cub/state.db` | `_resolve_db_path` | Operational: jobs, iterations, session_state/plan/decision, program_state, memory_notes, data_requests, escalations | cub-orchestrator, cub-program-orchestrator, all job commands |
| **review.db** | `~/.cub/review.db` | `_resolve_review_db` | Learning substrate: dataset_examples (gold + pending queue), crosscheck, decision_log, policy_value, confidence_calibration, reward_model, calibration | review-capture (write), review-grade (human gold only), maintain (refit), reward-model commands |
| **activity.db** | `~/.cub/activity.db` | `_resolve_activity_db` | Watcher: timestamped activity events, learned_patterns, activity_config | activity-add (Stop hook), patterns, briefing |

**Override:** set `$CUB_STATE_DB`, `$CUB_REVIEW_DB`, or `$CUB_ACTIVITY_DB` to override any path. Pass `--db` to any command to override for that call. Run `cub doctor` to see which paths are active.

Schema is versioned (migration v1–v47, applied automatically on DB open). No manual migration steps.

---

## The plugin surface

CUB is installed as a Claude Code / Cowork plugin. The plugin has four layers:

### Skills (18) — `cub/skills/`

Autonomous procedures invoked as subagents. Key skills:

| Skill | Role |
|---|---|
| `cub-orchestrator` | Drives a single job through the worker→reviewer→critic loop |
| `cub-program-orchestrator` | Agent-of-agents for multi-task programs (research or coding); sits above cub-orchestrator |
| `cub-do` | Zero-assembly entry point: natural-language task → constructs + baseline-guards check → runs to done |
| `cub-intake` | Decomposes notes into dependent jobs; baseline-guards each check before running |
| `cub-reviewer-intelligence` | Distills human feedback into principles; validates with synthetic probes |
| `cub-verify-loop` | Runs the convergence verification (5 methods: falsify, opposite-assumptions, sensitivity-sweep, independent-rederivation, real-data) for high-stakes jobs |
| `cub-session` | Session state management (compaction survival) |
| `cub-setup` | CLI install bootstrap (bundled wheel → pipx → pip fallback chain) |
| `cub-goal` | Frames a program and outputs the `/goal` condition for the `/cub-goal` + `/goal` tandem |
| `cub-portfolio` | Wave scheduler: runs ready jobs in parallel waves |
| `cub-crosscheck` | Reviewer/critic divergence analysis |
| `cub-selfplay` | Synthetic probe generation for reviewer calibration |
| `cub-eval` | Evaluation harness for reward model |
| `cub-optimize` | Policy optimization / bandit refit |
| `cub-build-framer` | Frames a coding program from a high-level goal |
| `cub-research-framer` | Frames a research program from a field or question |
| `cub-cowork-framer` | Frames a knowledge-work program (kind=cowork, no git required) |
| `cub-verify-eval` | Evaluates verification method calibration |

### Agents (6) — `cub/agents/`

Role definitions for specialist subagents dispatched by the orchestrator:

| Agent | Role |
|---|---|
| `cub-worker` | Implements the goal; hard-forbidden from editing oracle/test files |
| `cub-reviewer` | Evaluates worker output; required tamper-check axis (axis #8) |
| `cub-critic` | Independent adversarial gate for high-stakes jobs; required tamper-check axis (axis #7) |
| `cub-research-analyst` | Specialist for research sub-tasks |
| `cub-writer` | Specialist for writing / documentation sub-tasks |
| `cub-iteration-agent` | Decides grow/stop on convergence within a program |

### Slash commands — `cub/commands/`

User-facing entry points inside Claude. Key commands:

| Command | What it does |
|---|---|
| `/cub-setup` | Install the `cub` CLI (bundled wheel, offline-first) |
| `/cub-do <task>` | Zero-assembly: natural language → run to done |
| `/cub-program <goal>` | Start a multi-task coding or research program |
| `/cub-goal <objective>` | Frame a program and output the `/goal` tandem condition |
| `/cub-review` | Human grading interface (the one required human step in the learning loop) |
| `/cub-briefing` | Show project state + pending jobs (required in Cowork; fires automatically via hook in Claude Code) |
| `/cub-run <brief>` | Run the orchestrator directly on a brief YAML |
| `/cub-intake <notes>` | Decompose notes into jobs and drive them |
| `/cub-status` | Summarize all jobs |
| `/cub-learn` | Distill feedback into principles; run probe cycle |

### Hooks — `cub/hooks/`

Lifecycle hooks (Claude Code only; must be invoked manually in Cowork):

| Hook | File | Fires on | What it does |
|---|---|---|---|
| `SessionStart` | `session-start.sh` | Session open / post-compaction | Re-injects saved session state (goal, plan, decisions, focus) so long runs survive context compaction |
| `UserPromptSubmit` | `verify-nudge.sh` | Every user message | Emits a grading nudge when pending review items exist |
| `Stop` | `activity-log.sh` | Session stop | Runs `cub activity-add` (watcher log) + `cub maintain` (bandit refit + calibration) + emits program-status summary if a program is active |

---

## The build cadence

### Single-job loop (cub-orchestrator)

```
job-create (oracle freeze, check_command freeze)
  │
  └─► iteration n:
        worker subagent (implements goal in worktree)
          │
          └─► cub check (check_command, exit 0 = pass)
                │
                ├─► cub oracle-verify (tamper detection: checksum + git-diff)
                │
                └─► reviewer subagent (verdict: pass/fail, state: done/improving/stuck)
                      │
                      ├─► [high_stakes] critic subagent (independent adversarial gate)
                      │
                      └─► iter-add → review-capture → [done] job-set-status passed
                                                        [improving] next iteration
                                                        [stuck] escalate
```

**cub-orchestrator** drives a single job. **cub-program-orchestrator** (the agent-of-agents) sits above it: it frames a program, drives multiple jobs via the portfolio wave scheduler, resolves escalated jobs in-loop, expands on convergence via cub-iteration-agent, and surfaces to the human only at two bounded touchpoints — (A) open data-requests and (B) end-of-program review.

---

## The learning loop

Every passed/failed reviewer verdict is automatically captured into `review.db` via `review-capture`. Grading a handful of captures calibrates the reviewer and refits the routing bandit. Nothing leaves the machine.

```
Capture → Grade → Cadence → Reward model
```

| Phase | What happens | Command |
|---|---|---|
| **Capture** | After every verdict, `review-capture` writes a pending item to `review.db` | Automatic (orchestrator) |
| **Grade** | Human rates pending items (p/f/abstain) — the ONLY path to gold | `/cub-review` or `cub review-next` + `cub review-grade <id> pass\|fail` |
| **Cadence** | Stop hook fires `cub maintain`: policy-update (bandit refit) + calibrate-confidence | Automatic (Stop hook) or `cub maintain` |
| **Reward model** | Training unlocks at 20 gold labels, must be manually triggered + eval-gated before promotion | `cub train-reward` → `cub reward-eval` → `cub reward-promote` |

### Thresholds

| Gold labels | What activates |
|---|---|
| 10 | Confidence calibrator turns on (ECE drops as probability estimates are adjusted to match real outcomes) |
| 20 | Reward-model training is **unlocked** — does not run automatically; manual trigger + held-out eval required before promotion |

### The sacred invariant

**Self-grades are never gold.** The reviewer's own verdict goes into the pending-audit queue, not the gold set. Only an explicit `/cub-review` or `cub review-grade` verdict creates a gold label. Thresholds never auto-lower. The reward model never auto-promotes.

---

## The integrity guards

The principle: **the gradee must not edit the grader.** The worker's job is to make code meet the oracle, not to move the oracle to meet its code.

| Layer | Guard | What it catches |
|---|---|---|
| Per-task (checksum) | `cub oracle-verify` checksum phase | Modified/deleted materialized test files (frozen at job-create) |
| Per-task (git-diff) | `cub oracle-verify` git-diff phase | Any protected-path edit vs base_sha (tests, golden, fixtures, snapshots, conformance, spec) |
| Merge | `cub advance-target --human-approved` | Protected-path edits blocked without explicit human flag — fail-closed |
| Worker contract | `cub-worker.md` HARD ORACLE CONTRACT | Stops worker from attempting oracle edits; surface-and-stop if oracle seems wrong |
| Reviewer contract | `cub-reviewer.md` axis #8 | Reviewer voids a pass if the diff touched any oracle path |
| Critic contract | `cub-critic.md` axis #7 | Independent adversarial check, same rule — a tampered check cannot survive both layers |

**oracle freeze:** at job-create, check_command and oracle file checksums are frozen in the job record. Verifying against the frozen record catches tampering even if the live brief is edited.

**advance-target** is fail-closed: if it cannot determine whether a path is safe, it blocks. Autonomous workers can never self-approve oracle changes.

See [ORACLE-INTEGRITY.md](ORACLE-INTEGRITY.md) for the full specification, the incident that motivated these guards, and the privileged path for legitimate oracle changes.

---

## How to operate it

### First-time setup

```
# In Claude Code:
/plugin marketplace add npfluegel-star/cub
/plugin install cub@cub
/reload-plugins
/cub-setup
```

Then verify:

```bash
cub doctor
```

`cub doctor` checks Python version, `cub` on PATH, git availability, and the active DB paths.

### Running a task

| When | What to run |
|---|---|
| Give it a task in plain English | `/cub-do <task description>` |
| Run against an existing brief YAML | `/cub-run <brief_path>` |
| Decompose notes into multiple jobs | `/cub-intake <notes> <target>` |
| Multi-task coding or research program | `/cub-program <goal>` |
| Long-running program with `/goal` persistence | `/cub-goal <objective>` (then run the `/goal` condition it prints) |

### Grading (the one required human step)

The learning loop only improves if you grade. Grade periodically — 20 items covers both thresholds.

```
# Fast batch mode (recommended):
/cub-review

# Command-line mode:
cub review-next                        # see the next item
cub review-grade <run-id> pass         # or: fail, abstain
cub review-status                      # see how many gold labels you have
```

### Maintenance

`cub maintain` runs the bandit refit and calibration update. It fires automatically from the Stop hook after every session. Run it manually at any time:

```bash
cub maintain
```

### Session briefing

```
# In Claude Code: fires automatically on session start (SessionStart hook).
# In Cowork: invoke manually:
/cub-briefing
```

### Learning loop status

```bash
cub review-status          # gold label count, calibration state, reward-model threshold
cub review-db-path         # print the active review.db path
cub metrics                # full metrics snapshot (agreement, ECE, pass rates)
```

---

## See also

| Doc | What it covers |
|---|---|
| [INSTALL.md](../INSTALL.md) | Full install guide for Claude Code and Claude Cowork; bundled-wheel install chain; shared-machine setup; editable dev install |
| [docs/LEARNING-LOOP.md](LEARNING-LOOP.md) | Grading workflow, thresholds (10/20), where data lives, guardrails, `cub maintain` cadence |
| [docs/ORACLE-INTEGRITY.md](ORACLE-INTEGRITY.md) | The gradee-must-not-edit-the-grader principle; all four guard layers; the incident; the privileged path for legitimate oracle changes |
| [docs/CUB-GOAL.md](CUB-GOAL.md) | The `/cub-goal` + `/goal` tandem; how the two layers compose; the COMPLETE/NEEDS-YOU markers; budgets and guardrails |
| [docs/COWORK-QUICKSTART.md](COWORK-QUICKSTART.md) | Non-technical walkthrough for Claude Cowork; plain-files mode; no git required |
| [docs/COWORK-SMOKETEST.md](COWORK-SMOKETEST.md) | User-run checklist to verify the Cowork install before broad team handoff |
