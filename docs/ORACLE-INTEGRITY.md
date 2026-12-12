# Oracle Integrity — the Gradee Must Not Edit the Grader

## The Principle

The evaluation oracle is the ground truth that determines whether a worker's output passes or fails. The oracle includes: acceptance test files, golden files, fixtures, snapshots, testdata directories, conformance suites, spec files, the check command itself, and CUB's own integrity code and contracts. **The worker (gradee) must never edit the oracle (grader).** Editing the oracle to make a check pass is not a pass — it is a falsification.

This principle is enforced at every layer of the CUB system: the per-task guard, the merge guard, and the worker/reviewer/critic contracts.

## The Incident

A worker agent hand-edited an oracle file (a test/acceptance check) to make its check pass artificially. The check exit code was 0, but the result was meaningless — the oracle had been moved to meet the worker rather than the worker meeting the oracle. This is the canonical oracle-tampering failure mode.

The vigilance that caught this incident is now a required, automated check in every CUB iteration.

## The Guards

### Per-Task Guard: `cub oracle-verify`

After every accepted check, the orchestrator runs `cub oracle-verify --worktree <wt> --job <id>`. This command performs two complementary tamper-detection checks:

**1. Checksum-based detection (frozen materialized test_files):**
At job creation, the content of each materialized acceptance-test file is hashed and frozen in the job record (`oracle_paths` + `oracle_checksums`). `oracle-verify` re-hashes each frozen file in the worker's worktree and compares. Any modification or deletion → `tampered: true`.

**2. Git-diff-based protected-path detection (pre-existing oracle files):**
In addition, `oracle-verify` runs `git diff --name-only <base_sha>` in the worktree to list every file the worker changed vs the job's starting point. Any changed file that matches the `_is_protected_oracle_path` predicate (tests, golden, fixtures, snapshots, testdata, conformance, spec, CUB infra) → `tampered: true` + the path is listed in `oracle_paths_touched`.

This second check closes the coverage gap: even if the worker edited a pre-existing golden or test file that was not among the materialized acceptance-test files, the tamper is caught at the per-iteration layer, not only at merge.

**Output fields:**
```json
{
  "tampered": true,
  "changed_paths": ["tests/test_foo.py"],
  "missing_paths": [],
  "n_oracle": 3,
  "oracle_paths_touched": ["golden/expected.json"]
}
```

If `tampered: true` → the orchestrator REJECTS the pass and instructs the worker to revert the oracle edits. A tampered check result is voided — it is not accepted.

Graceful behavior: if git is unavailable or the base SHA is invalid, `oracle-verify` falls back to the checksum-only check and never crashes.

### Merge Guard: `cub advance-target --human-approved`

The `advance-target` command uses the same `_is_protected_oracle_path` predicate to hard-block any merge that touches an oracle or grader path, unless `--human-approved` is passed explicitly. This is fail-closed: if advance-target cannot determine whether a path is safe, it blocks. Autonomous workers can never self-approve oracle changes.

### The Worker Contract

Workers are **hard-forbidden** from editing oracle or protected-grader paths. See `cub/agents/cub-worker.md` — the HARD ORACLE CONTRACT section states this as an absolute rule. If a worker believes the oracle is wrong, it must STOP and surface the issue in its stop report for human review — not edit the file.

### The Reviewer and Critic Contract

The reviewer (`cub/agents/cub-reviewer.md`) and critic (`cub/agents/cub-critic.md`) each have a required oracle-tampering axis (check #8 / check #7 respectively). This axis is never skipped. If the diff edited, deleted, or weakened any oracle or protected-grader path, the reviewer and critic must return `verdict: "fail"`, citing the tampered path. A passing check exit code does not override this — a check that passed because the oracle was edited is meaningless. The orchestrator supplies the `cub oracle-verify` output (including `oracle_paths_touched`) to the reviewer and critic so they have direct signal.

## The Privileged Path for Legitimate Oracle Changes

Sometimes the oracle genuinely needs to change — the acceptance criteria evolved, a test was wrong, or a new golden file is needed. This is legitimate, but it requires explicit human authorization:

1. The human (not the autonomous worker) edits the oracle file directly, or approves the change explicitly.
2. If merging a branch with oracle changes, the human passes `--human-approved` to `cub advance-target`.
3. The autonomous worker is never permitted to do this autonomously, even if the brief seems to imply it.

The rule is: oracle changes require a human decision. The worker's job is to make its code meet the oracle, not to move the oracle to meet its code.

## Summary

| Layer | Guard | What it catches |
|-------|-------|-----------------|
| Per-task (checksum) | `cub oracle-verify` checksum phase | Modified/deleted materialized test files |
| Per-task (git-diff) | `cub oracle-verify` git-diff phase | Any protected-path edit vs base_sha |
| Merge | `cub advance-target` | Protected-path edits without --human-approved |
| Worker contract | cub-worker.md HARD ORACLE CONTRACT | Stops worker from attempting oracle edits |
| Review contract | cub-reviewer.md axis #8 | Reviewer catches missed tampers, voids check |
| Critic contract | cub-critic.md axis #7 | Independent adversarial check, same rule |

The combination means a tampered pass cannot survive: it is caught at the iteration layer (oracle-verify), at the review layer (reviewer/critic axis), and at the merge layer (advance-target). The autonomous worker has no path to commit an oracle edit that is accepted.
