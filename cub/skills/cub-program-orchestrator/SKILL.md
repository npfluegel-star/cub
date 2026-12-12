---
name: cub-program-orchestrator
description: "Outer agent-of-agents loop that drives a research OR coding program autonomously for hours. Kind-aware: selects framer by kind (research→cub-research-framer, coding→cub-build-framer), dispatches each sub-task with ITS OWN task_type, merges passing sub-tasks into the program branch (NEVER main, NEVER push). Sits ABOVE cub-orchestrator: frames a field/question into a program, drives sub-task jobs via the portfolio wave scheduler, RESOLVES escalated jobs in-loop, expands on convergence via cub-iteration-agent, persists program state, respects budgets, and surfaces to the human ONLY two touchpoints — (A) open data-requests and (B) end-of-program review."
---

# CUB Program Orchestrator

Autonomous outer loop that runs a multi-task **program** (research or coding) from framing through final report without human intervention — except for two bounded touchpoints.

## Required inputs

- `db` — path to the CUB database
- `field_or_question` — the FIELD or high-level question (e.g. `"second-order effects of AI on credit underwriting"`)
- `target` — path to the target repository root (stable project key; absolute)
- `program_id` — short slug for this program (e.g. `ai-credit-2026-06`)
- `batch_id` — batch identifier for the initial framing run (e.g. `frame-2026-06-23`)
- `kind` — program kind: `research` | `coding` | `cowork` (default: `research`)
- `budget_max_wall_seconds` — wall-clock budget in seconds (default: 86400)
- `budget_max_subquestions` — max total sub-questions the program may spawn (default: 20)
- `budget_max_depth` — max dependency depth (default: 4)
- `max_concurrency` — default cap for WRITE jobs per wave / fallback when a job's read/write nature is unknown (default: 3)
- `read_concurrency` — max concurrent READ jobs per wave (research/analysis/non-mutating; default: 8) — fan reads wide, they can't conflict
- `write_concurrency` — max concurrent WRITE jobs touching DISTINCT targets per wave (default: `max_concurrency`); two writes to the SAME shared target are never co-dispatched (see 3c)
- `available_sources` — (optional) list of connector names available for grounding (default: `[]`)
- `depth` — `exploratory` or `deep` (default: `exploratory`)

## Overview — the autonomous loop

The program-orchestrator drives the following phases end-to-end:

1. **Frame** — create the program and initial sub-question jobs (if not already framed)
2. **Drive** — portfolio wave scheduler runs ready jobs in parallel
3. **Resolve in-loop** — escalated jobs are diagnosed and resolved by the manager, NOT the human
4. **Expand on convergence** — passed jobs trigger cub-iteration-agent to decide grow/stop
5. **Persist + budget** — program state is kept current; all phases stop at budget boundaries
6. **2-touchpoint rule** — the manager comes to the human ONLY for data-requests (A) and end-review (B)
7. **Final report** — when no ready jobs remain and open questions are exhausted or budget is hit

> **MODEL-ROUTING SEAM (deferred):** per-step model-tier routing would slot at the per-task dispatch in Step 3 Drive below.

---

## Step 1 — Frame (if not already framed)

Check whether the program is already created:

```
cub program-get --db <db> --program-id <program_id>
```

If the program record **does not exist** (or has no jobs), select the framer **by kind** and invoke it:

| `kind` | Framer invoked |
|---|---|
| `research` | **cub-research-framer** |
| `coding` | **cub-build-framer** |
| `cowork` | **cub-cowork-framer** (plain-files mode — see cowork section below) |

Invoke the selected framer with:
- `db` = `<db>`
- `target` = `<target>`
- `field_or_question` = `<field_or_question>` (or `objective` for cowork/coding framers)
- `program_id` = `<program_id>`
- `batch_id` = `<batch_id>`
- `depth` = `<depth>`
- `available_sources` = `<available_sources>`
- `budget_wall` = `<budget_max_wall_seconds>`
- `budget_subquestions` = `<budget_max_subquestions>`
- `budget_depth` = `<budget_max_depth>`

The framer creates the program record via `cub program-create --kind <kind>`, seeds `open_questions` via `cub program-update --add-open-question`, orders sub-tasks topologically via `cub order-tasks`, and materializes all sub-task jobs via `cub job-create --program-id <program_id> --batch-id <batch_id> --deps '<dep_job_ids>'` with `--status pending`. Capture the `program_id` and `batch_id`. Also capture `program_branch` from the program record (returned by `cub program-get`).

