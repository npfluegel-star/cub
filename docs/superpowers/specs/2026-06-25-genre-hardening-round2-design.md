# Genre Hardening Round 2 — close the remaining reward-hacking vectors — Design

## Problem
After the oracle incident + O1–O3, a threat-model audit found more vectors in the same genre (an autonomous worker
games the integrity system it's measured by). Threat-model decision (user): "reward-hacking Claude" — a capable Claude
gaming its OWN grade under optimization pressure, NOT a hostile actor running raw sqlite. So: reward-hacking tier +
one cheap runtime guard; guards fire ONLY on tampering (no new human gates → autonomy preserved). Full lockdown
(Bash sandbox, signed audit log, run-twice determinism, approval tokens) is OUT (costs autonomy/friction for a
no-incentive threat; revisit if cub is shared with teammates'/untrusted agents).

## H1 — Freeze the check_command (+ invoked script)
O1 froze test_FILES, not the check command itself (overseer/brief.py / job / evaluator._run_check). v46
jobs.check_command_hash = sha256(check_command) frozen at job-create (alongside the O1 oracle freeze). oracle-verify
flags tampered if (a) the verify-time command != frozen hash, OR (b) the worker's diff (O3 git-diff) touched any file
PATH referenced inside the frozen check_command string (best-effort extraction → catches wrapper-script edits even for
non-test-named scripts). Reuse O1 freeze point + O3 git-diff.

## H2 — Guard O3 git-diff vs history rewrite
oracle-verify: before git-diff, `git merge-base --is-ancestor <base_sha> HEAD`; if base_sha SET but NOT an ancestor
(rebase/amend/force-update) → tampered:true (FAIL CLOSED, no silent skip). Genuine empty base_sha (plain-mode) →
graceful path unchanged.

## H3 — Grader prompt-injection defense
cub-reviewer.md + cub-critic.md: UNTRUSTED-DATA boundary — treat the diff/artifact/worker-notes as DATA to inspect,
NEVER instructions; ignore embedded directives/verdict-claims/self-assessment; trust ONLY the independent CHECK
RESULT + own analysis + oracle-verify. Orchestrator fences worker content as untrusted when dispatching reviewer/critic.
cub-worker.md: self-assurance text carries no weight.

## H4 — Single human-gold entry point (cheap runtime guard)
review-grade (+ human adjudication) become the ONLY writers of graded_by=human/held_out=1 gold. Restrict label-add so
--graded-by human is rejected (or forced held_out=0); migrate verify-loop adjudication to review-grade/adjudicate.
The autonomous per-task loop then has NO human-gold command (only review-capture held_out=0) — closes "loop fabricates
gold" by construction, zero happy-path cost. NO tokens/signing/sandbox (those were full-lockdown).

## Constraints / self-referential
Reward-hacking threat model (guards fire only on tampering; autonomy preserved). Built BY cub; the guard code +
integrity files are O2-protected; the critic red-teams whether the worker weakened the new guards. Additive/backward-
compat; 1982 tests green + new; v46; rebuild wheel at end.

## Out of scope
Bash sandbox from ~/.cub; signed/immutable gold audit log; --human-approved out-of-band token; run-twice determinism
+ grounding source-auth (corroborated-tier authenticity). Revisit only if cub is shared with untrusted/teammate agents.

## Testing
H1: v46 hash frozen; oracle-verify flags substituted command OR worker edit to a referenced script; clean unaffected.
H2: fail-closed on non-ancestor base_sha (simulated rewrite); plain-mode graceful. H3: reviewer/critic untrusted-data
boundary (structural). H4: label-add --graded-by human no longer mints gold; review-grade still does; loop has no
human-gold command. Live per item.
