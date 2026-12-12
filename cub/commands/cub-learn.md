---
description: Distill human feedback into principles and validate with synthetic probes (cub-reviewer-intelligence /cub-learn procedure)
argument-hint: [feedback_text_or_path] [db_path]
allowed-tools: Bash
---

# CUB Learn

Run the **`/cub-learn`** procedure from the **cub-reviewer-intelligence** skill.

## Inputs

Parse `$ARGUMENTS`:

- First token: `feedback_text` — either raw quoted feedback text or a path to a feedback file.
- Second token (optional): `db` — path to the CUB database (default: `cub.db` in the current directory).

If `$ARGUMENTS` is empty, ask the human for the feedback, job_id, and iteration number before proceeding.

## Procedure

Follow the `/cub-learn` procedure from the cub-reviewer-intelligence skill exactly:

**L1 — Record the feedback**

Generate a unique `feedback_id` (e.g. `fb-<timestamp>`). Then:

```
!cub feedback-add --db <db> --id <feedback_id> --job-id <job_id> --n <n> \
  --human-verdict <verdict> --note "<feedback_text>"
```

**L2 — Distill into candidate principles**

Read all undistilled feedback:

```
!cub feedback-list --db <db> --undistilled
```

Using session reasoning, extract 1–5 candidate principles. Check for duplicates:

```
!cub principles-list --db <db>
```

For each genuinely new principle, generate a unique `principle_id` and pick a `domain` from {`bad-guardrail`, `stop-gate`, `quality-tier`}:

```
!cub principle-add --db <db> --id <principle_id> --text "<principle_text>" \
  --domain <domain> --source-feedback-id <feedback_id>
```

Then mark the feedback as distilled:

```
!cub feedback-mark-distilled --db <db> --id <feedback_id>
```

**L3 — Probe cycle for each new principle**

For each added principle, generate 2 contrast probes (positive + negative) using session reasoning, autograde each by dispatching the **cub-reviewer** subagent, record results with:

```
!cub probe-add --db <db> --id <probe_id> --principle-id <principle_id> \
  --scenario "<scenario>" --candidate-answer "<diff_or_answer>" \
  --intended-verdict <pass|fail> --is-contrast 1 \
  --reviewer-verdict <verdict> --reviewer-confidence <confidence> \
  --status <surfaced|pending>
```

Set `--status surfaced` when the reviewer verdict DISAGREES with intended-verdict; use `--status pending` when they agree.

Update calibration with `cub clean-streak-bump` (on agreement) or `cub clean-streak-reset` (on disagreement), and `cub set-calibrated` (when clean streak >= 3).

**L4 — Report**

Report: principles added vs. deduplicated, probe results per principle, and calibrated status.

**INVARIANT:** Synthetic cub-reviewer autograding NEVER calls `cub gold-add`. Only explicit human judgment may create gold items.
