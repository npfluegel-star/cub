# Critic Operationalization (Phase D) — Design

## Context
A live `/cub-crosscheck` run on four real research artifacts validated the adversarial check decisively: all
four diverged (reviewer pass, critic fail), and every critic objection was either **right** (a genuine metric
error in the required-return model — a Jensen's-inequality overstatement that reversed a sub-conclusion and
*strengthened* the central honest finding) or **productive** (the objection didn't hold, but adjudicating it
with data strengthened the caveats — e.g. a robustness check confirming an effect held). The user's
conclusion: the reviewer-only `/cub-do` loop is **too lenient** for integrity-first work; the critic is
essential and worth running by default. This phase operationalizes that — while keeping the critic under the
same calibration discipline as the reviewer (it must not become a new unquestioned oracle, nor cry wolf).

## Shared foundation — adjudication
Every divergence ends with the human adjudicating it **with evidence** (the philosophy: surface disagreement,
human decides with evidence). We record that adjudication on the `crosscheck` row:
- `outcome` ∈ {`critic_right` (objection held; the reviewer rubber-stamped a real error), `original_right`
  (critic wrong; the original held up), `productive` (objection didn't hold but forced a real improvement)}.
- optional `lesson` (the generalizable takeaway, e.g. "probability-weight outcome IRRs; don't annualize
  E[MOIC] — Jensen").
Migration adds `outcome TEXT`, `lesson TEXT` to `crosscheck`. `cub crosscheck-adjudicate --db --id --outcome
<...> [--lesson ...]`. `/cub-review` surfaces un-adjudicated divergences for the human to adjudicate.

## D-gate — critic as a default loop gate
For **high-stakes / quantitative** tasks (a `high_stakes` flag on the job/brief; cub-do/intake default it ON
for no-natural-check/research tasks — exactly where the reviewer is weakest), the orchestrator runs cub-critic
on the **done-candidate** artifact (when the reviewer would pass). If the critic returns `fail` (sustained
objection): record the crosscheck, feed the critic's objection back as revision instructions, and iterate
(bounded by max_iterations); if it still diverges at the budget → escalate/surface (don't silently pass). This
makes the critic a gate, not just a manual command — a lenient "pass" can't ship un-challenged. Bounded cost:
critic runs at the done-candidate, not every iteration.

## D-learn — critic teaches the reviewer
A `critic_right` adjudication is direct evidence the reviewer is miscalibrated (it rubber-stamped a real
error). `/cub-learn` gains a step that pulls `crosscheck` rows with `outcome=critic_right` (and their
`lesson`/objection) as feedback inputs, distills them into reviewer **principles** (validated with synthetic
probes, as today), so the reviewer itself stops rubber-stamping these failure modes (Jensen/probability-
weighting overstatement, undisclosed non-significant results, censoring asymmetry, cluster-robust SEs). Over
time the reviewer tightens and the critic catches less — the loop self-improves.

## D-metrics — critic calibration tracking
`cub metrics` gains a **critic panel**: total crosschecks, # diverged, and over *adjudicated* divergences the
outcome distribution + two rates — **critic precision** = `critic_right / adjudicated` (how often a fail was a
real reviewer error) and **critic value rate** = `(critic_right + productive) / adjudicated` (how often the
critic was worth running). Plus # pending adjudication. This is the critic's analogue of the reviewer agreement
% — it lets the user SEE if the critic stays valuable or drifts toward crying wolf, and recalibrate if value
rate falls.

## Reuse
`cub-critic` agent + `crosscheck` table + `crosscheck-record/list` (Phase B); the orchestrator loop + revision
-instruction iteration; `/cub-learn` feedback→principle→probe machinery + `feedback-add`/`principles`; the
`metrics` panel patterns + `_audit_rate`-style helpers; baseline-guard/high-stakes flag on the brief.

## Integrity / cautions
- Adjudication is **human** (evidence-based); the critic is never auto-trusted — `critic_right` requires the
  human to confirm the objection held. Only human adjudication feeds reviewer principles.
- The critic gate must be **bounded** (done-candidate only, max_iterations cap) to control cost.
- Track critic value-rate so a wolf-crying critic is visible and recalibratable — don't let "always fail"
  silently inflate iteration cost.

## Out of scope
Auto-adjudication (a third model deciding who's right — re-introduces the oracle problem). Auto-editing the
critic's own prompt from its value-rate (we surface; human recalibrates). Ops/cloud. The fine-tune milestone.
