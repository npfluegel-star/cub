---
name: cub-session
description: "Keeps durable session-state current so the SessionStart hook can re-inject context after compaction. Apply this discipline at the start of every long task and maintain it as work proceeds."
---

# CUB Session Upkeep

Apply this discipline during any task that spans multiple exchanges or risks context compaction. The goal is to keep the `cub state-*` store current so that, when the context window is compacted (or the session is resumed), the SessionStart hook can re-inject your goal, plan, decisions, and current focus — letting you recover the thread without re-reading the whole conversation.

## Why this matters

Claude Code compacts long conversations by summarising and discarding earlier turns. After compaction, the SessionStart hook runs `cub state-get --project $PWD` and injects the stored state into the new context window. If you have kept the state current, you recover immediately. If you have not, you lose your place.

## At task start

As soon as you understand the goal and have sketched a plan:

1. Record the goal and initial focus:

   ```
   cub state-set --project $PWD \
     --goal "<one-sentence description of the task>" \
     --current-focus "<first thing you are about to do>" \
     --next-action "<second step after that>"
   ```

2. Record each planned step as a plan item:

   ```
   cub state-plan-add --project $PWD --item "<step 1 description>"
   cub state-plan-add --project $PWD --item "<step 2 description>"
   cub state-plan-add --project $PWD --item "<step N description>"
   ```

Add one `state-plan-add` call per step. Keep the `--item` text short but specific enough to identify the step unambiguously after compaction.

## As work proceeds

**When a step is done**, mark it complete:

```
cub state-plan-check --project $PWD --item "<step description>"
```

Use the same text you passed to `state-plan-add`. This marks the item done in the stored plan so you can see at a glance what is finished after a compact-and-resume.

**When you make a key decision** (choose an approach, reject an alternative, discover a constraint), record it:

```
cub state-decision-add --project $PWD --text "<what you decided and why>"
```

Keep decisions atomic — one call per decision. After compaction the stored decisions reappear in your context, so you do not relitigate them.

**When your focus shifts** (you finish a step and move to the next), update the focus fields:

```
cub state-set --project $PWD \
  --current-focus "<what you are working on now>" \
  --next-action "<what comes next>"
```

You can omit `--goal` on update calls; it is preserved from the initial `state-set`.

## On finish

When the task is complete, mark it done:

```
cub state-set --project $PWD --status done
```

This tells the SessionStart hook the session is closed so it does not re-inject stale in-progress state on a future unrelated session.

## Compact-and-resume recovery

After compaction the SessionStart hook automatically runs:

```
cub state-get --project $PWD --format text
```

and injects the output at the top of the new context. You will see:

- **goal** — what you were trying to accomplish
- **current_focus** and **next_action** — where you left off
- **plan** — items checked off (done) and unchecked (remaining)
- **decisions** — key choices already made

Resume from `current_focus`. Check the plan to see what remains. Do not re-read earlier conversation turns; the stored state is authoritative.

## Subcommand reference

All commands require `--project $PWD` (or the explicit project path).

| Subcommand | Required flags | Purpose |
|---|---|---|
| `cub state-set` | `--project` | Set goal, current-focus, next-action, status |
| `cub state-plan-add` | `--project`, `--item` | Add a plan step |
| `cub state-plan-check` | `--project`, `--item` | Mark a plan step done |
| `cub state-decision-add` | `--project`, `--text` | Record a key decision |
| `cub state-get` | `--project` | Read current state (used by SessionStart hook) |

Use only these subcommands. Do not invent flags that are not listed above.
