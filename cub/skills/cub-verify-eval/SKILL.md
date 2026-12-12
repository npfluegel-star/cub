---
description: "Offline-first skill for seeding a verification eval corpus, recording outcomes, reading efficacy, calibrating method weights, and snapshotting catch-rate over time."
---

# cub-verify-eval

Measures the verifier's real catch rate against a seeded-error corpus and calibrates independence
weights to directly-observed marginal detection rates. The deterministic core is OFFLINE — no live
runs required. Populating `produced_verdict` via a live reviewer/loop dispatch is OPTIONAL and
should only ever be done in-session inside Claude Code (no headless/SDK runs); prefer ingesting verdicts already
recorded from prior runs.

## Concepts

- **seeded_error** item: a deliberately-wrong artifact with `intended_verdict=fail`. The loop
  should catch it (`produced_verdict=fail`). A miss is `produced_verdict=pass`.
- **correct** item: a well-formed artifact with `intended_verdict=pass`. A false positive is
  `produced_verdict=fail`.
- **true_catch_rate**: fraction of seeded items the loop correctly flagged as fail.
- **false_positive_rate**: fraction of correct items incorrectly flagged as fail.
- **marginal_detection_rate**: fraction of seeded items caught ONLY by a given method (its
  independent lift). This becomes the method's calibrated weight.

## Workflow

### 1. Seed a corpus

Record each eval item with its intended verdict and the produced verdict (from a prior loop run
or from offline judgment):

```
cub verification-eval-record --db <db> --id <uuid> --corpus-id <corpus> \
    --kind seeded_error --intended-verdict fail --produced-verdict <fail|pass>

cub verification-eval-record --db <db> --id <uuid> --corpus-id <corpus> \
    --kind correct --intended-verdict pass --produced-verdict <pass|fail>
```

`--kind` must be `seeded_error` or `correct`.

### 2. Record per-method catches (seeded items only)

For each method attempted on a seeded item, record whether that method caught the error:

```
cub verification-eval-method-record --db <db> --id <uuid> --item-id <item-id> \
    --method <method> --caught <0|1> --machine-anchored <0|1>
```

Valid `--method` values: `falsify`, `opposite-assumptions`, `sensitivity-sweep`,
`independent-rederivation`, `real-data`.

### 3. Read efficacy

```
cub verification-eval-report --db <db> [--corpus-id <corpus>]
```

Returns `n_seeded`, `n_correct`, `true_catch_rate`, `false_positive_rate`, `per_method`
(with `detection_rate` and `marginal_detection_rate` per method), `machine_anchored_catch_rate`,
`claude_only_catch_rate`. Rates are `null` when the denominator is zero.

### 4. Calibrate independence weights

```
cub independence-weights --db <db> [--corpus-id <corpus>]
```

Writes each canonical method's calibrated weight = its measured `marginal_detection_rate`
(the fraction of seeded errors ONLY it caught). A method with no unique catches gets weight 0 —
correct: it adds no independent evidence. Rows are flagged `calibrated=1` only when
`n_seeded >= CALIBRATION_MIN_N` (10). Below that threshold the existing provisional 0.5/1.0
defaults remain active, labeled `weights_source: provisional`.

### 5. Snapshot catch-rate over time

```
cub verification-catch-snapshot --db <db> --id <uuid> [--corpus-id <corpus>]
```

Records the current `true_catch_rate` and `false_positive_rate` as a time-stamped snapshot.
Run this periodically (e.g., after each new batch of seeded items is graded). The `cub briefing`
command checks the last 5 snapshots for catch-rate regression and surfaces a
`verification_catch_drift` needs_you item if the rate is declining.

### 6. Check trust-status and metrics

```
cub trust-status --db <db>
```

Now includes `verification` (full efficacy dict) and `weights_source` (`calibrated` or
`provisional`) alongside the existing `graded_n`, `adjudicated_n`, `corroborated_n`,
`independent_n_distribution`, and `breaker_tier` fields.

```
cub metrics --db <db> --json
```

The `autonomy` section includes `verification_catch_rate` and `verification_false_positive_rate`.
No blended `agreement` key is present — the two split numbers (`agreement_on_graded`,
`agreement_on_adjudicated`) and `corroboration` remain as-is.

## Notes

- All computation is pure-local and deterministic: no Claude calls, no network.
- Never fabricate a composite "efficacy score" — only directly-measured rates are reported.
- `weights_source: provisional` means the 0.5/1.0 documented defaults are in use; they are NOT
  relabeled as calibrated until `n_seeded >= 10`.

## Real subcommands used by this skill

`verification-eval-record`, `verification-eval-method-record`, `verification-eval-report`,
`independence-weights`, `verification-catch-snapshot`, `trust-status`, `metrics`, `briefing`
