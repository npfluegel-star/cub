# Reviewer Intelligence — Design (v1)

## Context / problem

C-U-B's loop converges, resumes, and escalates (first live run proved it). The weakest, fuzziest
link is the **evaluator** (the reviewer): it decides pass/fail, when a job is "done", and what
counts as good. Those judgments are subjective and under-specified ("when do you stop?", "good vs
great vs excellent?"). The user wants the reviewer to **get better over time from their feedback**,
without (a) needing to give feedback forever — the end goal is *zero* feedback — and (b) being
bottlenecked by sparse feedback (~10–20 comments/day, tapering).

### Reframe (settled in brainstorming)
- This is **not model training**. The evaluator is a Claude call (prompt + rubric + examples).
  "Better" = **calibration + curation + amplification** of those inputs. Fine-tuning a reward
  model is a distant, optional last resort.
- The reviewer has **three jobs**, which are just **domains of the same substrate**, not separate
  systems: `bad-guardrail` (catch actively bad), `stop-gate` (satisfactory / when to stop),
  `quality-tier` (good/great/excellent). Build the shared substrate once; the three are tags.
- **Don't build an open-ended quality maximizer** (infinite-polish trap). The **brief declares the
  bar**; the reviewer *detects* the bar. "Excellent" is a higher per-task bar or the human's final
  call — never a score the loop optimizes forever.
- Sparse feedback is handled by: **active learning** (the reviewer asks only on low-confidence
  cases), **synthetic amplification** (one comment → many principles), and **a metric** so you know
  when you've plateaued and can stop.

## Architecture: one substrate, three feeds, one number

**v1 scope = components 1–5 + amplification.** Deferred (⏳): exemplar retrieval (RAG),
automatic prompt optimization (DSPy-style, which the gold set later unlocks), a convergence /
diminishing-returns stop detector, the dashboard UI, and reward-model fine-tuning.

### 1. Verdict enrichment (evaluator)
`evaluator.evaluate(...)` additionally returns a self-reported **`confidence`** (0–1) and the list
of **applied principle ids**. `needs_review = confidence < CONFIDENCE_THRESHOLD` (default 0.6,
configurable). The objective-check gate is unchanged (a failing check is still an immediate `fail`
with no model call and `confidence = 1.0`). The evaluator loads the **active principles** from the
rubric store and injects them into its prompt under a "LEARNED PRINCIPLES" section, grouped by
domain.

### 2. Rubric store ("the constitution")
A persisted, versioned list of distilled **principles** the evaluator applies. Each principle:
`id, text, domain (bad-guardrail|stop-gate|quality-tier), source_feedback_id, is_synthetic,
status (active|retired), created_at`. A periodic LLM-assisted **compaction** dedupes/merges/retires
principles so the rubric stays sharp and small. The rubric is human-readable and hand-editable.

### 3. Review queue + feedback capture — `overseer review`
Lists finished/escalated jobs and their iteration verdicts, with `needs_review` (low-confidence /
escalated) items **pinned to the top**, then unreviewed items. For a selected item the human gives:
- **Default (low friction):** agree / override (the true verdict was pass|fail) + an optional
  freeform **why-note**.
- **Optional (`--structured`):** scores against named rubric dimensions (correctness, completeness,
  spec-fit, style…) when they want to invest more.
Each review writes a **feedback** record.

### 4. Feedback → principle distillation (`overseer learn`, or auto after review)
An LLM step turns a feedback record (override + note, or structured scores) into a crisp **candidate
principle** tagged with its domain, dedupe/merge-checked against active principles, then inserted
into the rubric store. The same human verdict also creates a **gold item** (see 5).

### 5. Gold set + agreement metric — `overseer eval-reviewer`
Every **human** verdict becomes a `gold_item` (`context/artifact snapshot → human_verdict`).
`overseer eval-reviewer` re-runs the *current* reviewer over the gold set and reports **agreement %**
overall and per domain. This is the "is it getting better?" number and the "can I stop giving
feedback?" signal. **Gold items are human-labeled only** — synthetic data never enters them, or the
metric would measure the reviewer against its own inventions.

### 6. Synthetic amplification — `overseer amplify` (auto on capture, opt-out-able)
From a captured principle/feedback, an LLM generates N **variation + edge-case principles** (and,
later, better/worse example pairs) tagged `is_synthetic=1`, deduped into the rubric. This multiplies
one human data point into many *learning* signals. **Synthetic items feed principles/examples only —
never gold_items** (measurement stays honest).

## Data model (Store additions — SQLite, behind the existing `Store`)
- `iterations`: add `confidence REAL`, `needs_review INTEGER`, `applied_principles TEXT` (json ids).
- New `principles`: `id, text, domain, source_feedback_id, is_synthetic, status, created_at`.
- New `feedback`: `id, job_id, n, human_verdict, note, structured_scores TEXT (json|null),
  created_at`.
- New `gold_items`: `id, context TEXT, artifact TEXT, human_verdict, source_feedback_id, created_at`
  (human-only).
(Exemplar table / retrieval is deferred; amplification v1 emits principles, not a retrieval bank.)

## Data flow
run → evaluator loads active principles, emits verdict + confidence → iteration stored
(+confidence, needs_review, applied_principles) → job lands in `overseer review` (uncertain pinned)
→ human gives feedback (override+note default / structured optional) → distillation grows the rubric
(+ amplification adds synthetic principles) + a human gold_item is added → next runs use the smarter
rubric → `overseer eval-reviewer` shows agreement climbing → feedback tapers as agreement plateaus.

## The three jobs as domains
`bad-guardrail` populates first (objective overrides on "this was actually bad" — highest agreement,
proves the substrate). `stop-gate` next (satisfactory/done — the biggest pain). `quality-tier` last
(via the optional structured scores; only with a per-task bar). Same substrate, three tags; no
separate machinery.

## Error handling
- Evaluator confidence parsing reuses the existing defensive degrade path: unparseable/empty review
  → `fail` with `confidence = 0.0` and `needs_review = True` (so it surfaces for human review rather
  than silently passing).
- Distillation/amplification LLM steps that return garbage are dropped (no principle inserted) and
  logged; they never corrupt the rubric or gold set.
- Rubric compaction is non-destructive: it retires (status flips), never hard-deletes, so a bad
  merge is recoverable.

## Testing
All unit tests stay **offline** via the injected fake `ClaudeBackend` (distillation, amplification,
and gold-set scoring all route through `run_oneshot`). Test: confidence/needs_review thresholding;
feedback→principle insertion + dedupe; gold_item creation from human verdicts only (synthetic
excluded); `eval-reviewer` agreement computation on a fixed fake-graded gold set; amplification
produces synthetic principles but zero gold_items. Live verification: feed real overrides, watch
agreement % climb across an `eval-reviewer` run.

## Relationship to the roadmap
This "Reviewer Intelligence" track is **parallel to Phase 1 (durability spine)**; the `overseer
review` queue is the **same surface** as Phase 1's job-board dashboard (build once, share). Sequencing
of this vs Phase 1 is an open decision for the user.

## Deferred (post-v1)
Exemplar retrieval (RAG over past judgments) · automatic prompt optimization against the gold set
(②) · convergence/diminishing-returns stop detector (job `stop-gate` upgrade) · dashboard UI ·
reward-model fine-tuning (③).

## v2 preview — Practice-Problem Generator (scoped 2026-06-18; full spec at build time)

An upgrade of v1's amplification: v1 turns one comment into many *principles*; v2 turns one comment
into many *graded probes* that pin down a principle's boundary (active learning + contrast sets).
Captured here so the v1 build stays forward-compatible; the detailed v2 spec is written when we reach
it, informed by what v1 teaches.

- **Probes:** each feedback spawns a **bounded K** (scenario + candidate-answer) pairs, including
  **contrast pairs** — cases where the principle SHOULD fire and cases where it must NOT — so the
  reviewer learns the precise boundary, not an overbroad rule.
- **Tiered generation:** synthesized scenario+answer pairs for the cheap, frequent bulk; **occasional
  full worker re-runs** as a reality check against synthetic drift.
- **Anti-exponential governors:** (1) bounded fan-out per feedback; (2) **active surfacing** — the
  reviewer auto-grades every probe, only low-confidence / self-contradictory ones surface to the
  human; (3) **self-limiting** — track agreement *per principle* and stop probing one once it's
  reliably nailed (probing concentrates on weak spots and tapers as they're fixed); (4) a daily
  human-review **budget**, surfaced top-N by information gain.
- **Overwhelm control:** the human views a **per-principle calibration view** (green/red) and drills
  only into red — never raw probes. Shared surface with the Phase 1 dashboard.
- **Integrity:** human-graded probes may enter the gold set; measurement uses a **held-out
  human-labeled** gold set; synthetic data never enters the measurement gold set; the occasional real
  runs guard against synthetic drift / the reviewer gaming synthetic patterns.
- **Forward-compatibility:** v1's `amplify` generalizes to the v2 probe generator; v1's gold-set /
  agreement metric extends from per-domain to per-principle.

**Build sequence:** RI v1 → RI v2 (synthesized core) → Phase 1 durability → RI v2 real-run tier.
