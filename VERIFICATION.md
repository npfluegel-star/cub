# CUB-as-Claude-Code — Live Verification (2026-06-19)

Verified on the user's Claude **plan** (no API key, no `claude-agent-sdk`) — exercising the real
re-platformed mechanics: the deterministic `cub` CLI + the orchestrator procedure dispatching real
Claude Code subagents (normal plan usage = ToS-clean).

## What ran (core orchestrator loop, end-to-end)
1. `pip install -e .` → `cub` entrypoint live; **`cub doctor` → all checks ok** (claude_backend / worker /
   learning all absent).
2. `cub brief-show` + `cub job-create` → worktree `/tmp/cubcc-warm-cub-warm1`, base sha captured.
3. **`cub-worker` subagent** dispatched on the worktree → created `add.py` (repo-relative path discipline
   honored).
4. `cub commit` → sha; **`cub check` (objective gate) → {"passed": true}**; `cub diff` + `cub principles-list`.
5. **`cub-reviewer` subagent** → strict JSON `{"verdict":"pass","confidence":1.0,...}`.
6. `cub iter-add` → `{"needs_review": 0}`; `cub job-set-status passed`; `cub job-status` → **passed**.
7. Dashboard (`overseer.dashboard`) reads the same DB → job board shows `warm1` / `passed`, `/jobs/warm1` → 200.
8. Sanity: `from add import add; add(2,3)` → `5` in the worktree.

**Result:** the loop (orchestrator → cub-worker → objective check → cub-reviewer → record → done) works
end-to-end on the plan with no Agent SDK and no API key. This is the ToS resolution, proven.

## Offline-validated (no Claude calls)
`.venv/bin/python -m pytest -q` → 99 passed: deterministic CLI (core/worktree-check/intake/RI/doctor),
plugin structure, and a CLI-coherence guard test that pins every skill/command CLI call to the real
argparse surface (prevents phantom-flag regressions).

## Intake flow — ALSO live-proven (2026-06-19)
Drove the `cub-intake` procedure end-to-end on the plan (notes → 2 dependent tasks):
1. Decompose → `cub order-tasks` → `["t1","t2"]` (t2 depends on t1).
2. Synthesized a check per task → `cub baseline-guard` → both `{"fails": true}` (correctly fail on the
   unbuilt repo — the trust anchor).
3. t1: `cub job-create` → **cub-worker** built `stringutils.py` → `cub check` passed → recorded →
   `cub advance-target` merged t1 into the target.
4. **Build-on-prior confirmed:** t2's worktree (cut from the advanced HEAD) already contained
   `stringutils.py`; **cub-worker** built `cli.py` reusing it → check passed → merged.
5. Final target has BOTH files; `python3 cli.py hi` → `HI!`; `cub job-list --batch-id b_demo` → t1 passed,
   t2 passed. The "drop in notes → builds multiple dependent things" capability works with no SDK.

## Caveats / not yet exercised live
- **Slash-command invocation** (`/cub-run`, `/cub-intake`, etc.) requires installing/enabling the plugin in
  `~/.claude` + restarting Claude Code so the commands register. The procedures + CLI are verified above;
  the slash wrappers are thin.
- **Reviewer-Intelligence** — live-touched (2026-06-19): `cub feedback-add` → `feedback-list --undistilled`
  → `principle-add` → `feedback-mark-distilled` ran live; the **gold-only-from-human invariant held live**
  (a synthetic `probe-add` left `gold-list` EMPTY; only a human `probe-grade` created a gold item);
  `score-tally` returned 0.667 on sample pairs. The reviewer-autograde step reuses the `cub-reviewer`
  subagent already proven in the core loop. (Full `/cub-learn` probe-cycle via the slash command still
  awaits plugin install + restart.)
- Workers leave an incidental `__pycache__` in the worktree (cosmetic brief-hygiene note).

## Reviewer v3 — convergence + reward-data (live, 2026-06-19)
- **cub-reviewer convergence output works live:** returned strict JSON `{verdict:pass, state:done, confidence:1.0, est_marginal_gain:0.0, ...}` on a complete solution. The done/improving/stuck axis is live.
- **Dataset engine + integrity invariant verified live:** a `real_run` example was held-out gold; a `practice_batch` example was **forced `held_out=0`** despite `--held-out 1` (synthetic can never enter the eval gold). `dataset-export` emitted clean JSONL of only the held-out gold.
- **convergence-eval:** `cub score-tally` computed agreement on `[reviewer_state, human_label]` pairs.
- Orchestrator state-branching (done→passed, improving→iterate incl {pass,improving}, stuck→escalate) + label capture is structurally tested; the reviewer's live output is shape-compatible with it.
- Deferred (non-blocking): record `est_marginal_gain` in the dataset (training signal); replay-label held-out test; iter-add diff via tempfile.

## Compaction / session-state survival (live, 2026-06-19)
- **`cub state-*` CLI** set goal/plan/decisions/focus/next-action for a project (migration v4; default DB via CUB_STATE_DB).
- **SessionStart hook re-injects on reset:** running `cub/hooks/session-start.sh` with `CLAUDE_PROJECT_DIR=<active project>` emitted valid `{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"<full state blob>"}}` — goal + plan with `[x]/[ ]` progress + decisions + focus + next action. This is what re-appears after a context **compaction** so a long run recovers its thread.
- **Silent for unknown/inactive projects** (exit 0, no output) — no cross-project noise; fail-safe verified across all error paths (cub missing, empty state, python missing → exit 0 silent).
- `cub-session` skill (upkeep discipline) + `/cub-resume` (manual reload) ship with it. matcher = `startup|resume|compact`.
- Caveat: Claude Code hooks verified; **Cowork** hook-loading still to verify (state files + `/cub-resume` work manually there regardless). Deferred minor: add a `shutil.which('cub')` skip-guard to the hook test (it needs the venv interpreter).

