# Generalize the Program Manager to CODING + Self-Build (branch-only autonomy) — Design

## Problem
The research program manager (agent-of-agents) is shipped. The user wants the same long-autonomous-run pattern for
CODING (and later cowork), and to "run it into itself" (cub building cub). The program-manager ENGINE is ~90%
kind-agnostic — the per-task layer already routes by task_type (coding→cub-worker, writing→cub-writer,
research→cub-research-analyst). So this is a generalization (one kind-aware manager), not a rebuild.

## Decisions (from the user)
1. **Branch-only autonomy** — cub builds/tests/commits/merges to a PROGRAM branch autonomously (critic-gated); the
   HUMAN reviews + merges to main + pushes. Deploy/send/CRM-write NEVER autonomous.
2. **Self-build = standing self-improvement loop**, but the **safe-demo gates the cadence** (one reviewed
   cub-on-cub program before /loop|/schedule is turned on).
3. **Coding first; cowork deferred** (scoped as a follow-up).

## Safety seam (load-bearing; file:line)
- Per-iteration `git commit` → the sub-task **worktree** (`overseer/worktree.py:17`) — reversible, stays autonomous.
- The ONLY irreversible action is `advance-target` (merge → target main, `overseer/cli.py:650-664`), gated by
  reviewer+critic. No autonomous `git push`, no connector writes (read-only hard rule, cub-worker.md:31-42), no
  send/deploy anywhere.
- Self-build constraint: editing `overseer/` while cub runs makes its imports stale → isolated branch,
  concurrency=1, infra changes human-reviewed, never auto-push, never hot-reload own running code.

## Architecture
- **kind ∈ {research, coding, cowork}** on `program_state`. The outer loop (frame→drive→resolve-in-loop→expand→
  budget→2-touchpoints→report) is SHARED; only the FRAMER + some prose/report wording vary by kind.
- **Branch-only autonomy:** frame creates a program integration branch+worktree `cub-program/<id>` off main;
  sub-task worktrees branch off it; passing sub-tasks merge INTO the program branch (never main) via
  `advance-target --into`. Manager never merges to main / pushes / deploys / sends. Touchpoint B = human reviews
  the program branch, merges→main, pushes. Critic gate stays ON (no high_stakes=false bypass).
- **Self-build mode** (target == C-U-B repo): concurrency=1; path-classify changes — infra (`overseer/`,
  `store.py`, `tests/`) → human-review-required even into the program branch; feature (skills/agents/commands) →
  autonomous into the program branch; never auto-push; never hot-reload. Standing loop runs this on a cadence,
  enabled only after the safe-demo.

## Build (C1–C8)
- C1 program kind + branch-only primitives (v18 kind+program_branch; `program-create --kind --program-branch`;
  kind-aware display names; `advance-target --into <branch>`).
- C2 `cub-build-framer` (objective → coding-task DAG; reuse cub-intake; program-create kind=coding + branch).
- C3 generalize cub-program-orchestrator (kind-aware dispatch by task_type; framer by kind; merge to program
  branch via `--into`; kind-aware report; branch-only + critic-on stated).
- C4 generalize cub-iteration-agent prose (coding expansion triggers; keep budget gate + decision logic).
- C5 self-build mode + guardrails (concurrency=1; infra-vs-feature path classification; never push/hot-reload).
- C6 standing self-improvement loop (`/cub-program --kind coding --self-improve` on a cadence; cadence enabled
  after the safe-demo).
- C7 `/cub-program --kind` routing + command/manifest.
- C8 live verification (coding program → program branch, main untouched, no push; self-build safe-demo).

## Deferred: cowork
`cub-cowork-framer` (mixed task_type; outward actions drafted-for-approval, never autonomous). Build after coding
lands + the safe-demo proves out.

## Integrity / guardrails
Branch-only (merge only to program branch, never main); never push/deploy/send; never disable the critic; default
kind='research' preserves the research manager exactly; self-build path-classification + concurrency=1 +
never-hot-reload. Additive/backward-compat; existing 590 tests stay green.

## Testing
Offline: v18 round-trip; `advance-target --into` merges to the program branch not main; build-framer decomposition;
kind-aware orchestrator dispatch + branch-only merge; iteration-agent coding triggers + budget gate; self-build
path-classification + concurrency=1. Live (C8): coding program runs to a program branch with main untouched + no
push; self-build safe-demo produces a reviewable branch.

## Out of scope
Cowork (deferred note above); autonomous push/deploy/send/connector-writes (never); merging to main autonomously
(human-only); turning on the standing cadence before the safe-demo.
