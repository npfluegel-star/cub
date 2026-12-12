---
description: Adversarial self-play — critic generates hard near-miss cases to fool the reviewer; fooled cases become surfaced probes + learn-loop feedback (blind spots found = reviewer needs principle updates)
argument-hint: --db <path> [--n <N>] [--principle <id>]
allowed-tools: Bash
---

# CUB Self-play

Runs one adversarial **generator↔discriminator** cycle:

1. **cub-critic (generate mode)** — given active principles + recent passing examples, generates N hard near-miss cases designed to fool the reviewer.
2. **cub-reviewer (per case)** — grades each case independently with fresh context.
3. **Fooled cases** (reviewer_verdict ≠ intended_verdict) → recorded as surfaced probes (`cub probe-add --status surfaced`) + feedback for `/cub-learn`.
4. **Report** — cases generated, blind spots found, probes recorded.

## Inputs

Parse `$ARGUMENTS` as:

- `--db <path>` (required) — path to the CUB database
- `--n <N>` (optional, default 5, max 20) — number of hard cases to generate
- `--principle <id>` (optional) — target a specific principle id

If `--db` is missing, ask the user: "Please provide --db <path>." before proceeding.

## Procedure

Invoke the **cub-selfplay** skill with the parsed inputs:

```
/cub-selfplay $ARGUMENTS
```

The skill handles:

1. **Load principles**: `cub principles-list --db <db>`
2. **Generate**: dispatch cub-critic in GENERATE mode → JSON array of `{scenario, candidate_answer, intended_verdict, target_principle, why_hard}` (N capped)
3. **Grade**: for each case, dispatch cub-reviewer independently (fresh context, no intended_verdict leak) → `{verdict, confidence}`
4. **Blind spots**: fooled = reviewer_verdict ≠ intended_verdict → `cub probe-add --status surfaced` + `cub feedback-add --note` for each
5. **Report**: cases generated, fooled count, probes recorded, next steps (`/cub-learn`, `/cub-review`)

## Output

A plain-text summary:

```
Self-play complete.
  Cases generated:      5
  Fooled (blind spots): 2
  Probes recorded:      2
  Feedback queued:      2
```

Followed by a list of fooled cases with probe ids, scenarios, and verdict mismatch details.