**Cowork framing (kind=cowork — PLAIN mode):** cub-cowork-framer decomposes the objective into 3–8 tasks of MIXED task_type (research, writing, diligence). It uses `cub program-create --kind cowork` (NO `--program-branch` — cowork programs are PLAIN with no git branch) and `cub job-create --plain` for every job. Cowork programs are plain: no git repo required, workers edit files in the target folder, `cub diff` → plain file-diff, `cub commit` → no-op, `advance-target` is NOT used. Connectors are read-only (cowork produces FILE ARTIFACTS the human uses; no outward writes — already enforced by the grounding guard on each dispatched specialist).

**PB4 note — proactive briefing in Cowork:** Since hooks (PostToolUse, Stop) are Claude-Code-only, Cowork users get the proactive briefing by invoking `/cub-briefing` as a standalone command — it works with no hook needed. The orchestrator should note this to users at Touchpoint B.

**Activity capture note (Cowork):** Since the Stop hook is Claude-Code-only, Cowork sessions do not receive the session-stop activity event from the hook. Instead, activity capture in Cowork comes from the `cub activity-add` calls in the skill completion steps (e.g., `program_done` on program completion, `job_done` on each sub-task). These CLI-level events are sufficient for the watcher in Cowork mode.

If the program record **already exists**, skip framing and proceed directly to Step 2.

**Framing budget check:** The framer enforces `budget_max_subquestions` and `budget_max_depth` during decomposition. Do NOT start framing if `budget_max_subquestions` is already exhausted — proceed directly to Step 5 (Final report).

---

## Step 2 — Read program state

```
cub program-get --db <db> --program-id <program_id>
```

Capture the full program state: `open_questions`, `findings`, `threads`, `budget_max_subquestions`, `budget_max_depth`, `spent_subquestions`, `status`, and `program_branch`. This snapshot is the source of truth for all budget checks, iteration decisions, and branch-merge operations throughout the loop.

---

## Step 3 — Drive: portfolio wave scheduler loop

Use the **cub-portfolio** wave scheduler to run ready sub-question jobs. Repeat until termination:

### 3a — Compute the ready set

```
cub portfolio-next --db <db> --batch-id <batch_id>
```

Returns `{"ready": [<job_id>, ...]}`.

### 3b — Termination check

```
cub portfolio-status --db <db> --batch-id <batch_id>
```

**Terminate the drive loop** when no `ready` and no `running` jobs remain (every job is terminal: `passed`, `escalated`, `blocked`, or `paused_awaiting_data`). Proceed to Step 6.

### 3c — Select jobs for this wave (asymmetric: reads wide, dependent writes single-threaded)