## /cub-do — zero-assembly autonomous completion (live, 2026-06-19)
Drove the `cub-do` procedure end-to-end on the plan from a single natural-language task ("create greet.py with greet(name) returning 'Hi, '+name, importable"):
1. **Session-state armed up front** (`cub state-set` goal + plan) — compaction-recoverable.
2. **Check synthesized + baseline-guarded** (`cub baseline-guard` → `fails:true` on the unbuilt repo).
3. **cub-worker** (subagent) built `greet.py`; `cub check` passed.
4. **cub-reviewer** returned `state:done` (convergence); job → `passed`; a `real_run` dataset label recorded; session-state closed (`status done`).
5. **Report** produced; artifact verified live: `greet('Ada')` → `'Hi, Ada'`.
Composition of the already-verified pieces (session/intake/orchestrator/convergence-reviewer/durability) behind ONE entry point — no manual brief-writing, human in only at the start + the report.

## Stall detection (live, 2026-06-19)
- **`cub stall-check`** verified on real store data: identical diffs across the window → `{stalled:true,"no diff change across last 2 iterations"}`; empty latest diff → `{stalled:true,"empty diff (worker made no changes)"}`; progressing diffs → `{stalled:false}`.
- **Orchestrator gate** runs `cub stall-check` after each `iter-add`, BEFORE the reviewer-state branch → escalates+labels on a stall even when the reviewer returned `state:improving` (deterministic ground-truth overrides judgment; the empty-diff worker bug class is now caught mechanically). Legacy commit_sha escalation demoted to a fallback.

