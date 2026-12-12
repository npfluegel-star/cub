---
name: cub-verify-loop
description: "Diversified, looped, independence-accounted verification. On the verify-trigger conditions (human graded abstain, high_stakes, or reviewer_confidence < 0.7), run up to a round budget of DISTINCT-method crosscheck rounds — falsify (critic), sensitivity-sweep / independent-rederivation / real-data (machine-anchored) — recording each via cub crosscheck-round-record; stop adaptively on a hard falsification or a machine-anchored confirmation; then route divergence to /cub-review adjudication (provenance=adjudicated) or convergence to provenance=corroborated (NOT certified). Never present Claude-only agreement as certified."
---

# CUB Verify Loop

The canonical verification procedure. **Supersedes** the single-shot `cub-crosscheck`: instead of one reviewer/critic pair, it runs a short, ADAPTIVE loop of DISTINCT verification methods, accounts for their independence, and refuses to dress Claude-on-Claude agreement up as certified truth.

It exists because two Claude passes that agree are not independent evidence — only a method that touches the world outside Claude (a numeric sweep, an independent re-derivation, real recorded data) is *machine-anchored* and counts as genuine corroboration.

## Required inputs

- `db` — path to the CUB database.
- `item` — the item/artifact identifier being verified (stable across rounds).
- Optionally: `job-id`, `reviewer-confidence`, `graded-verdict` — passed through to the gate.
- For each round you record, a deterministic, caller-supplied `round_id` (e.g. `uuidgen`).

---

## L0 — Gate (deterministic)

Run the trigger. This is pure-local and decides whether the loop runs at all:

```
cub verify-trigger --db <db> --item <item> [--job-id <id>] [--reviewer-confidence <c>] [--graded-verdict <v>]
```

- If `fires` is **false** → a single reviewer pass is sufficient. **Stop** — do not run the loop.
- If `fires` is **true** → read from the output:
  - `method_sequence` — the ordered list of methods to attempt.
  - `round_budget` — the maximum number of rounds.
  - `breaker_tier` — `locked` or `open`.
  - `may_surface` — whether you may surface to the human now, or must queue (daily cap).

---

## L1 — Loop the DISTINCT methods

Iterate over `method_sequence`, up to `round_budget` rounds. Each round uses a **DISTINCT** method — repeating a method does NOT add independence (it is only corroborating texture, and `crosscheck-rounds` will not credit it). For each method:

1. **`falsify`** → dispatch **cub-critic** in a FRESH context to state the single strongest objection, attempting to falsify the claim that the goal is met. This is a Claude-only method: `--machine-anchored 0`. No evidence needed.
2. **`sensitivity-sweep`** → dispatch **cub-research-analyst** to build a NUMERIC sweep varying the key inputs and report the break-point at which the conclusion flips. Real computation: `--machine-anchored 1`. Record with:
   ```
   cub crosscheck-round-record --db <db> --id <round_id> --item <item> --round-n <n> \
     --method sensitivity-sweep --verdict <verdict> --confidence <c> --machine-anchored 1 \
     --check-command "<the numeric sweep script that actually runs>" [--target <repo>]
   ```
   The `--check-command` MUST actually execute (it is run and its exit code + stdout/stderr are captured as evidence). When `--target` is provided, the command must FAIL on the clean baseline (non-vacuous) — a check that already passes the baseline proves nothing, and the round is rejected.
3. **`independent-rederivation`** → dispatch a fresh **cub-research-analyst** (or **cub-worker**) to RE-SOLVE the problem by a DIFFERENT method and assert agreement within tolerance. Real computation: `--machine-anchored 1`. Record with:
   ```
   cub crosscheck-round-record --db <db> --id <round_id> --item <item> --round-n <n> \
     --method independent-rederivation --verdict <verdict> --confidence <c> --machine-anchored 1 \
     --check-command "<the rederivation script that actually runs>" [--target <repo>]
   ```
   Same execution and non-vacuity rules as `sensitivity-sweep`.
4. **`real-data`** → read-only grounding against recorded data (e.g. Affinity / Harmonic / Notion), written to `grounding.json`; assert the claim matches real data within tolerance. `--machine-anchored 1`. The `grounding.json` is produced by a READ-ONLY pull (never write to the connector) and must contain ≥1 real grounded value. Record with:
   ```
   cub crosscheck-round-record --db <db> --id <round_id> --item <item> --round-n <n> \
     --method real-data --verdict <verdict> --confidence <c> --machine-anchored 1 \
     --grounding-path <path/to/grounding.json>
   ```
   The grounding file must exist, JSON-parse cleanly, and carry ≥1 non-null grounded value — otherwise the round is rejected.

**A machine-anchored round WITHOUT valid evidence is REJECTED by the CLI — you cannot claim machine-anchored independence by reasoning alone.** This ties directly to the WEAK-case rule: if `machine_anchored_rounds == 0` after the loop (because no round supplied valid evidence), the outcome is "Claude-only agreement, not certified" and must never be presented as corroborated.

