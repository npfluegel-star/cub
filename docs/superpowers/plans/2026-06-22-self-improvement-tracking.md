# Self-Improvement Tracking (Capstone) — Implementation Plan

> Built BY cub: each task implemented by `cub-worker`, judged by `cub-reviewer`, gated by `cub-critic`
> (direct-edit on the main checkout, not a worktree — editable-install bootstrapping). Spec:
> docs/superpowers/specs/2026-06-22-self-improvement-tracking-design.md.

**Goal:** Make CUB's self-improvement measurable — snapshot the key signals over time and show the trend.

## Global constraints
- Pure-local; null-safe; deterministic except the snapshot timestamp. Owns migration v10.
- `snapshot` must reflect EXACTLY what `metrics` reports → one shared computation helper (no drift).
- Additive/backward-compat; existing 275 tests stay green. No phantom flags (coherence guard). Commit + push per task.
- Reuse: the existing `cub metrics` math (refactored into the helper); `_audit_rate`; store reads; `_MIGRATIONS`; `_p(json)`.

---

### T1 — Store v10 + shared metric helper  [overseer/store.py, overseer/cli.py; tests/test_cli_metrics.py, tests/test_cli_snapshot.py]
- `_MIGRATIONS[10]`: `CREATE TABLE IF NOT EXISTS metric_snapshots (id TEXT PRIMARY KEY, created_at REAL,
  agreement REAL, n_gold INTEGER, audit_rate REAL, critic_precision REAL, critic_value_rate REAL,
  principles_count INTEGER, jobs_passed INTEGER, jobs_total INTEGER, median_iters_to_done REAL)`.
- `store.add_snapshot(id, **signals)` (stamp created_at) + `store.list_snapshots(limit=None)` (ordered by created_at ASC).
- **Refactor:** extract the scalar computation currently inside the `metrics` handler into a module-level
  `_compute_snapshot_metrics(store) -> dict` returning exactly those 10 signal keys (agreement, n_gold,
  audit_rate, critic_precision, critic_value_rate, principles_count, jobs_passed, jobs_total,
  median_iters_to_done). Have the `metrics` handler call it for those values (so metrics + snapshot share one
  source). Pure refactor — the existing metrics tests must stay green.
- Tests: v10 columns present; add/list_snapshots round-trip; `_compute_snapshot_metrics(store)` returns the 10
  keys with values matching what `cub metrics --json` reports for the same seeded store.

### T2 — `cub snapshot` + `cub trend` + `/cub-improve`  [overseer/cli.py; cub/commands/ + plugin.json; tests/test_cli_snapshot.py]
- `cub snapshot --db` → compute via `_compute_snapshot_metrics(store)`, generate a UUID, `store.add_snapshot(...)`,
  `_p(the row)`.
- `cub trend --db [--last N] [--json]` → `store.list_snapshots(limit=N)`; for each signal compute first→latest
  delta + a `improving` bool keyed to the right direction (agreement↑, audit_rate↓, critic_value_rate↑,
  critic_precision↑, principles_count↑, jobs_passed-rate↑, median_iters_to_done↓). A signal with <2 non-null
  points → delta null + "n/a". json object + readable "Self-improvement trend" text (n snapshots, span,
  per-signal delta + ✓/✗). Pure-local, null-safe.
- `/cub-improve` command (`cub/commands/cub-improve.md`): body runs `!cub snapshot --db <db>` then `!cub trend
  --db <db>` and reports whether CUB is improving. Register in plugin.json (11 commands; bump count tests strictly).
- Tests: snapshot inserts current values; trend deltas + direction on seeded improving/declining/flat/<2-point
  cases; command file + manifest count.

### T3 — Live verification  [append cub/VERIFICATION.md]
- Seed/drive two snapshots with improving values (agreement up, audit_rate down, principles up, iters-to-done
  down) → `cub trend` shows the correct ✓ directions; a flat/declining signal shows ✗/n/a. Record.

---

## Verification (end-to-end)
Offline: `.venv/bin/python -m pytest -q` green — v10 + round-trip; `_compute_snapshot_metrics` matches metrics
(refactor safe); trend deltas/direction/null-safety; command + count. Live: T3 — two improving snapshots →
trend reports CUB improving. NET: CUB can now SHOW whether it's getting more autonomous + trustworthy over
time — the honest close of the whole self-improvement loop.
