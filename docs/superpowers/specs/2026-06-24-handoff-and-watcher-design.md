# Team Handoff (bundled-wheel, Cowork-ready) + The Watcher (workflow-pattern learning) — Design

## Problem
The user runs cub in all their Claude Code sessions; wants (1) NON-TECHNICAL teammates to install + use it in Claude
Cowork, and (2) a passive WATCHER that observes their work, learns their workflow rhythms, and feeds cub to
specialize further. (A separate laptop-wide ambient-OS idea was handed off as a standalone seed prompt for a NEW
repo — not built here.) Blockers found: the dev/editable install is too fragile for non-coders (broke live today);
Cowork runtime (pip/git) is UNVERIFIED (user-run smoke-test is the gate); no activity log / cross-session store /
pattern-learning exists.

## Decisions (user)
- Team install: **bundle a built wheel in the plugin** (self-contained, offline, no PyPI/git).
- Watcher: **richer capture (content + metadata)**, **self-scope** (cross-coworker deferred), **local + private**.
- ToS-clean (local, no API key). Built BY cub. Migrations v40+.

## W1 — Team handoff
- H1 bundled-wheel install: build wheel → commit into plugin (`cub/dist/overseer-*.whl`); `/cub-setup` installs from
  the bundled wheel FIRST (offline), fallback pip-from-git, then clear message. Non-tech base LIGHT ([ml] optional).
  A make-wheel script/doc to refresh on release.
- H2 doctor hardening: enforce Py>=3.11 (fail); `/cub-setup` auto-runs doctor + plain readiness verdict; Health line
  in `cub briefing`.
- H3 multi-user isolation: guard `~/.cub/state.db` shared-fallback collision (require explicit CUB_STATE_DB on shared
  infra, clear error) + INSTALL doc.
- H4 docs/COWORK-QUICKSTART.md: non-coder onboarding (kind=cowork on a folder, /cub-briefing manual surface, plain-
  files, diff-truncation warning).
- H5 docs/COWORK-SMOKETEST.md refined — USER-RUN ~10-min gate (bundled-wheel /cub-setup works? pip? skill/command
  fires? plain-files end-to-end?).

## W2 — The Watcher (self, richer capture, local/private)
- O1 activity_events (v40) in a HOME-level store (~/.cub/activity.db, spans all sessions): id, ts, project,
  session_id, event_type, task_type, content, summary, outcome, duration_s, meta. Capture-level config
  (off|metadata|rich, default rich) — rich keeps content, metadata strips it, off disables. LOCAL-ONLY + secret
  redaction (keys/tokens/emails). `cub activity-add/list/config`.
- O2 capture wiring: Stop/SessionEnd (+ PostToolUse) hooks log events (fail-safe, respect capture-level); cub job/
  program completion logs rich events. Hooks are Claude-Code-only → Cowork capture via invoked commands (documented).
- O3 `cub patterns`: temporal (day/hour rhythms), sequential (B-after-A / after event X), velocity (duration per
  task_type), + content clusters (optional [ml]). Store learned_patterns with confidence + support; thin-data safe.
- O4 surfacing/feedback: build_briefing injects learned patterns above a support/confidence threshold ("it's Monday —
  you usually X; ~Nh"); bandit decision context gains day/hour features; velocity estimate at program framing.
- O5 live verify.

## Constraints / integrity
ToS-clean (local; no API key; no Claude fine-tune). PRIVACY (load-bearing): activity log LOCAL-ONLY (home store,
never synced/shared); capture-level user-configurable + secret redaction; v1 SELF-scope (NO cross-coworker capture —
deferred, needs consent/team-scale). Team install = self-contained bundled wheel; [ml] optional (non-tech light).
Additive/backward-compat; 1327 tests stay green; hooks fail-safe; Cowork smoke-test (H5) is user-run.

## Reuse
/cub-setup + doctor + _resolve_db_path + INSTALL (W1); hooks (hooks.json/session-start/verify-nudge) + jobs/
decision_log/session_state + build_briefing + bandit (policy) + embeddings/clustering (W2).

## Testing
Offline: bundled-wheel /cub-setup path + fallback; doctor Py>=3.11 enforce + health-in-briefing; multi-user collision
guard; COWORK-QUICKSTART present; activity_events round-trip + capture-level (off/metadata/rich) + redaction; cub
patterns temporal/sequential/velocity + thin-data safety; briefing injects patterns above threshold; bandit temporal
context. Live: O5 (patterns→briefing), H2 (readiness verdict). USER-RUN: H5 Cowork smoke-test.

## Out of scope
The laptop-wide ambient-OS (separate seed-prompt repo); cross-coworker observation (deferred, privacy/consent);
publishing to PyPI (bundled wheel instead); fine-tuning Claude (never).
