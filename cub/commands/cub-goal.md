---
description: Frame a full cub PROGRAM toward an objective and output the exact /goal condition that drives it to completion under Claude's persistence loop. Sets cub session state, frames the program, then resumes-drives it. The /goal evaluator matches on the COMPLETE or NEEDS-YOU marker printed by cub-program-orchestrator.
argument-hint: "<objective>" [--kind research|coding|cowork] [--target <repo>]
allowed-tools: Bash
---

# CUB Goal

Frame a cub PROGRAM toward an objective and bridge it to the `/goal` persistence loop via MARKERS.

## Inputs

Parse `$ARGUMENTS` as:

1. `objective` — the goal/objective/question (required)
2. `--kind research|coding|cowork` — (optional) program kind; see Kind routing below
3. `--target <repo>` — (optional) path to target repository; defaults to `$PWD`

## Procedure

Invoke the **cub-goal** skill with the parsed inputs above.
