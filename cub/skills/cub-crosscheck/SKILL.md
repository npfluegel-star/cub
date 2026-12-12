---
name: cub-crosscheck
description: "Run an independent adversarial cross-check on an artifact by dispatching cub-reviewer and cub-critic separately (fresh context, no shared state), recording the pair via cub crosscheck-record, and surfacing any divergence to the human for investigation — never rubber-stamping. SUPERSEDED by the looped cub-verify-loop procedure."
---

# CUB Crosscheck (superseded — see cub-verify-loop)

> **This single-shot procedure is superseded.** The canonical verification procedure is now
> **`cub-verify-loop`** (`/cub-verify-loop`), which runs an ADAPTIVE loop of DISTINCT methods,
> accounts for their independence, and refuses to present Claude-on-Claude agreement as certified.
> Prefer it. This file is kept as a thin pointer and as documentation of the single-shot pair-check
> that the loop's `falsify` round builds on.

The single-shot crosscheck dispatches **cub-reviewer** and **cub-critic** separately, with fresh,
independent context (no shared state between them — the critic must never be shown the reviewer's
verdict before forming its own), records the verdict pair, and either reports convergence or surfaces
the exact point of divergence to the human.

## When to invoke

Use `/cub-verify-loop` instead. It begins with `cub verify-trigger`, which gates on exactly the
conditions this skill used to enumerate: a reviewer `confidence < 0.7`, a `/cub-review` grading of
`abstain`, or a `high_stakes` flag.

## The recorded pair (still used as the loop's `falsify` round)

When the loop's first method is `falsify`, it persists a critic objection. The legacy single-shot
record uses `cub crosscheck-record` to persist both verdicts in one row:

```
cub crosscheck-record \
  --id <id> \
  --task-context "<task_context>" \
  --artifact "<artifact>" \
  --reviewer-verdict <reviewer_verdict> \
  --critic-verdict <critic_verdict> \
  [--divergence-note "<brief note if they diverge>"]
```

No `--db` flag — `crosscheck-record` defaults to the GLOBAL review db (`$CUB_REVIEW_DB` / `~/.cub/review.db`). Crosscheck rows are judgment-table data that must not be stranded in per-project dbs.

## Convergence vs divergence

- If the verdicts **agree**, report convergence — but note that two Claude passes are not independent
  evidence; the loop's machine-anchored rounds are what establish genuine corroboration.
- If they **diverge** (the agents disagree), surface the specific disagreement to the human. Do **NOT
  rubber-stamp** either side and do not auto-resolve it; route it to the `/cub-review` adjudication path.

## Invariants

- **cub-reviewer** and **cub-critic** are always dispatched separately with fresh, independent context.
- `cub crosscheck-record` is always called, even on agreement.
- On divergence: surface to the human; never rubber-stamp or auto-resolve.
- This skill uses only real `cub` subcommands: `crosscheck-record`, `crosscheck-list`, `verify-trigger`,
  `crosscheck-round-record`, `crosscheck-rounds`. No phantom flags. The canonical loop is `cub-verify-loop`.
