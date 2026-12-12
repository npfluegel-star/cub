# Compounding Project Memory (the partner that remembers) — Design

## The problem
cub is brilliant but **amnesiac per project**. It compounds generic, reviewer-side knowledge (principles,
calibration, dataset, crosschecks) but starts FRESH on everything project/domain-specific: the worker and
reviewer receive only the brief — never the project's architectural decisions, conventions, domain frameworks,
past solutions, recorded risks, or the user's prior corrections. Every run re-meets the work project / the personal
project as a stranger and re-derives the same context. This is the biggest unclaimed alpha.

## The bet
A **project-scoped knowledge layer** that cub accumulates and **injects into every worker + reviewer run**, so
work compounds: the 50th task on a project is far better than the 1st, and it amplifies every other capability
(a memory-equipped worker/reviewer is better at everything). Turns a sharp stranger into a partner who's been on
the project for months. Built BY cub through its own worker→reviewer→critic loop.

## The four moves
1. **Store** — project-scoped, typed memory notes. `memory_notes(id, project, kind, title, content, source,
   status, used_count, created_at)`, `kind` ∈ {decision, convention, framework, solution, risk, correction},
   keyed by `project` = the target repo path (the same cwd-keyed scheme `session_state` already uses). The two
   projects keep separate memory by construction.
2. **Capture — high-signal, curated (NOT noisy auto-capture of everything):**
   - explicit: `cub memory-add` + `/cub-remember <note>` (the model classifies kind+title).
   - **corrections bridge:** when a human correction is distilled in `/cub-learn`, or a `critic_right` crosscheck
     is adjudicated, ALSO record a durable *project* memory note (`--kind correction`) capturing the lesson —
     alongside the existing generic principle. (Corrections are the highest-signal project knowledge.)
   - **end-of-task curated extraction:** on a `passed` job the orchestrator records ≤3 genuinely-reusable notes
     (a decision made, a convention established, a solution approach) — deduped, capped; not a transcript.
3. **Retrieve — ranked + CAPPED (protect context):** `cub memory-list --project <p> [--kind k] [--query "<goal>"]
   [--limit N]` → active notes for the project, ranked by keyword-overlap(query vs title+content) then recency,
   top N (default 15). Deterministic, pure-local. Semantic retrieval is a later upgrade.
4. **Inject — the payoff:** the orchestrator fetches the ranked memory for the run's target and passes a
   `PROJECT MEMORY` block to BOTH the **worker** (step 2b — which FOLLOWS recorded decisions/conventions, reuses
   known solutions, avoids recorded risks) and the **reviewer** (step 2g — which ENFORCES them: a diff violating
   a recorded project decision is not done, and cites the note). cub-do/cub-intake also surface it at brief time.

## Curation / hygiene
Dedup on add (skip if an active note with the same project+kind+title exists). `cub memory-retire --id` to drop
stale/wrong notes. `used_count` salience bump when a note is injected/applied (informs future ranking). Status
active/retired mirrors the principles pattern. Injection is always capped → memory can't bloat context.

## Measure the compounding
Add `memory_count` (active notes) to `_compute_snapshot_metrics` + the snapshot + `cub trend` (memory_count ↑ =
good). So the self-improvement trend SHOWS memory compounding over time — closing the loop with the capstone.

## Reuse
`session_state`/`session_decision` project(cwd)-keyed scoping; `overseer/rubric.py` `is_duplicate` + the
principle `status` active/retired pattern; the orchestrator worker(2b)/reviewer(2g) dispatch + brief
construction; the `/cub-learn` feedback→principle loop + crosscheck `critic_right` adjudication (the corrections
bridge hooks both); `_compute_snapshot_metrics` (the compounding metric).

## Integrity / scoping
- Memory is **strictly project-scoped** (the work project's notes never reach the personal project and vice versa) —
  keyed by target repo path. Tested.
- Pure-local deterministic store + ranking (no network). Injection bounded by `--limit`.
- High-signal capture (corrections + curated extraction + explicit) — avoid turning memory into a noisy
  transcript; dedup + retire keep it clean.

## Testing
- v13 memory_notes columns; add/list round-trip; dedup; kind filter; query ranking (a matching note outranks a
  newer non-matching one); limit cap; retire excludes; **project scoping** (A's notes never returned for B).
- CLI: memory-add invalid kind → rc=1; ranked list; `/cub-remember` command + 13-command manifest; coherence.
- Capture bridges + injection: structural/coherence (the skills call memory-add in the right places; the
  orchestrator injects PROJECT MEMORY into both dispatches; worker+reviewer agents consume/enforce it).
- memory_count in snapshot/trend.
- Live (M6): project-scoped ranked retrieval + injection wiring + trend showing memory_count rising.

## Out of scope (later)
Semantic/embedding retrieval (v1 is keyword+recency); cross-project knowledge transfer; auto-pruning by
salience; per-project scoping of the generic principles/calibration (a related but separate fix). The fine-tune
milestone.
