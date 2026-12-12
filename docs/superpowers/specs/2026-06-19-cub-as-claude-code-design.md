# CUB as a Claude Code Plugin (Design)

## Context
C-U-B's execution foundation — a standalone `overseer` program driving the **Claude Agent SDK** on the
user's **subscription OAuth token** — violates Anthropic's consumer terms (OAuth is for Claude Code /
claude.ai, not the Agent SDK; see [[overseer-tos-foundation]] / `~/.claude/plans/i-have-been-noticing-federated-hennessy.md`).
The sanctioned, flat-subscription, no-API-key path is to stop being a standalone program and **re-platform
CUB as a Claude Code plugin**: the Claude Code *session* becomes the orchestrator, **subagents** are the
worker/reviewer, and the existing deterministic Python is reused as **Bash-callable tools that make no
Claude calls.** This runs on the user's plan exactly the way this whole project has been built all along,
and coworkers install the same plugin into their own Claude Code (the legitimate per-coworker model).

**Scope:** re-platform the EXISTING capabilities — the orchestrator loop, notes→briefs intake, Reviewer
Intelligence, and the dashboard. The ops/deal connector work ("Phase 3") and unattended/cloud autonomy
remain OUT of scope (separate, still deferred; the latter is the ToS frontier).

## The core inversion
| CUB today (standalone + SDK) | CUB as Claude Code |
|---|---|
| `orchestrator._loop` runs the loop, calls the SDK | a **skill** the session executes; the session IS the loop |
| `worker.run_worker` (SDK call) | **`cub-worker` subagent** (Read/Write/Edit/Bash) |
| `evaluator.review_artifact` (SDK call) | **`cub-reviewer` subagent** (read-only; verdict+confidence+principles); reused to autograde RI probes |
| intake `decompose_notes`/`synthesize_check`, RI `distill`/`amplify` (SDK calls) | reasoning steps the **orchestrating session** performs while running a command |
| `claude_backend.py` (SDK substrate) + `assert_subscription_auth` | **retired** (this was the violating piece) |
| Store, objective check, worktree ops, baseline guard, intake ordering/materialize, RI scoring math, dashboard | **reused `overseer` Python**, exposed as a deterministic `cub` CLI (NO Claude calls) called via Bash |

## Architecture
A local plugin in the repo:
```
cub/                                # the Claude Code plugin (installed into ~/.claude, enabled in settings.json)
  .claude-plugin/plugin.json        # manifest: name "cub"; lists agents/commands/skills
  agents/
    cub-worker.md                   # subagent: do the brief in a worktree (tools: Read,Write,Edit,Bash)
    cub-reviewer.md                 # subagent: judge a diff/artifact -> {verdict, confidence, applied_principles} (read-only)
  commands/
    cub-run.md                      # /cub-run <brief.yaml>            single brief -> done/escalated
    cub-intake.md                   # /cub-intake <notes> <target>     notes -> ordered briefs -> batch run
    cub-review.md                   # /cub-review                      work the RI queue (surfaced iters + probes)
    cub-learn.md                    # /cub-learn                       distill feedback->principles + probe cycle
    cub-status.md                   # /cub-status                      jobs/batches summary
    cub-dashboard.md                # /cub-dashboard                   launch the local dashboard
  skills/
    cub-orchestrator/SKILL.md       # the babysitter loop methodology (run a brief to done)
    cub-intake/SKILL.md             # decompose notes + baseline guard + ordered batch run
    cub-reviewer-intelligence/SKILL.md  # feedback->principles, confidence, probes, calibration, gold integrity
overseer/                           # REUSED Python, refactored to the deterministic tool layer (see below)
```

**The `cub` deterministic CLI** (the reused `overseer` package, exposed for Bash; every subcommand is
pure-local, NO network/Claude): job/iteration/batch CRUD + status (`store.py`); worktree create/commit/diff
(`worktree.py`); `check` = run a brief's `check_command` in a worktree → pass/fail+output (`evaluator._run_check`);
`baseline-guard` = does a synthesized check fail on the unbuilt repo (`intake.baseline_fails`); `order-tasks`
(`intake.order_tasks`); `materialize` (`intake._materialize`); RI bookkeeping + math: feedback add, principles
list/add/retire, gold add/list, `score-agreement` (`goldset`), probe add/grade/list + clean-streak/calibrated
(`store`/`probes` math, minus `autograde` which becomes the reviewer subagent); `dashboard` launch.

## How each capability re-platforms

**1. Orchestrator loop (`/cub-run`, `cub-orchestrator` skill).**
The session: parses the brief (via `cub`), creates a worktree + job row, then loops up to `max_iterations`:
dispatch **`cub-worker`** with the goal (+ prior revision) → `cub commit` + `cub check` (objective gate;
non-zero → fail) → dispatch **`cub-reviewer`** with the diff + active principles → record iteration
(verdict, confidence, needs_review) via `cub` → pass ⇒ done; repeated identical failure ⇒ escalate. Human
is involved only at invocation and at the end (or when escalated). Durability today (heartbeat/auto-resume/
ceilings) maps to: the session is the live process; `/cub-status` shows state; a crashed/abandoned run is
resumed by re-invoking `/cub-run --resume <job>` which reads the worktree checkpoint from the store.