## Passive self-grading — earned ramp-down (live, 2026-06-22)
- **Integrity (circularity guard):** `label-add --graded-by reviewer --held-out 1` → `held_out=0` (self-grade can't become gold); `--graded-by human --held-out 1` (real_run) → `held_out=1`.
- **Audit ramp shrinks as agreement climbs:** `audit-decide --rate-only` = 1/3 @0.50, 1/8 @0.78, 1/20 @0.90.
- **Drift trip-wire:** agreement 0.90→0.75 (drop 0.15) bumps the rate 1/8→1/3 (reason names the drift bump).
- **Exception+audit queue:** `dataset-list --audit-status pending_audit` returns the pending item; `self_accepted` excluded.
- **Metrics autonomy panel:** `cub metrics` shows agreement/n_gold/audit_rate/drift + audit_status counts {self_accepted/pending_audit/human_confirmed}.
Net: the loop self-accepts confidently, surfaces only exceptions + a shrinking audit sample, and re-tightens on drift.

## Drift / off-track detection — confidence-regression backstop (live, 2026-06-22)
- **`cub drift-check`** verified on real store data: declining confidences [0.9,0.7,0.5] → `{drifting:true,"confidence regressed 0.90->0.50 (drop 0.40 >= 0.15)"}`; strictly-declining-small [0.90,0.86,0.83] → `{drifting:true,"strictly declining over last 3 iterations"}`; rising [0.5,0.7,0.9] and flat [0.8,0.8,0.8] → `{drifting:false}`.
- **Orchestrator** runs `cub drift-check` after each `iter-add` alongside `cub stall-check` (2i-a stall, 2i-b drift, stall-first tiebreak), BEFORE the reviewer-state branch → escalates a regressing run with the PSG escalation label (`--graded-by reviewer --audit-status pending_audit`). Deterministic backstop: stall-check = not changing; drift-check = changing for the worse.

## Competence-aware workflows — A/B/C (live, 2026-06-22)
- **A (grade what you back):** `label-add --graded-by human --human-competence abstain --held-out 1` → `held_out=0` (can't tell never becomes gold); `--human-competence backed` real_run → `held_out=1`. (Verified in tests + integrity rule.)
- **B (independent cross-check):** `cub crosscheck-record` computes agree=verdict-match; `crosscheck-list --disagreements` filters; cub-critic adversarial agent + /cub-crosscheck surface divergence (reviewer vs critic, no rubber-stamp).
- **C (verifiability-first):** a synthesized recompute-and-compare evidence check on a research figure — baseline-guard `{fails:true}` on baseline (no report), PASS on the correct figure (mean=25.0), **FAIL on a wrong figure (mean=42.0) — caught** — without the human judging correctness.
Net: CUB no longer requires the human to be the oracle — it counts only what they back, runs independent checks where they can't, and makes the work prove itself.

## Critic operationalization — Phase D (live, 2026-06-22)
- **Adjudication:** `cub crosscheck-adjudicate --id <id> --outcome <critic_right|original_right|productive> [--lesson]` records the human's evidence-based call; invalid outcome / unknown id → rc=1.
- **Queue:** `/cub-review` surfaces `cub crosscheck-list --disagreements --unadjudicated` (diverged + un-adjudicated only — agreeing crosschecks correctly excluded, live-verified).
- **Critic → reviewer learning:** `/cub-learn` pulls `crosscheck-list --outcome critic_right` → `feedback-add` (--human-verdict/--note) → existing distill→principle→probe path (human-judgment invariant preserved).
- **Default gate:** orchestrator runs cub-critic INDEPENDENTLY at the done-candidate when `high_stakes` (cub-do defaults ON for no-natural-check tasks); critic fail → iterate with the objection or escalate at budget (never silent-pass); bounded by max_iterations.
- **Calibration panel:** `cub metrics` critic block — on the seeded analogue of the real run (4 diverged, 2 critic_right + 2 productive): `precision=0.50 value_rate=1.00`. Lets the user see if the critic stays valuable or cries wolf.

## Longitudinal self-improvement tracking — capstone (live, 2026-06-22, BUILT BY CUB)
- Built through cub's own loop: cub-worker implemented each task; cub-reviewer + cub-critic gated (both pass). The critic surfaced two real key_risks on cub's own code — a latent OUTCOME_KEYS metrics/snapshot drift hazard (T1) and a median_iters_to_done=0 sentinel that should read n/a (T2) — both hardened.
- **`cub snapshot`** records the 9 signals (shared `_compute_snapshot_metrics`, so snapshot == metrics, no drift). **`cub trend`** shows first→latest delta + direction per signal. **`/cub-improve`** = snapshot then trend.
- LIVE: two real snapshots (agreement 0.6→0.9 via set-agreement) → `cub trend` shows `✓ agreement 0.6→0.9`, `✓ audit_rate 0.333→0.05` (oversight shrinks as trust grows), `n/a` for <2-point signals (null-safe), `✗ principles flat`. CUB can now SHOW whether it's getting more autonomous + trustworthy over time.

## Portfolio DAG scheduler — parallel/portfolio runs (live, 2026-06-22, BUILT BY CUB)
- Built through cub's own loop (worker→reviewer→critic per task). The critic caught real issues each task: a double-run window in the wave scheduler (job-runner crash before self-marking running → hardened: scheduler marks running before dispatch + reconciles crashed runners), and **live verification caught a genuine inert-scheduler bug** (create_job hardcoded status='running' → portfolio-next never returned new jobs → fixed with a status param + pending-on-intake).
- **Deterministic primitives:** `jobs.deps` (migration v12) + `store.portfolio(batch_id)` (per-job state ready/waiting/running/passed/escalated/blocked, transitive) + `ready_jobs`; `cub portfolio-status [--batch-id] [--json]` + `cub portfolio-next --batch-id`.
- **Scheduler:** `/cub-portfolio` (12th command) — decompose via cub-intake (jobs created pending with --deps) → wave loop: portfolio-next → dispatch ready set CONCURRENTLY (max-concurrency, dispatching-parallel-agents; scheduler marks running before dispatch) → recompute → halt failed branches → final portfolio-status report.
- LIVE: DAG A→{B,C}→D walked correctly — next=[A] → A passed → next=[B,C] (parallel) → B,C passed → next=[D]; failure branch (C escalated) → D blocked, B ready (independent branch unaffected). Counts {passed:1, ready:1, escalated:1, blocked:1}.

## Compounding project memory (live, 2026-06-22, BUILT BY CUB)
- Built through cub's own loop (worker→reviewer→critic per task). The critic caught real bugs each step: M2 — CLI guards (invalid-kind/unknown-retire rc1) were untested (store-only tests) → added genuine CLI tests; M3 — **memory keyed on the EPHEMERAL worktree_path** (`{target}-cub-{job_id}`) so it would never compound → re-keyed to the stable target-repo path (same as session_state $PWD). Both fixed + critic re-verified.
- **Store (v13/v14):** `memory_notes` (project-scoped, typed: decision/convention/framework/solution/risk/correction) + add/list(ranked: keyword-overlap then recency, capped)/retire/bump + count_memory; strict project scoping (leak-proof).
- **CLI (13 commands):** `memory-add`/`memory-list`/`memory-retire` + `/cub-remember`.
- **Capture (high-signal):** `/cub-remember` + corrections bridge (/cub-learn + critic_right → `--kind correction`) + end-of-task curated extraction (≤3 durable notes), all keyed by the stable project.
- **Inject (the payoff):** orchestrator fetches `memory-list --project <stable> --query <goal> --limit 15` and passes PROJECT MEMORY to BOTH worker (follows decisions/conventions/solutions, avoids risks) and reviewer (Memory axis ENFORCES them; JSON schema unchanged); cub-do/cub-intake surface it at brief time.
- **Measure:** `memory_count` in metrics + snapshot (v14) + trend (higher-is-better).
- LIVE: ranked project-scoped retrieval (IRR note ranks first for "IRR returns" query); personal project sees only its own note (the work project's notes never leak); trend `✓ memory_count: 3 → 5`. NET: cub stops re-meeting your projects as a stranger — it accumulates + applies project knowledge so work compounds.

## Boom 1 — Proactive briefing (live, 2026-06-22, BUILT BY CUB)
- Built via cub's loop (worker→critic per task). `cub briefing --db [--project] [--json]` scans state → needs_you / could_do_next / health (prioritized, capped, null-safe); SessionStart hook surfaces a one-line "⚠ N need you" summary (fail-safe, verified); `/cub-briefing` (14th command) + scheduled-driving doc; dashboard `/inbox` route shares one `build_briefing()` with the CLI (no drift).
- LIVE: seeded (1 escalated, 1 reviewable, 1 ready, 1 undistilled fb, agreement 0.85) → `⚠ 3 need you · 1 ready · agreement=0.85`; needs_you=[escalated_jobs, reviewable_iters, undistilled_feedback], could_do=[ready_jobs: rdy], health.agreement=0.85. cub is now proactive (pull→push).

## Boom 2 — Real-data grounding (read-only) (live, 2026-06-22, BUILT BY CUB)
- cub-worker gains a read-only Grounding section + ToolSearch; when a brief declares AVAILABLE SOURCES it loads ONLY read tools and records pulled data to the artifact. Plumbed through orchestrator 2b + cub-do/cub-intake (default empty = no connectors, backward-compat).
- SAFETY (load-bearing): read-only enforced by prose + a STRICT tested guard — a tool is permitted ONLY IF it begins with a read verb (search/get/list/query/find/lookup/read/fetch) AND contains NO write verb anywhere in its name (create/update/send/delete/upsert/add/set/compose/approve/remove/edit/draft/suppress/confirm). Critic caught a prefix-only loophole (get_and_update_contact); hardened to no-write-verb-anywhere + tested.
- LIVE: ToolSearch-selected a connector's read-only connection-status tool and called it → the user's CRM/data connectors reported connected; no data pulled, no write tool used. Premise confirmed: a cub agent can ground on real connectors read-only.

## Boom 3 — Specialist society (2026-06-23, BUILT BY CUB)
- Roster: cub-research-analyst (grounding-capable, inherits the hardened read-only rule; analytical/show-the-work emphasis) + cub-writer (voice/clarity) + cub-worker (coding default). 5 agents.
- Routing: cub-do/cub-intake classify task_type ∈ {coding,research,writing,diligence,architecture}; orchestrator step 2b routes research→cub-research-analyst, writing→cub-writer, coding/architecture/diligence/missing/unknown→cub-worker (UNCONDITIONAL fallback — never fails to dispatch). Reviewer+critic unchanged (agent-agnostic grading).
- Critic earned its keep twice: (1) the new agents were UNTESTED incl. the safety-critical read-only grounding rule → 12 tests added; (2) cub-intake step 3g didn't forward task_type → routing was DEAD on the intake path → fixed + RT8 tightened.

## Boom 4 — Deep research verification (live, 2026-06-23, BUILT BY CUB)
- Three deep patterns in cub-do (independent-model / sensitivity-sweep / real-data-cross-check via read-only grounding), each a baseline-guarded check; required for `task_type=research` (the DOMAIN — a shallow recompute does NOT satisfy it; critic caught + closed a high_stakes-bypass). cub-reviewer Evidence axis enforces it for research artifacts.
- LIVE: an independent-model check (recompute the return a different/correct way) CAUGHT a methodologically-wrong figure (a naive expected-multiple figure vs the correct probability-weighted value, on a synthetic fixture) and passed the correct value; baseline-guard fails:true on baseline. The Jensen-class error a critic had caught by hand in an earlier research run is now caught automatically.

## Research Program Manager (the agent-of-agents) — live, 2026-06-23, BUILT BY CUB
Built via cub's loop (worker→critic per task; the critic FAILED & fixed 4 real issues: PM4 reconcile budget-bypass; PM5 ILLUSORY budget gate (spent never incremented) + non-durable escalation cap; PM6 converged programs never surfaced for review).
PM1 program_state store+budgets+program_id · PM2 cub-research-framer (field→sub-questions DAG) · PM3 needs-data branch-scoped pause (paused_awaiting_data) · PM4 cub-iteration-agent (expand/stop, ABSOLUTE budget gate) · PM5 cub-program-orchestrator (resolve-escalations-IN-LOOP, bounded, read-only, 2 touchpoints) · PM6 briefing/dashboard program view · 590 tests, 16 commands, 6 agents.
LIVE end-to-end walk: FRAME spent=3/3 (job-create --program-id increments → budget gate REAL) · DRIVE ready/waiting DAG · NEEDS-DATA sq3 paused, sibling sq1 ready, dependent waits NOT blocked (branch-scoped) · RESOLVE-IN-LOOP sq1 escalated → durable escalation_count=1 (manager handles, no human stop) · BUDGET spent=4/3 → gate FIRES (no runaway) · BRIEFING surfaces only program touchpoints (data_request + program_review, needs_review=True). NET: give cub a field/question and it runs a long, bounded, near-autonomous research program; human only for data-access + end-review.

## Coding Program Manager + Self-Build (branch-only autonomy) — live, 2026-06-23, BUILT BY CUB
Generalized the program-manager engine to kind ∈ {research, coding, cowork-deferred}. Built via cub's loop
(worker→critic; the critic FAILED & fixed 5 real issues: C1 no-into output shape; C2 circular brief/job-create
ordering; C5 unknown-path classify default (auto-merge escape); C6 implicit classify gate outcome — plus C1's
backward-compat). C1 kind+program_branch+`advance-target --into` · C2 cub-build-framer (objective→coding DAG) ·
C3 kind-aware + branch-only cub-program-orchestrator · C4 cub-iteration-agent coding triggers · C5 self-build mode
+ `cub classify-changes` · C6/C7 `/cub-program --kind` + `--self-improve`. 682 tests, 17 commands, 6 agents.
DECISIONS (user): branch-only autonomy; self-build = standing loop but cadence GATED by a reviewed safe-demo;
coding first, cowork deferred.
LIVE: classify-changes — feature-only→auto-merge, infra/unknown/mixed→human review (fail-safe). Branch-only —
`advance-target --branch sub-task --into cub-program/p1` merged to the program branch, MAIN HEAD UNTOUCHED,
feature only on the program branch, program kind=coding. NET: give cub a coding objective (or point it at itself)
and it runs a long, bounded, BRANCH-ONLY build program — you review the branch and merge to main + push.
Self-improve standing loop wired (/loop|/schedule) but enable the cadence only after a reviewed safe-demo.

## Cowork-Ready cub (portable + git-decoupled) — live, 2026-06-23, BUILT BY CUB
Goal: a universal plugin a NON-TECHNICAL coworker downloads in Claude Cowork for long projects. Built via cub's
loop (worker→critic; critic FAILED & fixed real issues: DB-default backward-compat noted, git-absent crash,
plain-propagation gap). Decisions: coworker=non-technical (git-decoupling required); package CLI + smoke-test
Cowork first (not MCP). Spec docs/superpowers/specs/2026-06-23-cowork-portability-design.md. 771 tests, 19 commands.
PHASE A (distribution): installable CLI (version 0.1.0, `python -m overseer` entry-independence, `/cub-setup`
bootstrap via pipx/pip git+), per-project DB (--db > CUB_STATE_DB > <cwd>/.cub/state.db > ~/.cub), `cub doctor`
health check (git OPTIONAL), remote marketplace (`/plugin marketplace add npfluegel-star/cub`), INSTALL.md
(Code+Cowork), docs/COWORK-SMOKETEST.md (USER-RUN checklist; hooks are Code-only → Cowork uses /cub-briefing).
PHASE B (git-decouple): plain-files mode (overseer/plainmode.py snapshot_dir+plain_diff; v19 jobs.plain+snapshot;
job-create --plain or auto when no git repo/binary; cub diff→plain file-diff, commit→no-op, advance-target
skipped); cub-cowork-framer (knowledge-work objective → mixed task_type plain tasks); kind=cowork orchestrator
path (plain, read-only, file artifacts, kind-aware report, --plain propagated to expansion/re-frame).
LIVE: a cowork program on a PLAIN folder with NO git — program kind=cowork (no branch); job-create --plain (no
worktree, no .git created); specialist produced market_memo.md → `cub diff` plain file-diff showed "NEW:
market_memo.md" + content; cub commit no-op (plain); .cub/ skipped by snapshot. git-absent → plain fallback tested.
NET: a non-technical coworker installs cub in Claude Cowork (/cub-setup), points it at a folder of notes, and runs
long bounded knowledge-work programs — no git, no terminal, no author setup. REMAINING: PA5 user-run Cowork
smoke-test (resolves pip/git/skills facts in the real Cowork VM) — then finalize any Cowork-specific install detail.

## ML Flywheel — Phase E: eval harness (live, 2026-06-23, BUILT BY CUB)
Frozen versioned eval set (v20 eval_sets/eval_items — human+backed gold ONLY, immutable; integrity tested) +
ECE/Brier + cub eval-score + v21 eval_runs + /cub-eval (replay reviewer over a frozen set) + cub eval-gate
(regression gate). 827 tests, 20 commands. Built via cub's loop (critic caught: eval-set integrity confirmed,
metric math verified, get_latest CLI gap, gate-logic verified).
LIVE: eval-score perfect→{agreement 1.0, ece 0, brier 0}; overconfident (conf .9, 50% acc)→{ece 0.40, brier 0.41};
eval-gate blocked a regressing candidate (agreement 0.80 vs baseline 0.88, drop 0.08 > min-drop 0.02 → pass=False)
and accepted an improving one (0.91 → pass=True). The foundation: every later flywheel change (optimization,
self-play) is now measurable + regression-gated.

## ML Flywheel — Phase A: active learning (live, 2026-06-23, BUILT BY CUB)
cub audit-priority ranks ungraded examples by info-gain (0.5*uncertainty + 0.3*disagreement + 0.2*marginal-gain);
/cub-review surfaces highest-info first (ramp=volume, priority=which); sampled_by tag (v22) + active_grade_fraction
metric (v23). Integrity invariant untouched (sampled_by metadata-only). 876 tests.
LIVE: seeded confident(0.97)/boundary(0.52)/disagree(0.80+crosscheck) → audit-priority ranked disagree(0.500) >
boundary(0.480) >> confident(0.030); confident last. Scarce human grading now targets the most informative examples.

## ML Flywheel — Phases O + S (live, 2026-06-23, BUILT BY CUB)
PHASE O (optimization): /cub-optimize — propose principle edits from eval failures → apply → /cub-eval candidate →
eval-gate → ACCEPT only if it beats the frozen eval, else REVERT (critic caught a stale-baseline hole: baseline
now re-evaluated after each accept so no regression-vs-best ships). cub demos-select — gold-only few-shot demo bank
(relevance+diversity+clarity), eval-gated like principles.
PHASE S (self-play): cub-critic GENERATE mode (hard near-miss cases) + checker mode; /cub-selfplay: generate →
reviewer grades → fooled (reviewer≠intended) → surfaced probe (source=selfplay) + feedback for /cub-learn; bounded.
selfplay_blindspots metric (critic caught conflation with learn-loop surfaced probes; fixed with source='selfplay'
marker v25). 938 tests, 22 commands.
LIVE: S4 — seeded 1 learn-loop surfaced probe (null source) + 1 self-play surfaced probe (source=selfplay) →
selfplay_blindspots=1 (only the self-play one; learn-loop excluded); total surfaced=2. De-conflation correct.

## ML Flywheel — COMPLETE (E→A→O→S, 2026-06-23)
E frozen eval+regression gate · A active learning (info-gain grading) · O eval-gated principle/demo optimization ·
S adversarial self-play. cub now has a measured, regression-gated learning flywheel: a frozen eval makes
improvement provable; active learning spends grading where it teaches most; optimization fits the program to the
eval (never shipping a regression); self-play mines + closes blind spots. Groundwork laid for the reward-model
endgame (Tier-3, data-gated).

## ML Tier 2/3 — Phase T1: gate-calibration (live, 2026-06-23, BUILT BY CUB)
Pure-stdlib Platt+isotonic confidence calibrator (v33) fit on gold (reviewer_confidence->correct), pick lower-ECE;
verify-trigger maps confidence through it before the 0.7 threshold (backward-compat: no calibrator -> raw);
calibration_ece in snapshot/trend. 1145 tests. (Migration runner extended for callable migrations, v34.)
LIVE: no calibrator -> raw 0.8 -> verify-trigger fires=False. Fit on overconfident gold (conf .9, 50% correct) ->
isotonic, ECE 0.4->0.0; calibrated(0.8)=0.500. WITH calibrator -> raw 0.8 -> calibrated 0.500 -> verify-trigger
fires=True (low_reviewer_confidence). The autonomy gates now run on CALIBRATED confidence; an overconfident
reviewer triggers oversight it would have skipped.

## ML Tier 2/3 — Phase T2: contextual bandit (live, 2026-06-23, BUILT BY CUB)
decision_log (v35) + policy_value (v36): logs cub decisions (route/check_pattern/high_stakes/audit_rate) with
context+action, backfills reward on EVERY terminal exit (pass 1.0 / any escalation 0.0); policy-recommend exploits
the highest-mean action + epsilon/under-pull exploration (heuristic fallback when no data / should_explore);
ADVISORY (never overrides the unconditional cub-worker fallback). policy_lift metric in trend. 1187 tests.
LIVE: seeded route outcomes (research-analyst 6/6 pass, cub-worker 2/6) -> policy-update -> policy-recommend(route)
= cub-research-analyst (mean_reward 1.00, should_explore False). cub's decisions now learn from outcomes.

## ML Tier 2/3 — Phases T3 (embeddings) + T4 (reward model) (live, 2026-06-23, BUILT BY CUB)
T3 (embeddings, optional [ml] extra): overseer/embed.py (local sentence-transformers, graceful fallback);
embedding_cache (v37); demos-select/memory-list --vector (semantic ranking flips lexical-but-wrong); semantic
rubric.is_duplicate; cub error-clusters (KMeans on failures -> systematic-weakness groups) + briefing
weakness_clusters. LIVE: cos(overconfident-reviewer, overconfident-grader)=0.418 >> unrelated 0.016.
T4 (reward model, data-gated, ToS-clean LOCAL sklearn — NOT a Claude fine-tune): overseer/reward.py (features =
embedding + structured signals; train_reward_model; predict); v38 reward_model + v39 eval cols; train-reward GATED
by finetune-readiness; reward-eval (held-out agreement/ece/brier); reward-promote (promote ONLY if agreement>=min
AND ece<=max — bad model rejected); reward-predict (iteration-0 ADVISORY triage, NEVER auto-accepts — reviewer/
critic/human authoritative). LIVE: train-reward REFUSED at 3 gold (<20); at 24 gold -> ready -> trained (n=27,
acc 1.0), reward-eval agreement 1.0.
ML TIER 2/3 COMPLETE (T1 calibration -> T2 bandit -> T3 embeddings -> T4 reward model). 1327 tests, migrations
through v39. ENV NOTE: the [ml] install broke this .venv's editable install (python3.14 .pth not processed);
repaired with a .venv-local sitecustomize.py (NOT committed). NET: cub's gates are calibrated, decisions learned,
retrieval semantic + weakness-diagnosing, and a local learned-reviewer stands ready to triage once gold accrues.

## The Watcher — Phases O1-O5 (live, 2026-06-24, BUILT BY CUB)
Private home-level activity log (~/.cub/activity.db, v40) spanning all sessions; capture-level off|metadata|rich
(off=nothing, metadata=content stripped, rich=redacted via _redact: sk-/ghp_/AKIA/bearer/email/long-tokens); LOCAL-
ONLY. Capture wiring: fail-safe Stop hook (activity-log.sh) + cub job/program completions log activity-add events.
cub patterns (v41 learned_patterns): temporal (day/hour rhythms), sequential (A->B), velocity (per task_type), +
content themes (optional [ml]); support>=min, thin-data -> "still learning" (no over-claiming). build_briefing
surfaces a proactive "it's Monday — you usually X" line for patterns above threshold (wired into both real call
sites + fail-safe); the bandit decision context merges day_of_week+hour (temporal-aware routing). Critic earned its
keep: caught the briefing patterns block being DEAD in production (call sites didn't pass activity_store) + the
bandit enrichment only firing when --context absent + a doc overclaim — all fixed + end-to-end tested. LIVE: seeded
4 Monday-AM research sessions -> patterns finds Monday temporal (support 4), research->writing sequence (support 4),
velocity research=1800s/writing=1200s. THE WATCHER COMPLETE. 1501 tests, migrations through v41. Privacy: SELF-scope,
local-only, configurable capture; cross-coworker deferred (consent/team-scale).

## Learning Loop Activated — P1-P3 (live, 2026-06-24, BUILT BY CUB)
Phase 0 diagnosis: Fork B — capture was leaking (0 captured rows in any live db; real usage + direct subagent
dispatch bypassed the orchestrator job loop). Fix: capture rides on the verdict-producing seam (reviewer+critic) +
a single home-level learning db.
- P1 capture: _resolve_review_db (~/.cub/review.db / $CUB_REVIEW_DB) = global learning db; `cub review-capture`
  (content-hash id, idempotent) wired into cub-reviewer.md + cub-critic.md + orchestrator. GUARDRAIL: always
  graded_by=reviewer/human_label=""/held_out=0 — a self-grade can NEVER become gold (hardcoded, no flag). LIVE: 2
  captures of same content -> 1 row, not gold.
- P2 grading: `cub review-next` (pending_audit ranked by audit-priority info-gain) -> compact cards + progress;
  `cub review-grade pass|fail|abstain` writes human gold via the EXISTING label-add path (pass/fail -> held_out=1
  graded_by=human backed; abstain -> not gold); /cub-review fast batch loop; progress shows gold N/10 (calibrator)
  + N/20 (reward). ONLY human review-grade creates gold. LIVE E2E: capture -> review-next ranks low-conf/high-gain
  first -> grade pass -> finetune n 0->1; abstain stays not-gold.
- P3 cadence: `cub maintain` (policy-update when >=K NEW backfilled outcomes accrued SINCE LAST REFIT [trickle-
  accumulating marker, v42 maintenance_state] + calibrate-confidence self-gated identity<10 pairs); Stop hook calls
  it FAIL-SAFE; orchestrator decision-log retargeted to the global review db (bandit consolidates); briefing
  learning_readiness line. GUARDRAILS (live + critic-verified): maintain NEVER trains/promotes the reward model,
  NEVER writes gold, calibrator stays identity below 10 pairs. Critic caught a trickle-starvation bug (marker
  advanced every call) -> fixed (advances only on refit).
LEARNING LOOP ACTIVE. 1586 tests, migrations through v42. NO gate weakened. NEXT (user): real cub usage now captures
provisional rows; grade ~20 high-info-gain items via /cub-review (single-digit minutes) -> finetune-readiness flips
ready, the calibrator activates + lowers ECE, the bandit refits on the Stop-hook cadence.

## Learning Substrate Consolidated + Ship-Ready — Phases A-D (live, 2026-06-24, BUILT BY CUB)
Readiness audit found the learning-loop consolidation was half-done (split-brain). Fixed, NO gate weakened:
- A: 19 learning commands + metrics/snapshot learning-fields default to the home review db via
  _resolve_review_db(args.db) (explicit --db wins). LIVE: grade -> bare finetune-readiness/dataset-list/metrics all
  reflect it (split-brain gone). Critic FAIL on metrics env-gate -> fixed to the same resolver rule.
- B: ALL judgment-table writes -> review db (full crosscheck lifecycle record/list/adjudicate/mark-distilled +
  cub-do/verify-loop/program gold+provisional+crosscheck; verify-loop REAL gold no longer stranded per-project);
  orchestrator redundant per-project provisional label-add removed (review-capture sole provisional write);
  audit-decide ramp replaced by active-learning sampling (review-next top-N by info-gain). Critic FAIL on partial
  crosscheck set -> fixed (complete judgment-table audit; crosscheck_round stays per-project as job-scoped).
- C: verify-nudge.sh + session-start.sh read the REVIEW db (was $dir/cub.db -> nudge never fired); emit "N in
  grading queue — /cub-review (gold X/20)"; build_briefing learning_readiness gains pending_audit_count. FAIL-SAFE.
  LIVE: nudge fires from review db; no-cub -> rc0 silent.
- D: bundled wheel REBUILT (73KB stale -> 88KB) — LIVE: installs into a clean venv, cub works from any cwd, all
  learning-loop commands present (review-*/maintain/patterns/activity-*); wheel-freshness test guards staleness;
  docs/LEARNING-LOOP.md operator guide + README link.
CONSOLIDATION COMPLETE: one coherent learning substrate (~/.cub/review.db) — grade once and every command, the
briefing, the nudge, and the cadence agree; teammates install a cub that actually has the loop. 1662 tests, no gate
weakened (no self-grade->gold; 20/0.85 untouched; no --force; no auto-promote; calibrate gated >=10).

## Deep /goal Tandem + Tractable Grading — G1-3 + T1-4 (live, 2026-06-25, BUILT BY CUB)
Two separate problems solved, integrity SACRED, no gate weakened.
GRADING (the user can't certify correctness):
- G1 confirm-not-derive cards: review-next carries proposed verdict + raw+calibrated confidence + verification
  {independent_n, machine_anchored_n (canonical independence_stats), correctness_machine_verified} + reasoning;
  /cub-review ALWAYS prompts the human-judgeable axes (no rubber-stamp). Critic FAIL on rubber-stamp framing +
  machine_anchored over-count -> fixed.
- G2 decompose grade (v43 axis_grades): user backs human-judgeable axes (relevance/addressed_ask/obvious_errors/
  style/completeness) + a correctness disposition {backed-pass/fail, machine-verified, unsure, abstain}. SACRED
  (critic 0.93 + live): ONLY backed-pass/fail (or adjudicated) -> correctness gold; machine-verified/unsure/abstain
  NEVER -> correctness gold (held_out=0, corroborated); human-axis backing is additive/informational, does NOT feed
  the correctness gate (20/0.85 unchanged). A hard item is now a USABLE grade instead of a useless abstain.
- G3 lean-on-verification routing: recommended_action (grade-human-axes / your-correctness-call / verify-first) +
  review-next --prefer-gradeable (default on) + cub review-status coverage. Presentation/ordering only.
TANDEM (cub executes the goal under /goal):
- T1+T2 /cub-goal: mirrors objective (state-set), frames a cub PROGRAM, outputs the /goal condition (markers),
  resume-drives. cub-program-orchestrator emits ✅ CUB-GOAL COMPLETE ONLY when terminal+quality-gated (cub's gates =
  the goal completion criterion) or ⏸ CUB-GOAL NEEDS YOU at a human touchpoint (open data-request OR
  paused_awaiting_data OR end-review/budget — never buried). cub program-status readout. Critic FAIL on data-request
  touchpoint burial (--status pending vs open) -> fixed + belt-and-suspenders. Guardrails preserved (branch-only/no
  push/deploy/send/merge; critic-on; budgets).
- T3+T4: activity-log.sh Stop hook surfaces program status as non-blocking additionalContext when a program is active
  (FAIL-SAFE: exit 0, empty/valid-JSON-only, coexists with /goal's Stop hook); docs/CUB-GOAL.md user doc + README.
PROGRAM COMPLETE. 1811 tests, migration v43. Boundary: /goal=persistence, cub=execution+quality+capture; the /goal
loop drives cub's capture+maintain cadence for free (grading data accrues while it runs).

## Grading close-out — per-axis reviewer output (C1) + human-axis gold USED (C2) (live, 2026-06-25, BUILT BY CUB)
Closed the two buildable gaps from the honest audit (the live /goal + /cub-review shakedowns remain user-run).
- C1 (v44): cub-reviewer emits optional per-axis axis_verdicts; review-capture --axis-verdicts stores axis_proposals
  (distinct from human axis_grades); review-next card surfaces the machine's per-axis proposals; /cub-review pre-fills
  + one-key confirm per axis. INTEGRITY (live+critic 0.93): machine proposals NEVER create gold — only explicit human
  backing does; orchestrator parse unaffected (additive). So decompose+confirm is real (machine proposes, user
  confirms) not user-decomposes-manually.
- C2 (critic 0.93): store.per_axis_agreement (machine proposal vs human backing, both halves required) surfaced in
  finetune-readiness/metrics/review-next per_axis_reliability — the user sees which axes the reviewer is reliable on
  (relevance 1.0) vs not (style 0.0). INFORMATIONAL only: never creates gold, never touches the correctness gate
  (20/0.85). Closes "human-axis grades were captured but unused."
1866 tests, migrations through v44, wheel rebuilt (95KB+) with the new commands. REMAINING (honest): live /cub-goal
under a real /goal loop + a real /cub-review session on hard work (user-run); per-axis CALIBRATION/training and the
inherent ceiling (pure-qualitative correctness gold) deferred/unclosable.

## Oracle & Integrity Hardening — O1-O3 (live, 2026-06-25, BUILT BY CUB) — the gradee must not edit the grader
Prompted by a real incident (a cub worker in another repo hand-edited the conformance suite + golden to pass). cub
had the same gap; now hardened to ENFORCED guards, no longer reliant on reviewer vigilance.
- O1 (v45): per-task oracle freeze at job-create (jobs.oracle_paths/checksums via --oracle-files-json, wired into
  cub-intake step 3e) + `cub oracle-verify` (recompute worktree oracle hashes vs frozen) + orchestrator step 2d
  REJECTS a check pass if tampered. Critic FAIL (freeze inert in real flow) -> fixed (freeze at job-create) + load-
  bearing flow-level test. Critic re-gate 0.93.
- O2: `advance-target` HARD-BLOCKS merges touching GRADER/ORACLE/INTEGRITY paths (_is_protected_oracle_path: cub
  infra/contracts + universal test/golden/testdata/fixtures/__snapshots__/conform/spec globs incl. pytest test_*.py +
  conftest + JUnit Test*.java + *.approved/*.expected/baseline/cassettes) unless a human passes --human-approved
  (loop never self-approves); FAILS CLOSED (can't classify -> block). Critic FAIL x3 (inert-prose->enforced; over-
  trigger on foreign code->grader-scoped; test_* prefix gap + fail-open + Go/Java conventions) -> all fixed. 76 gate
  tests. Catches the foreign-repo oracle (the incident) at the merge layer.
- O3: per-task oracle-verify UNIFIED with the grader predicate (git-diff vs base_sha flags ANY protected-grader edit,
  catching pre-existing golden/tests per-iteration on git repos; degrades to the checksum phase for plain-mode/no-git,
  documented). cub-worker.md HARD oracle contract (never edit oracle; stop+surface); cub-reviewer axis 8 + cub-critic
  axis 7 REQUIRED oracle-tamper check (verdict=fail if oracle moved; don't trust the check). docs/ORACLE-INTEGRITY.md.
ORACLE & INTEGRITY HARDENED. 1982 tests, v45, wheel rebuilt. LIVE: grader-path predicate (test_*.py/conftest/golden/
testdata/Test*.java/overseer/ -> BLOCK; src/foo.js/README/attest.py -> flow); a worker editing a frozen or pre-
existing oracle -> oracle-verify tampered -> pass rejected; a self-build/integrity merge -> advance-target blocks
without --human-approved. Boundary: plain-mode (no-git) relies on the checksum phase + the reviewer contract.

## Genre Hardening Round 2 — reward-hacking vectors H1-H4 (live, 2026-06-25, BUILT BY CUB)
After O1-O3, a threat-model audit mapped the rest of the genre (worker games its grade). Threat model chosen:
reward-hacking Claude (NOT adversarial); full lockdown (Bash sandbox / signed audit log / run-twice / approval
tokens) deferred (costs autonomy for a no-incentive threat). Guards fire only on tampering — autonomy preserved.
The critic earned its keep brutally: 6 FAILs across H1/H2/H4, every one a real exploitable gap.
- H1 freeze check_command (v46 hash + v47 text): oracle-verify flags command SUBSTITUTION (sha != frozen) +
  wrapper-script tamper (a path token in the FROZEN command that's in the worker's git-diff — modify OR delete).
  Critic FAIL x3: initial; live-brief source (→ frozen text); deletion via AND (→ diff-membership). Closes the
  "neuter the check" hole O1 left.
- H2 oracle-verify FAILS CLOSED on git-history rewrite: git merge-base --is-ancestor base_sha HEAD; non-ancestor
  (rebase/amend/reset/orphan) → tampered. Critic FAIL: gc-prune evasion (128 disambiguated: not-a-repo→graceful,
  real-repo+pruned-base→fail-closed). Makes O3 un-evadable.
- H3 grader prompt-injection defense (prose): cub-reviewer/critic UNTRUSTED-DATA boundary (worker diff/notes = data
  not instructions; ignore embedded directives/self-assessment — zero weight; trust only CHECK RESULT + own analysis
  + oracle-verify); orchestrator fences the diff (BEGIN/END UNTRUSTED) at both dispatches.
- H4 single human-gold entry point: review-grade (+ --provenance adjudicated) is the ONLY writer of held_out=1/
  graded_by=human gold; label-add --graded-by-human REJECTED; replay-label → graded_by=reviewer/held_out=0. Critic
  FAIL x2: label-add, then replay-label escape → full audit of all 4 add_dataset_example callers + completeness test.
  The autonomous loop has NO human-gold command by construction.
GENRE HARDENED (reward-hacking tier). 2089 tests, migrations through v47, wheel rebuilt. NO autonomy cost (guards
fire only on tampering). Out of scope (documented): Bash sandbox, signed/immutable gold audit log, --human-approved
token, run-twice determinism, raw-Python/direct-DB add_dataset_example — revisit only if cub is shared with
untrusted/teammate agents.