`falsify` and `opposite-assumptions` stay `--machine-anchored 0` (Claude-only; no evidence needed).

Record EVERY round (objection or confirmation) — the loop's value is the recorded trail, not a verdict. For `falsify`/`opposite-assumptions` (Claude-only, no evidence):

```
cub crosscheck-round-record --db <db> --id <round_id> --item <item> --round-n <n> \
  --method <method> --verdict <verdict> --confidence <c> --machine-anchored 0 \
  [--what-varied "<what changed>"]
```

The CLI enforces two integrity guards: (1) a Claude-only method (`falsify`, `opposite-assumptions`) recorded with `--machine-anchored 1` is REJECTED (non-zero exit, no row); (2) a `--machine-anchored 1` round that supplies no valid evidence (`--check-command` or `--grounding-path`) is also REJECTED. Machine-anchored is reserved for methods that actually compute or read the world, and the evidence must prove it.

---

## L2 — Adaptive stopping

Do NOT exhaust the budget mechanically:

- **STOP early → DIVERGENCE** the moment a round produces a hard, SPECIFIC falsification (a concrete counter-example, a broken invariant, a number that does not reconcile). One real falsification outweighs any number of agreements.
- **STOP early → CONVERGENCE** on a machine-anchored CONFIRMATION — an independent recompute or real-data match within tolerance. A single machine-anchored confirmation outweighs more critic passes; spend the remaining budget only if cheap.

---

## L3 — Read convergence

```
cub crosscheck-rounds --db <db> --item <item>
```

Read `independent_n` (count of DISTINCT methods), `weighted_convergence`, and `machine_anchored_rounds` (the count of STORED machine-anchored rounds — this is the field that decides whether independence was actually established).

---

## L4 — Outcomes

- **DIVERGENCE** (a hard falsification surfaced) → surface the SPECIFIC objection to the human via the existing `/cub-review` adjudication path. Do NOT resolve it yourself or rubber-stamp either side. The human's adjudication of the checkable proposition is recorded as gold via `review-grade --provenance adjudicated` (H4 single entry point — `label-add --graded-by human` is REJECTED):

  ```
  cub review-grade --id <item_row_id> --verdict <human_verdict> --provenance adjudicated
  ```

  No `--db` flag — `review-grade` routes to the GLOBAL review db (`$CUB_REVIEW_DB` / `~/.cub/review.db`) by default. The adjudicated gold must not be stranded in a per-project db. The `<item_row_id>` is the id of the existing review row for this item (the row that triggered the verify-loop). `review-grade --provenance adjudicated` writes `graded_by=human`, `held_out=1`, `provenance=adjudicated` — identical semantics to the old label-add path, but now via the single entry point.

  This is legitimate even when the whole artifact was above the human's paygrade, because the adjudicated proposition is itself checkable. Respect `may_surface`: if it is false (daily cap reached), QUEUE the item rather than surface it.

- **CONVERGENCE with `machine_anchored_rounds >= 1`** → record corroboration (the CLI forces `held_out=0`; corroborated is never held-out gold):

  ```
  cub label-add --id <id> --task-context "<ctx>" --artifact "<artifact>" \
    --reviewer-state <state> --reviewer-confidence <c> --human-label <label> \
    --source corroboration --provenance corroborated --crosscheck-item <item>
  ```

  No `--db` flag — routes to the GLOBAL review db automatically. Corroborated gold must not be stranded per-project.

  Use the SAME `<item>` passed to `cub crosscheck-round-record` so `cub reward-export` can join the corroborated row to its independence evidence (independent_n / weighted_convergence / machine_anchored_rounds).

  Report: "corroborated by k independent attempts (j machine-anchored), **NOT certified**."

- **CONVERGENCE with `machine_anchored_rounds == 0`** → **WEAK**. Do NOT mark corroborated. Report: "Claude-only agreement — independence unestablished." If the item is `high_stakes`, keep it surfaced for human attention.

---

## Invariants

- Every round is recorded via `cub crosscheck-round-record`, even objections; the recorded trail is the product.
- Independence is by DISTINCT method; only machine-anchored rounds establish genuine corroboration.
- Claude-only agreement is **never** presented as certified.
- On divergence: surface the specific objection; never auto-resolve or rubber-stamp.
- Real subcommands used by this skill: `verify-trigger`, `crosscheck-round-record`, `crosscheck-rounds`, `crosscheck-record`, `label-add` (corroboration only; `--source corroboration`), `review-grade` (adjudication: `--provenance adjudicated`), `trust-status`. No phantom flags.
- H4 SINGLE ENTRY POINT: `review-grade --provenance adjudicated` is the ONLY path to write adjudicated gold (`graded_by=human`, `held_out=1`, `provenance=adjudicated`). `label-add --graded-by human` is REJECTED for gold writes.
- Real evidence flags on `crosscheck-round-record`: `--grounding-path` (real-data rounds), `--check-command` (sensitivity-sweep / independent-rederivation rounds), `--target` (adds baseline non-vacuity check). These are the only way `machine_anchored=1` enters the store.