Apply the read/write asymmetry from cub-portfolio step 2c: classify each ready job as READ (research/analysis/non-mutating) or WRITE (mutates code/shared state), then take up to `read_concurrency` READ jobs (fan them wide — they can't conflict) plus `write_concurrency` WRITE jobs, and **never co-dispatch two WRITE jobs touching the same shared target** (file/type/schema/public API) — serialize those across waves. Default an unclear job to WRITE. `max_concurrency` is the default for `write_concurrency` and the fallback cap.

### 3d — Mark selected jobs running, THEN dispatch

Before dispatching any subagent, mark each selected job running:

```
cub job-set-status --db <db> --job-id <job_id> --status running
```

Do this for every job in the wave. After marking all running, **dispatch all job-runner subagents in a single message** (concurrent dispatch via superpowers:dispatching-parallel-agents). Do NOT dispatch them one at a time.

Each job-runner subagent runs the **cub-orchestrator** skill. **Do NOT hardcode a fixed task_type value (e.g. always research).** Instead, pass the `task_type` FROM THE JOB'S OWN BRIEF — each sub-task declares its own task_type at creation time (set by the framer). The cub-orchestrator routes to the right specialist based on that task_type:

| `task_type` | Specialist routed to |
|---|---|
| `research` | **cub-research-analyst** (+ grounding + deep-verification + critic) |
| `coding` | **cub-worker** (build/test/commit loop) |
| `writing` | **cub-writer** |
| anything else / missing | **cub-worker** (safe default fallback) |

Wait for all subagents in the wave to return.

### 3e — Reconcile crashed runners

After the wave returns, check each dispatched job_id:

```
cub job-status --db <db> --job-id <job_id>
```

If any job is still `running`, mark it `escalated`:

```
cub job-set-status --db <db> --job-id <job_id> --status escalated
```

### 3f — Post-wave: handle outcomes

For each job that reached a terminal status in this wave:

- **`passed`** → merge the sub-task's worktree branch into the **program branch** (branch-only autonomy, see below), then proceed to Step 4 (Expand on convergence) for that job, then loop back to 3a.
- **`escalated`** → proceed to Step 3g (Resolve in-loop) for that job.
- **`paused_awaiting_data`** → proceed to Step 3h (Needs-data pause). Continue other branches.
- **`blocked`** → no action needed; the dependency DAG already accounts for it.

**On `passed` — kind-aware merge / no-op:**

**For `research` and `coding` programs (git mode):** merge the sub-task's worktree branch into the `program_branch` via:

```
cub advance-target --target <target> --branch <subtask_branch> --into <program_branch>
```

Where `program_branch` is captured from `cub program-get` (Step 2). This is the ONLY merge the manager performs autonomously. The manager:
- NEVER merges to `main` or any integration branch.
- NEVER runs `git push` (or any network push).
- NEVER deploys, sends, or triggers any irreversible outward action.

Touchpoint B (end-review) is the mechanism: the human reviews the `program_branch` and decides when to merge it to `main` and push.

**For `cowork` programs (plain mode):** `advance-target` is NOT used. Cowork jobs run directly in the target folder and produce file artifacts; there is no worktree branch to merge. On `passed`, simply record the finding and proceed to Step 4 (Expand on convergence). No git merge is performed. The human reviews the produced files in the target folder at Touchpoint B.

After handling all outcomes, loop back to 3a.

### 3g — RESOLVE IN-LOOP: escalated sub-question handling (the autonomy shift)

**Critical invariant:** The manager NEVER stops the program for an escalation. A sub-question job landing in status `escalated` is handled ENTIRELY in-loop by the manager. The human is NOT notified.

When a job reaches status `escalated`, diagnose the reason using the job record and last iteration details, then apply the appropriate action from the table below:

| Escalation reason | Diagnosis | Manager action |
|---|---|---|
| `stall` | Worker made no progress across multiple iterations | Re-frame the sub-question: create a refined job (`cub job-create --program-id <program_id> --batch-id <batch_id> --deps '[]'`) with a tighter, more specific goal. `cub program-update --db <db> --program-id <program_id> --add-open-question "Re-framed: <original question> — narrowed to <refined angle>"` |
| `drift` | Confidence regressed across iterations | Try a different angle or method: create a new job with the same goal but an explicit instruction to approach from a different methodology |
| `stuck` | Reviewer judges further iteration will not converge | Decompose further: break the sub-question into two simpler jobs via `cub job-create --program-id <program_id>`, each covering half the scope, or mark as known-limitation |
| `budget` | Worker exhausted max_iterations | Escalation is structural — mark as known-limitation via `cub program-update --db <db> --program-id <program_id> --add-open-question "<original question> — exhausted budget; marked known-limitation"` and `cub program-update --db <db> --program-id <program_id> --add-thread '{"title": "<question>", "status": "known-limitation", "note": "budget exhausted"}'` |
| `ambiguity` | Sub-question is too vague or contradictory | Re-frame with explicit constraints: create a new job with a more tightly scoped goal |

**Key rule:** After applying the action, do NOT stop the program. Re-add the new job(s) if any were created, and continue to the next wave.

**Plain propagation (kind=cowork):** When the program is `kind=cowork` (plain mode — no git), EVERY `cub job-create` the orchestrator issues in this step MUST include `--plain` and NO `--program-branch`. For research/coding programs (git mode), job-create stays as-is (no `--plain`). Example for cowork re-frame: `cub job-create --db <db> --job-id <new_id> --brief <brief_path> --batch-id <batch_id> --program-id <program_id> --plain --deps '[]' --status pending`. Cowork plain mode has no git worktree; omitting `--plain` would BREAK at runtime.

**Durable escalation cap:** Before retrying a sub-question, call:
```
cub job-bump-escalation --db <db> --job-id <job_id>
```
This increments and persists `escalation_count` for the job (durable across crash/resume). When `escalation_count` reaches 3 (i.e., the returned value is ≥ 3), mark the sub-question a known-limitation and STOP retrying it — do not loop infinitely on one question.

**Budget check before re-framing:** Before creating any new job as part of escalation resolution, check `spent_subquestions >= budget_max_subquestions` or `current_depth >= budget_max_depth`. If budget is exhausted, mark as known-limitation instead of creating a new job. This rule is unconditional.

---

### 3h — Needs-data: paused_awaiting_data handling (Touchpoint A)

When a job has status `paused_awaiting_data`:

1. It is a **branch-scoped pause** — do NOT escalate it; this is NOT a failure.
2. Continue all other independent branches unaffected.
3. List all open data-requests (belt-and-suspenders: fire this touchpoint if EITHER ≥1 open data-request exists OR ≥1 job is in `paused_awaiting_data`):
   ```
   cub data-request-list --db <db> --status open
   ```
4. **Surface to the human (Touchpoint A):** Present the list of open data-requests. This is one of the ONLY two times the manager comes to the human. State clearly: "The following data sources are needed to continue paused branches. Please resolve these requests and re-queue the jobs when data is available. Other branches are continuing."
5. Do NOT fabricate data. Do NOT attempt to guess or synthesize the missing source. Do NOT escalate the paused job.
6. Mark the data request noted and continue driving other branches. The paused job resumes when the human resolves the request via `cub data-request-resolve` and re-queues the job via `cub job-set-status --status pending`.

---

## Step 4 — Expand on convergence

When a sub-question job reaches `passed`, invoke the **cub-iteration-agent** to decide what happens next.

### 4a — Gather inputs for the iteration agent

```
cub program-get --db <db> --program-id <program_id>
```

Collect:
- The converged question text (from the job brief)
- The findings artifact (from the job's last iteration)
- Full `PROGRAM_STATE` from `cub program-get` (includes `open_questions`, `findings`, `threads`, `budget_max_subquestions`, `spent_subquestions`, `budget_max_depth`)
- `current_depth` — depth of the converged job in the dependency tree (root = 0)
- `expansion_criteria` — from the program record

### 4b — Dispatch cub-iteration-agent

Dispatch the **cub-iteration-agent** subagent with a message containing:

- **CONVERGED_QUESTION**: the sub-question text
- **FINDINGS**: the artifact produced by the converged job
- **PROGRAM_STATE**: the full output of `cub program-get`
- **CURRENT_DEPTH**: `<current_depth>`
- **EXPANSION_CRITERIA**: `<expansion_criteria>`

Wait for the agent to return its strict JSON output: `{decision, rationale, new_subquestions, thread_update, confidence}`.

### 4c — Apply the iteration decision

**Budget gate (checked before all other actions):** If `spent_subquestions >= budget_max_subquestions` OR `current_depth >= budget_max_depth`, treat the decision as `"done"` regardless of what the agent returned. No new sub-questions are created. Record the finding and continue. This gate is absolute.

**`"done"`:** The thread is answered; no further work needed on this branch.

```
cub program-update --db <db> --program-id <program_id> \
  --add-finding "<converged finding text>"
```

If `thread_update` is non-empty:
```
cub program-update --db <db> --program-id <program_id> \
  --add-thread '{"title": "<converged question>", "status": "closed", "note": "<thread_update>"}'
```

**`"expand"` / `"iterate_deeper"` / `"reconcile"`:** Create the new sub-question job(s):

For each entry in `new_subquestions`:

```
cub job-create --db <db> \
  --job-id <new_batch_id>-<slug> \
  --brief <brief_path> \
  --batch-id <batch_id> \
  --program-id <program_id> \
  --deps '<dep_job_ids_json>' \
  --status pending
```

Then register the new question in the program:

```
cub program-update --db <db> --program-id <program_id> \
  --add-open-question "<new sub-question text>"
```

**Plain propagation (kind=cowork):** When the program is `kind=cowork` (plain — no git), EVERY `cub job-create` issued here (for expand / iterate_deeper / reconcile decisions) MUST include `--plain` and NO `--program-branch`. For research/coding programs (git mode), job-create stays as-is (no `--plain`). Conditional: if kind=cowork → add `--plain` to the job-create above; if kind=research or kind=coding → omit `--plain`. Cowork plain mode has no git worktree; omitting `--plain` would BREAK at runtime.

> **Budget counter:** `cub job-create --program-id <program_id>` automatically increments `spent_subquestions` in the store when it records the job. No separate bump is needed. Check `cub program-get` (fields `spent_subquestions` vs `budget_max_subquestions` / `budget_max_depth`) BEFORE framing or expanding, and STOP creating new jobs when the budget is reached.

After creating new jobs, loop back to Step 3 (the portfolio wave scheduler will pick them up on the next `portfolio-next` call).

---

## Step 5 — Persist + budget

After every wave and every convergence decision, keep program state current:

- **Findings:** every `done` sub-question → `cub program-update --db <db> --program-id <program_id> --add-finding "<text>"`
- **Threads:** every closed thread → `cub program-update --db <db> --program-id <program_id> --add-thread '<json>'`
- **Open questions:** every new sub-question → `cub program-update --db <db> --program-id <program_id> --add-open-question "<text>"`
- **Known-limitations:** escalated sub-questions that could not be resolved → recorded as threads with `"status": "known-limitation"`

**Budget boundaries — STOP framing/expanding when any budget is hit:**

| Budget | Condition | Action |
|---|---|---|
| `budget_max_subquestions` | `spent_subquestions >= budget_max_subquestions` | Stop creating new jobs; wind down to review |
| `budget_max_depth` | `current_depth >= budget_max_depth` | No deeper jobs; close open branches at current level |
| `budget_max_wall_seconds` | wall-clock elapsed ≥ budget | Stop all new dispatches; let running jobs finish; proceed to review |

When a budget is hit, the program **winds down to review** — it does NOT run unbounded. Running jobs in the current wave complete; no new jobs are dispatched.

---

## Step 6 — Final report + end-review (Touchpoint B)

When the drive loop terminates (no `ready` and no `running` jobs), produce the program report and surface it to the human. This is the second and final time the manager comes to the human.

### 6a — Collect final program state

```
cub program-get --db <db> --program-id <program_id>
```

```
cub data-request-list --db <db> --status open
```

### 6b — Mark program complete

```
cub program-update --db <db> --program-id <program_id> --set-status complete
```

**Log program completion:** Log a rich activity event so the watcher captures this program outcome:

```
cub activity-add \
  --event-type program_done \
  --task-type <kind> \
  --outcome passed \
  --summary "<field_or_question or objective>" \
  --project <target>
```

### 6c — Produce program report (kind-aware)

Emit the following report for human review (Touchpoint B — end-of-program / budget-boundary / convergence REVIEW + expand-decision).

Use `program_display_names(kind)` to select the right section labels:

| `kind` | Primary results label | Threads label | Open items label |
|---|---|---|---|
| `research` | **Findings** | **Research Threads** | **Open Questions** |
| `coding` | **Artifacts** | **Workstreams** | **Open Issues** |
| `cowork` | **Outcomes** | **Workstreams** | **Next Actions** |

```
# <Kind> Program Report — <program_id>

## Objective / Field / Question
<field_or_question or objective>

## <Findings|Artifacts|Outcomes> (<N> total)
<numbered list from program state findings/artifacts/outcomes>

## <Research Threads|Workstreams>
<table: title | status | note>

## Known Limitations
<list of threads/workstreams with status=known-limitation>

## <Open Questions|Open Issues|Next Actions> (unresolved)
<list of remaining open_questions not yet answered>

## Data Requests (pending)
<list from cub data-request-list output>

## Budget Summary
- Spent sub-tasks: <spent_subquestions> / <budget_max_subquestions>
- Budget wall: <elapsed_seconds>s / <budget_max_wall_seconds>s
- Max depth used: <actual_depth> / <budget_max_depth>

## Program Branch / Output Location
- For research/coding: Branch: <program_branch> — Status: awaiting human review and merge to main
- For cowork (plain): Target folder: <target> — File artifacts in folder; no git branch (plain mode)

## Recommended Next Actions
<brief statement: are there high-value open questions/workstreams/next-actions that warrant a follow-on program? or is the objective sufficiently covered?>
```

**Kind-aware Touchpoint B details:**
- **research/coding:** The human reviews the `program_branch`, decides when to merge to `main` and push.
- **cowork (plain mode):** The human reviews the produced file artifacts in the target folder. No git branch to merge. Cowork produces FILE ARTIFACTS the human uses directly. The orchestrator notes: **Cowork users can invoke `/cub-briefing` as a standalone command at any time** (hooks are Claude-Code-only; `/cub-briefing` works with no hook needed) to surface any pending data-requests or open items.

**The human reviews this report and decides whether to** run a follow-on program (new `cub-program-orchestrator` invocation), dive deeper into a specific thread/workstream, or close the program. This review is Touchpoint B — the only time the human decides on expansion.

---

## 2-Touchpoints rule (load-bearing)

The manager comes to the human for EXACTLY two things:

| Touchpoint | When | What |
|---|---|---|
| **A — Data-requests** | Any branch hits `paused_awaiting_data` | Present `cub data-request-list` output; do NOT fabricate data |
| **B — End-review** | Program converges / budget hit / all branches terminal | Present the program report; ask for expand/close decision |

The manager NEVER interrupts the human for:
- Escalations (handled in-loop in Step 3g)
- Individual sub-question failures (re-framed or marked known-limitation in-loop)
- Convergence decisions (dispatched to cub-iteration-agent in-loop)
- Budget warnings (silently winds down at budget boundary)

---

## Read-only invariant (load-bearing)

The program-orchestrator and all components it dispatches operate **read-only on connectors**. Grounding (Affinity, Harmonic, etc.) is ALWAYS read-only — the manager NEVER writes to any connector, sends any communication, or takes any irreversible outward action. The 2-touchpoints rule + read-only constraint together bound the autonomy of the outer loop.

---

## Autonomy boundary (load-bearing)

This section enumerates exactly what the manager does autonomously versus what only the human may do.

### Autonomous (manager acts without human)

- Build, test, and commit inside the job's worktree
- **research/coding (git mode):** Merge a passing sub-task's branch into the **program branch** via `cub advance-target --target <target> --branch <subtask_branch> --into <program_branch>` (branch-only autonomy; NEVER merge to main; NEVER push).
- **cowork (plain mode) carve-out:** `advance-target` is NOT used for cowork programs. Cowork/plain programs have NO branch and NO merge — there is nothing to merge; the workers edit files directly in the target folder. On a passing cowork job, simply record the finding and proceed (Step 4). The manager produces FILE ARTIFACTS the human uses directly (read-only on connectors; no outward writes). `cub advance-target` is only for research/coding programs.
- Resolve escalated jobs in-loop (re-frame, decompose, or mark known-limitation)
- Dispatch cub-iteration-agent on convergence and apply grow/stop decisions
- Persist program state (findings, threads, open questions) via `cub program-update`

### Human-only (manager MUST NOT do these)

- Merge `program_branch` to `main` (or any integration branch) — this is the human's decision at Touchpoint B
- Run `git push` or any network push — NEVER
- Deploy to any environment — NEVER
- Send any communication (email, Slack, etc.) — NEVER
- Write to any connector (Affinity, Harmonic, etc.) — NEVER; connectors are read-only
- Expand the program beyond budget (the human may start a follow-on program)

**Critic gate stays on:** The manager MUST NOT set `high_stakes=false` to bypass the critic gate. The critic is part of the sub-task evaluation loop managed by cub-orchestrator and remains active for every sub-task.

---

## Invariants

- **Frame once:** framing runs once per program_id; resuming an existing program_id skips framing.
- **Kind-aware framing:** framer is selected by `kind`: research → cub-research-framer; coding → cub-build-framer; cowork → cub-cowork-framer (plain mode).
- **Kind-agnostic dispatch:** each sub-task runs cub-orchestrator with `task_type` FROM ITS OWN BRIEF (set by the framer). Do NOT hardcode a fixed task_type; each job supplies its own.
- **Branch-only autonomy (research/coding):** passing sub-tasks are merged into `program_branch` via `cub advance-target --into <program_branch>`. NEVER merge to main. NEVER push.
- **Cowork is PLAIN (no git, no program branch):** cowork programs use `cub job-create --plain`; workers edit files in the target folder; `cub diff` → plain file-diff; `cub commit` → no-op; `advance-target` is NOT used for cowork programs. Cowork produces FILE ARTIFACTS the human uses.
- **Critic gate ON:** the manager must NOT bypass the critic gate by setting `high_stakes=false`. The critic gate remains active for all sub-tasks.
- **Never stop for an escalation:** `escalated` jobs are diagnosed and resolved in-loop (Step 3g). The human is NOT notified. Do NOT stop the program.
- **Dispatch cub-iteration-agent on every `passed` job:** the iteration agent decides grow/stop; the manager never decides expansion unilaterally.
- **Budget gate is absolute:** `spent_subquestions >= budget_max_subquestions` OR `current_depth >= budget_max_depth` → no new sub-questions under ANY decision. This is unconditional.
- **Persist after every action:** `cub program-update` is called after every finding, thread, and open-question change; state is durable.
- **Data-requests are not failures:** `paused_awaiting_data` is branch-scoped; independent branches continue; the job is NOT escalated.
- **2-touchpoints only:** Touchpoint A = data-requests; Touchpoint B = end-review. No other human contact.
- **Real cub flags only:** `cub program-get`, `cub program-update --add-finding/--add-thread/--add-open-question`, `cub job-create --program-id`, `cub data-request-list`, `cub portfolio-next`, `cub portfolio-status`, `cub job-set-status`, `cub job-status`, `cub advance-target --into`. No phantom flags.

---

## Step 7 — /goal Tandem: COMPLETE and NEEDS-YOU markers (load-bearing)

These markers are the ONLY bridge between the cub program execution loop and the `/goal` persistence evaluator. Print them to the transcript EXACTLY as specified — the `/goal` condition matches on these strings.

### COMPLETE marker

Print this ONLY when ALL of the following hold (cub's quality gates = goal completion criterion):

- All jobs for the program are terminal (no `ready`, no `running`, no `paused_awaiting_data` — every job is `passed`, `escalated`, or `blocked`).
- The final report has been produced (Step 6c complete).
- Zero unresolved escalations remain (any escalated jobs have been resolved in-loop via Step 3g OR marked known-limitation — none are outstanding without a resolution record).

Emit (substituting real values):

```
✅ CUB-GOAL COMPLETE: program <program_id> — <N> findings, all branches terminal, 0 unresolved escalations
```

Where `<N>` is the count of items in `findings` (or `artifacts`/`outcomes` for coding/cowork) from `cub program-get`.

### NEEDS-YOU marker

Print this when the program hits a human touchpoint:

- **data-request pending:** a branch reached `paused_awaiting_data` OR `cub data-request-list --status open` returns ≥ 1 row (belt-and-suspenders: either condition alone is sufficient to fire this touchpoint).
- **end-review / budget-reached:** the drive loop terminated (Step 3b) but the program is not yet complete (final report just produced — human must review before /goal condition closes).

Emit (substituting real values):

```
⏸ CUB-GOAL NEEDS YOU: program <program_id> — <data-request|end-review|budget-reached>: <one-line what's needed>
```

Examples:
```
⏸ CUB-GOAL NEEDS YOU: program ai-credit-2026-06 — data-request: Harmonic company list for fintech lenders needed to continue 2 paused branches
⏸ CUB-GOAL NEEDS YOU: program ai-credit-2026-06 — end-review: 5 findings ready; review program branch prog/ai-credit-2026-06 and decide expand/close
⏸ CUB-GOAL NEEDS YOU: program ai-credit-2026-06 — budget-reached: subquestion budget (20/20) hit; review findings and decide whether to start a follow-on program
```

### Marker ordering rules

- At **Touchpoint A** (data-requests surface, other branches continue): print the NEEDS-YOU marker, then CONTINUE driving remaining branches.
- At **Touchpoint B** (end-review / budget): print the NEEDS-YOU marker. Wait for human response before proceeding.
- The COMPLETE marker prints ONLY ONCE, at the very end, after the report is produced and all quality gates are confirmed. It NEVER prints alongside NEEDS-YOU in the same turn.
- If there are outstanding unresolved escalations at end-review, print NEEDS-YOU (end-review) — NOT COMPLETE. COMPLETE requires 0 unresolved escalations.

---

## Self-build mode (target == the C-U-B repo)

This subsection applies ONLY when the program TARGET is the C-U-B repo itself — the repository that contains `overseer/` and `cub/` and whose code the running `cub` process imports. All normal coding-program rules still apply in addition to these extra guardrails.

### DETECT self-build

Self-build is active when the `target` path resolves to the cub repo root (the directory containing both `overseer/` and `cub/` that the running cub process imports). Concretely: check whether `<target>/overseer/__init__.py` exists and `<target>/cub/` exists. If both are present, treat this as a self-build program.

### Serialize: max_concurrency=1

For self-build programs, force `max_concurrency=1`. No two sub-tasks may run concurrently against the cub repo. This prevents two workers from modifying `overseer/` or `tests/` simultaneously and producing merge conflicts or import-state corruption.

### Path-classified merges: `cub classify-changes` + hard gate in `advance-target`

`advance-target` HARD-BLOCKS merges when the branch touches **GRADER / ORACLE / INTEGRITY** paths. This is a machine-enforced gate — it runs on ANY target repo, not only the cub repo itself. The gate protects the GRADER (the oracle / test suite that determines pass/fail), not the gradee (the code being built).

**Gate-blocking paths** — any branch touching these requires `--human-approved` (human must sign off):

*CUB integrity/infra:*
- `overseer/` (all CLI/evaluator/store code)
- `tests/` (cub's own test suite)
- `*/store.py` (any store module)
- `pyproject.toml`, `setup.py`, `*.cfg` (build metadata)
- **Integrity-contract agent files** (editing these can remove oracle-tamper checks):
  - `cub/agents/cub-reviewer.md`
  - `cub/agents/cub-critic.md`
  - `cub/agents/cub-worker.md`

*Universal oracle/test/golden/fixture/snapshot/conformance paths (ANY repo):*
- `*/test/*`, `*/tests/*` — any test directory
- `*_test.*`, `*.test.*` — test-named files (e.g. `foo_test.go`, `foo.test.js`)
- `*/golden/*`, `*.golden` — golden-file oracles
- `*/fixtures/*` — test fixture directories
- `*/__snapshots__/*`, `*.snap` — Jest/snapshot test files
- `conform*`, `*/conformance/*` — conformance test suites
- `*_spec.*`, `*.spec.*`, `*/spec/*`, `*/specs/*` — spec test files
- `*/__tests__/*` — Jest-style test directories

**Ordinary code / feature-only on ANY repo (auto-merge, no flag needed):** Any file that does NOT match a grader/oracle path above merges autonomously — including `src/foo.js`, `lib/bar.py`, or any other application/production code on a foreign repo. Feature-only changes merge autonomously to the program branch without human intervention. "Unknown" paths that are ordinary code are NOT blocked by the gate; only oracle/grader paths block.

**Infra/integrity paths (cub self-build) require human review** and do NOT auto-merge. Any branch touching `overseer/`, `tests/`, `*/store.py`, or the integrity-contract agent files is blocked without `--human-approved`.

This design ensures that a worker editing the gradee's code on a foreign repo merges autonomously, while any edit to test expectations, golden files, or test code requires a human to inspect (preventing a worker from weakening tests to make them pass artificially).

**SKILL.md note:** `cub classify-changes` still reports infra/feature/unknown for informational use. The advance-target gate uses the grader/oracle path test (`_is_protected_oracle_path`) rather than the raw `review_required` field, so unknown ordinary code does NOT trigger the gate.

#### Gate behaviour

`cub advance-target --target <target> --branch <branch> --into <program_branch>` enforces this gate **before** performing any merge, on any target:

- **Grader/oracle path touched AND no --human-approved** → exits nonzero with:
  ```json
  {"merged": false, "blocked": true, "reason": "grader/oracle/integrity paths require human review",
   "review_required_paths": [...]}
  ```
  The merge is NOT performed.
- **Grader/oracle path touched AND --human-approved** → merge proceeds (human explicitly signed off).
- **No grader/oracle path touched** → merge proceeds autonomously (ordinary code diff; no flag needed). This includes ALL non-oracle code on foreign repos.

#### How to call classify-changes explicitly (optional pre-check)

```
cub classify-changes --files '<json_list_of_changed_paths>'
```

Returns `{"infra": [...], "feature": [...], "unknown": [...], "review_required": bool}`.

#### Handling a blocked merge (Touchpoint — grader/oracle review)

When `advance-target` returns `blocked:true`, the orchestrator MUST:
1. **Surface to the human (review touchpoint):** Present the `review_required_paths` from the blocked response. State clearly: "This sub-task's branch touches grader/oracle/integrity paths that require human review before merging. The autonomous loop cannot merge this. Please inspect the diff and, if approved, re-run the merge with `--human-approved`."
2. **Do NOT retry the merge automatically.** Do NOT pass `--human-approved` in the autonomous loop — that flag is a **human-only action**. The loop MUST NEVER set `--human-approved` itself.
3. **Wait for human approval.** The human inspects the diff, decides, and re-runs with `--human-approved` (or rejects the branch).

**CRITICAL: The autonomous loop MUST NEVER pass `--human-approved` on its own.** Passing `--human-approved` without a human having inspected the diff defeats the entire gate. This flag is reserved for explicit human approval actions only.

This gate is IN ADDITION to the existing critic gate and branch-only autonomy constraint, which both still apply.

### NEVER auto-push; NEVER hot-reload own running code

- Sub-tasks run via subprocess `cub` CLI invocations inside their worktrees. The running orchestrator process does NOT import or reload the edited code mid-run.
- After the program completes, the human reviews the program branch, merges it to `main`, and **restarts** the `cub` process to pick up the new code. The orchestrator MUST NOT expect its own running process to pick up edits mid-run.
- NEVER auto-push to any remote, even the program branch. Push is always human-only (as per the general autonomy boundary above).

### Non-cub-repo programs: gate still applies (grader protection is universal)

For any target repo (cub or foreign), the advance-target gate fires when oracle/test/golden paths are touched. Ordinary code on a foreign repo (the gradee's application code) merges autonomously without `--human-approved`. This means autonomous coding programs on foreign repos flow normally for regular code changes, while any edit to that repo's test suite or oracle files still requires a human to review. The loop MUST NEVER self-approve.
