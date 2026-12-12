---
description: Frame a FIELD or high-level question into a concrete research PROGRAM (sub-questions DAG + program_state), materializing all jobs with task_type=research ready for the program-orchestrator to drive
argument-hint: <field-or-question> [--target <repo>]
allowed-tools: Bash
---

# CUB Research Framer

Frame a FIELD or high-level question into a concrete research PROGRAM by decomposing it into 3–8 sub-questions, creating a program record, seeding open_questions, ordering the sub-questions topologically, constructing a brief for each (with `task_type=research` and `--program-id`), and materializing all jobs ready for the program-orchestrator.

## Inputs

Parse `$ARGUMENTS` as:

1. `field_or_question` — the FIELD or high-level question to decompose (quoted string or path to a file)
2. `--target <repo>` — (optional) path to the target repository root; defaults to `$PWD`

Additional required inputs (prompt the user if not supplied):
- `db` — path to the CUB database (default: `cub.db` in the current directory)
- `program_id` — short slug for the program (default: `research-<YYYY-MM-DD>` using today's date)
- `batch_id` — short batch identifier (default: `frame-<YYYY-MM-DD>` using today's date)
- `depth` — `exploratory` or `deep` (default: `exploratory`)
- `available_sources` — comma-separated list of connector names available for grounding (default: none)

## Procedure

Invoke the **cub-research-framer** skill with the parsed inputs above.

Follow the cub-research-framer skill procedure exactly:
1. Decompose the field or question into 3–8 concrete sub-questions with `task_type=research`, expected evidence, and soft `depends_on` links.
2. Create the program via `cub program-create` and seed `open_questions` via `cub program-update --add-open-question`.
3. Order the sub-questions topologically via `cub order-tasks`.
4. For each sub-question in order: fetch project memory, synthesize an acceptance check (with ≥1 deep-verification check, baseline-guarded), write the brief, and create the job via `cub job-create --program-id <program_id> --deps '<deps>'`.
5. Print the framed program summary: `program_id`, `batch_id`, sub-question table, seeded `open_questions`, and `expansion_criteria`.

The framer FRAMES and materializes only — it does NOT drive execution. Hand off the `program_id` to the program-orchestrator (PM5) when ready to run.

Report: total sub-questions framed, program_id, batch_id, open_questions seeded.