**2. Notes intake (`/cub-intake`, `cub-intake` skill).**
The session performs decompose (notes → ordered TaskSpecs) and per-task check synthesis as reasoning, then
uses `cub order-tasks` + `cub baseline-guard` (the trust anchor: a synthesized check must FAIL on the unbuilt
repo; regenerate once, else `check_unverified`+skip), `cub materialize`, and runs each task through the same
orchestrator loop, fast-forwarding the target between passes; a failed/unverified task halts dependents.
Jobs share a `batch_id`.

**3. Reviewer Intelligence (`/cub-review`, `/cub-learn`, `cub-reviewer-intelligence` skill).**
`cub-reviewer` already emits confidence + applied principles. `/cub-learn`: the session distills feedback →
candidate principles (dedup via `cub`), then runs the probe cycle — generating contrast probes (session
reasoning), autograding each by dispatching `cub-reviewer`, and recording clean-streak/calibration via `cub`.
`/cub-review` surfaces low-confidence iterations + contested probes for the human to grade (`cub probe-grade`,
`cub feedback`). Integrity invariant preserved: **only human grades enter the gold set; synthetic never does**
(enforced in the `cub` tool layer, same as today). Agreement measured by `cub score-agreement`.

**4. Dashboard (`/cub-dashboard`).** Unchanged: the existing FastAPI app (`overseer/dashboard/`) launched by
a `cub dashboard` subcommand; reads the same SQLite store. (Reviews/grades can be done from the dashboard or
the `/cub-*` commands.)

## What's reused / retired / new
- **Reused (mostly as-is, with their offline tests):** `store.py`, `worktree.py`, `brief.py`,
  `evaluator._run_check`, `intake.order_tasks/baseline_fails/_materialize`, `goldset` + probe/calibration
  math, `dashboard/`.
- **Retired:** `claude_backend.py`, `assert_subscription_auth`, `worker.run_worker`, the SDK-calling halves
  of `evaluator.review_artifact` / `intake.decompose_notes`/`synthesize_check` / `probes.autograde` /
  `learning.distill`/`amplify`, and the `orchestrator._loop` driver (its logic moves into the skill). The
  `anthropic`/`claude-agent-sdk` deps are removed.
- **New:** the `cub/` plugin (manifest, 2 subagents, 6 commands, 3 skills) and a thin deterministic `cub`
  CLI that re-exposes the reused Python (a refactor/rename of `overseer/cli.py` minus the model-calling
  branches + minus the auth guards).

## Data flow
`/cub-run` (session) → `cub job-create` + `cub worktree-create` → [loop: dispatch `cub-worker` →
`cub commit`/`cub check`/`cub diff` → dispatch `cub-reviewer` → `cub iter-add`] → `cub job-status`. All state
in the same SQLite DB the dashboard reads. The session is the only thing that talks to Claude (via subagent
dispatch — normal Claude Code plan usage); the `cub` CLI never does.

## Error handling & safety
- Objective check still gates every iteration; reviewer adds judgment + confidence; repeated identical
  failure escalates (no infinite loops).
- Intake keeps the **baseline guard** as the trust anchor; dependents halt on failure.
- RI gold-set integrity (human-only) enforced in the tool layer.
- Human-in-at-start-and-end via command invocation + escalation surfacing.
- Worktrees isolate worker edits; the worker is told to use repo-relative paths only (the bug live runs
  caught) — encoded in the `cub-worker` subagent prompt.

## Testing
- **Deterministic `cub` CLI:** keep/port the existing offline unit tests (store, check, baseline guard,
  ordering, RI math, dashboard routes) — no Claude calls, fully offline. Target: the reused-module tests
  stay green after the refactor.
- **Subagents/skills/commands:** validated by **live exercise inside Claude Code** (ToS-clean: it's plan
  usage). A `cub-worker` dispatch on the warmup brief builds `add.py`; `/cub-run` on the checkpoint brief
  reaches `passed`; `/cub-intake` on sample notes yields an ordered batch; `/cub-review` surfaces a probe.
- A `cub doctor` checks the plugin is installed/enabled and the CLI imports cleanly.

## Verification (end-to-end)
Install/enable the `cub` plugin → in Claude Code: `/cub-run briefs/warmup.yaml` → cub-worker builds it →
objective check + cub-reviewer → `passed`. `/cub-intake <notes> <fresh repo>` → ordered briefs, baseline-
guarded, built. `/cub-review` + `/cub-learn` move RI calibration. `/cub-dashboard` shows it. No API key set;
no `claude-agent-sdk` import anywhere; usage draws from the Claude plan.

## Out of scope (later / separate)
Ops/deal connector work (Phase 3) · unattended/scheduled/cloud autonomy (the ToS frontier — needs Anthropic
confirmation) · outbox-with-cancel sends · migrating the per-coworker distribution beyond "install the plugin."
