# Learning Loop — Operator Guide

This guide explains what the cub learning loop is, how to grade runs, what
changes at each threshold, and where every piece of data lives.

---

## What the learning loop does

Every time cub produces a gradeable verdict (pass / fail from the reviewer),
it is automatically captured into a private home-level database at
`~/.cub/review.db`. Nothing leaves your machine.

Grading a handful of those captures calibrates the reviewer, refits the routing
bandit (which decides how aggressively to challenge each run), and — once
enough gold labels exist — unlocks reward-model training. All of this is local
and ToS-clean: no external calls, no gate is weakened, no auto-promotion.

---

## How to grade

**Fast batch mode (recommended):** run the `/cub-review` slash command inside
Claude. It loads the highest-information-gain pending items and lets you rate
each with a single key: `p` (pass), `f` (fail), or `a` (abstain / skip).
Twenty items typically takes two or three minutes.

**Command-line mode:**

```bash
# See the next item to grade
cub review-next

# Submit a verdict (pass | fail | abstain)
cub review-grade <run-id> pass
cub review-grade <run-id> fail
```

Grade roughly 20 high-information-gain items to cover both thresholds below.

---

## What changes at each threshold

| Gold labels | What activates |
|---|---|
| 10 / 10 | Confidence calibrator turns on. The reviewer's ECE (Expected Calibration Error) drops as it adjusts its probability estimates to match real outcomes. |
| 20 / 20 | Reward-model training is **unlocked** — but it does not run automatically. You trigger it manually, and the result is only promoted after you evaluate and approve it. |
| ongoing | The routing bandit refits on its maintenance cadence (see below). It learns which kinds of runs deserve more scrutiny and which can pass faster. |

---

## Maintenance cadence

`cub maintain` runs the bandit refit and the calibration update. It is
intended to be called from the Stop hook (added automatically by `/cub-setup`)
so it runs after every Claude session without extra thought. You can also run
it manually at any time:

```bash
cub maintain
```

It prints a short summary: bandit weights, calibration delta, items pending
grading, and whether the reward-model threshold has been crossed.

---

## Where things live

| Path | Purpose |
|---|---|
| `~/.cub/review.db` | Learning database — gold labels, pending-audit queue, calibration state, bandit weights. Location printed by `cub review-db-path`. Override with `$CUB_REVIEW_DB`. |
| `.cub/state.db` (per project) | Operational database — run history, briefings, worktree state. One file per project working directory. |
| `~/.cub/activity.db` | Watcher database — timestamped activity events fed by `cub activity-add`. Used by the `patterns` command to learn workflow habits. |

Print the review db path at any time:

```bash
cub review-db-path
```

Inspect recent activity:

```bash
cub activity-list
cub patterns
```

---

## Guardrails

These rules are hard-coded and cannot be changed by configuration:

- **Self-grades are never gold.** The reviewer's own pass/fail verdict goes
  into `pending_audit`, not the gold set. Only your explicit `/cub-review` or
  `cub review-grade` verdict creates a gold label.
- **Thresholds are never auto-lowered.** The 20-label and 0.85-accuracy bars
  for reward-model training do not shrink regardless of how many runs have
  been captured.
- **Reward model never auto-promotes.** After training it must pass a held-out
  evaluation and you must explicitly promote it before it affects any scoring.
- **No network calls.** The learning loop is entirely local — review.db,
  activity.db, and model weights all stay on disk.

---

*See also: [INSTALL.md](../INSTALL.md) for setup, [COWORK-QUICKSTART.md](COWORK-QUICKSTART.md) for day-to-day workflow.*
