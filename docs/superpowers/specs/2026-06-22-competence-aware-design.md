# Competence-Aware Workflows — Design (handling above-your-paygrade work)

## The problem
Everything CUB has shipped assumes the human grader is a reliable **oracle** — `human_label` is treated as
ground truth, and the agreement % is exact-match of reviewer vs human (cli.py score-tally). For genuinely hard
work (research above the user's expertise) this breaks: the user can detect *gross breakage* but cannot certify
*subtle correctness*; their real workflow is "feed heavy critique and see what Claude surfaces." The passive
self-grading we shipped makes it worse — it would treat a "looks fine, I guess" as a confident gold label and
**shrink oversight on exactly the work the user can least vouch for.**

Confirmed gaps (codebase exploration): (1) no competence/confidence/abstain on human grades — `human_label` is a
bare verdict; the `quality` column exists but is unused; (2) no independent re-derivation or adversarial second
opinion — a single `cub-reviewer` pass, probes autograded by the same reviewer; (3) the agreement metric assumes
human = oracle.

## The principle
Stop trying to certify **correctness** (you can't) and instead manage **verifiability and risk**:
1. **Push the burden of proof onto the work, not your head** — require checks you or a machine can evaluate
   without the expertise (tests, reconciliations, sanity invariants, independent recomputation, citable sources).
2. **Make Claude check Claude adversarially; surface DISAGREEMENT, not conclusions** — independent reviewer +
   re-derivation; when they diverge, that's a flag the user can act on without understanding the method.
3. **Be honest about what you can't vouch for — and force the system to be honest too** — "I can't tell" must
   never count as agreement; it stays unverified, never becomes gold, never shrinks oversight.
4. **Calibrate where you can, bound trust where you can't** — prove the reviewer out on the slice with a real
   ground truth; handle the rest with cross-checks + explicit "unverified" labels, not false confidence.

The one-liner: for hard work the unit of human judgment isn't "is this right" — it's "is this checkable, do
independent attempts agree, and where does it matter if it's wrong."

## Three phases (each independently shippable; build A → B → C)

### A — Competence-aware grading (safety fix; first)
Human grades gain `human_competence` (`backed`|`unsure`|`abstain`) + `human_confidence`. **Integrity (extended):**
only `graded_by=human` AND `human_competence="backed"` (non-synthetic, non-empty) → `held_out=1`/gold. `unsure`/
`abstain` are forced `held_out=0`: never gold, never enter the agreement %, never shrink the audit rate.
`/cub-review` asks competence on every human grade; `cub metrics` shows competence counts and labels agreement
"on backed gold only." This fixes the live flaw and makes the calibration honest. Abstained items become
candidates for Phase B.

### B — Independent cross-check (surface disagreement; the user's actual workflow)
A new adversarial `cub-critic` subagent (red-team: falsify the result / strongest objection) plus an optional
independent **re-derivation** (a fresh `cub-worker` re-solves from scratch). `/cub-crosscheck` dispatches the
reviewer and critic independently, records the pair (`cub crosscheck-record`, new `crosscheck` table), and when
they **diverge** surfaces the disagreement + each rationale to the human — instead of asking the human to certify.
Triggered on abstained/unsure audits, low reviewer confidence, or a high-stakes flag.

### C — Verifiability-first checks (push burden onto the work; most ambitious)
For research / no-check tasks, cub-do/cub-intake **synthesize evidence checks** (recompute-and-compare,
range/sanity invariants, source-presence) as real `check_command`s instead of falling through to reviewer-only,
baseline-guarded as usual. cub-reviewer gains an **evidence axis** (is the required evidence present + do the
checks pass). Trust comes from artifacts the machine verifies, not the user's vouching.

## Reuse
Integrity rule (cli.py:857-862); score-tally (unchanged — still exact-match, now on backed gold); baseline-guard
(cli.py:419, intake.py:73); cub-reviewer.md contract (template for cub-critic); `_MIGRATIONS` runner; probe/gold
infra; metrics `_audit_rate` helper; coherence guard.

## Integrity invariant (hard, tested end-to-end)
Only `graded_by=human` AND `human_competence="backed"` (non-synthetic, non-empty label) may be `held_out=1` and
enter the gold/agreement computation. `unsure`/`abstain` and synthetic sources are forced `held_out=0`. A grade
the user does not back can never inflate the metric that polices the reviewer.

## Out of scope
Auto-correcting the reviewer from drift/disagreement (we surface to the human). A non-Claude fine-tuned reward
model (still the deferred/gated milestone — this is the data + honesty engine that feeds it). Ops/cloud.
