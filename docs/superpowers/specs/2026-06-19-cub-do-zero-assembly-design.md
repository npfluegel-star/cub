# `/cub-do` — Zero-Assembly Autonomous Completion (Design)

## Context
The user's core ask: "give it a task and it just does it — I don't want to assemble the pieces." All the
pieces now exist in the `cub` plugin — session-state survival (`cub-session` + the SessionStart hook),
notes→briefs intake (`cub-intake`), the orchestrator loop (`cub-orchestrator`), the convergence reviewer
(`cub-reviewer` done/improving/stuck), durability (ceilings/crash-resume), and the reward-data engine. This
spec composes them behind ONE command so a natural-language task runs to a genuinely-done result with no
manual brief-writing or piece-assembly. Part of the working-stability/autonomous-completion focus (ops out).

## The command
`/cub-do <natural-language task or notes>  [--target <repo>]` (default `--target` = `$PWD`). One entry point;
no YAML, no manual steps. Then, unattended, CUB runs the procedure below to done or a clean escalation.

## Procedure (the `cub-do` skill the command invokes)
1. **Persist session-state first** (so a long run survives compaction): `cub state-set --project <target>
   --goal "<the task>"` + `cub state-plan-add` the steps as they're determined. Update focus/next-action and
   `state-plan-check` as it proceeds; `cub state-set --status done` at the end. (This is the `cub-session`
   discipline, invoked automatically.)
2. **Decide scope (session judgment):** if the task describes ONE deliverable → single brief; if it implies
   multiple/ordered deliverables (or is pasted notes) → **decompose via the `cub-intake` procedure**
   (dependency-ordered, each baseline-guarded). One path, chosen by the agent, not the user.
3. **Construct the brief(s):** infer goal + constraints from the natural-language task; pick `--target`.
   - **Code-shaped task** (a verifiable artifact): synthesize an objective check and **baseline-guard** it
     (must fail on the unbuilt repo; regenerate once; else mark `check_unverified` and escalate that task) —
     reusing the intake check-synthesis + `cub baseline-guard`.
   - **No sensible objective check** (research/writing/etc.): proceed with NO `check_command`; the
     convergence reviewer alone governs done. (CUB already supports an optional/None check.)
4. **Run to convergence:** the `cub-orchestrator` loop per task — `cub-worker` does the work in a worktree;
   objective check (if any) gates; `cub-reviewer` returns `state` (done/improving/stuck); the loop keeps
   going on `improving` (incl. `{pass, improving}`), stops on `done`, escalates on `stuck`; **ceilings**
   (max_iterations / wall-clock) bound it; dataset labels recorded on stop. For multi-task: run in
   dependency order, `cub advance-target` after each pass, halt dependents on failure.
5. **Report:** a concise final summary — what was built/changed, per-task done/escalated status, where the
   work is (branch/worktree or merged target), and anything that needs the human (escalations, low
   confidence). Human is involved only at invocation and this report.

## What's reused vs new
- **Reused (no changes):** `cub-session`, `cub-intake`, `cub-orchestrator`, `cub-reviewer` (convergence),
  the `cub` CLI (state/job/check/baseline-guard/order-tasks/advance-target/label/dataset).
- **New:** a `cub-do/SKILL.md` (the unifying procedure above) + a `cub/commands/cub-do.md` command +
  manifest entry. **No new deterministic CLI** — pure composition.

## Error handling & safety
- Everything reversible stays reversible (worktrees; no sends/external actions — that's ops, out of scope).
- Ceilings bound the loop so a mis-calibrated `improving` can't run forever; `stuck` escalates.
- Baseline guard protects against a vacuous self-synthesized check; `check_unverified` escalates rather than
  trusting a worthless gate.
- Session-state persisted up front → a compaction mid-run is recovered by the SessionStart hook.
- On any task escalation in a multi-task run, dependents halt (no building on a broken foundation).

## Testing
- **Structural:** `cub-do/SKILL.md` exists with `name: cub-do`, cites the real sub-procedures/CLI
  (`cub state-set`, `cub baseline-guard`, the orchestrator/intake/reviewer references), and `cub/commands/
  cub-do.md` is registered in the manifest (8 commands). Extend `test_plugin_structure.py` +
  `test_plugin_cli_coherence.py` (no phantom flags).
- **Live (Claude Code, on the plan):** `/cub-do "create greet.py with greet(name) returning 'Hi, '+name,
  importable"` on a fresh repo → session-state set, check synthesized + baseline-guarded, cub-worker builds
  it, convergence reviewer returns `done`, job passed, report produced. (A single-task happy path proves the
  composition; multi-task reuses the already-verified intake chain.)

## Out of scope
New deterministic CLI (none needed) · ops/connector/outward actions · unattended-cloud · changing any reused
component's behavior (this only composes them).
