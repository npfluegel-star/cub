# Boom 2 — Real-Data Grounding (connectors, READ-ONLY) — Design

## Problem
cub analyzes in a vacuum: agents have Read/Write/Edit/Bash but no access to the user's real data. For research
work especially, the work IS the user's data in connected tools (e.g. a CRM like Affinity, a data provider
like Harmonic, Notion). Let cub pull that data **read-only**
to ground and verify its work — bridging sandbox → real world — without ever writing to the user's systems.

## Safety model (load-bearing — this is the whole risk surface)
**Strictly READ-ONLY.** The grounding capability is honest about being prose+test-enforced (cub is a prose-skill
system; there is no hard OS sandbox):
- The agent loads connector tools via **ToolSearch** (the deferred-tool mechanism — a dispatched Claude Code
  subagent CAN reach the user's MCP connectors this way), and is instructed to load + call ONLY **read** tools:
  an **allow-list of verbs** `{search, get, list, query, find, lookup, read, fetch}`.
- It is **hard-forbidden** from loading or calling any **write** verb: `{create, update, send, delete, upsert,
  add, set, compose, approve, remove, edit, draft, suppress, confirm}`. Stated explicitly in the agent prose.
- A **coherence test asserts** the grounding agent prose contains the forbidden-write-verb prohibition + the
  read-verb allow-list. (G2.3 — the load-bearing safety test.)
- Grounding is **opt-in per task**: only when the brief declares `available_sources` does the worker touch any
  connector; default = no grounding (backward-compat; most tasks never reach a connector).

## Mechanism
1. **G2.1 grounding-capable worker:** `cub/agents/cub-worker.md` gains a **Grounding** section + `ToolSearch` in
   its `tools:` field. When the brief includes `AVAILABLE SOURCES`, the worker uses ToolSearch to load ONLY the
   read tools for those connectors, pulls the data it needs (read-only), and **records the pulled figures + their
   source + a timestamp into the artifact** (e.g. `grounding.json`) so a check can later assert against them.
   If no AVAILABLE SOURCES → behave exactly as today (no connectors).
2. **G2.2 `available_sources` plumbing:** add an `available_sources` field to the brief; cub-do/cub-intake set it
   when a task needs real data (research/diligence on real entities); the orchestrator passes `AVAILABLE SOURCES`
   in the worker dispatch (step 2b). Default empty.
3. **G2.3 read-only guard (TEST):** the coherence/structural test above — the agent prose forbids the write verbs
   and allow-lists the read verbs; document the allow-list. This is the safety property; it MUST be tested.
4. **G2.4 grounding→evidence:** cub-do's evidence-check patterns gain **real-data-cross-check** (light here;
   Boom 4 deepens): an evidence check asserts the artifact's reported figure matches the pulled `grounding.json`
   value. So grounded claims are machine-verifiable.
5. **G2.5 live verify (guarded):** offline-test the read-only guard + the available_sources plumbing; the live
   connector call is a MINIMAL read-only check (e.g. a connection-status / list call), confirming the read path
   works and no write tool is invoked.

## Reuse
The agent-definition pattern (cub/agents/*.md tools: field); ToolSearch (deferred connector tools); the
orchestrator 2b worker dispatch (add AVAILABLE SOURCES like PROJECT MEMORY); the brief construction in
cub-do/cub-intake; the evidence-check + baseline-guard infra; the coherence guard test pattern.

## Integrity / scoping
- Read-only enforced by prose + a coherence test (honest about the model). Opt-in per task (available_sources).
- No credentials in the repo — the connectors are the user's own, reached via the harness/ToolSearch at runtime.
- Grounded data recorded into the artifact (auditable) for evidence cross-checks.

## Testing
- G2.3 read-only guard: the grounding agent prose forbids ALL listed write verbs + states the read allow-list
  (tested). cub-worker still works with NO available_sources (backward-compat).
- available_sources plumbing: orchestrator/cub-do/cub-intake pass it; default empty.
- grounding→evidence: a real-data-cross-check pattern documented + baseline-guardable.
- Live (guarded): a minimal read-only connector call succeeds; no write verb used.

## Out of scope
Any WRITE to the user's systems (ever). Credential management (uses the user's own connectors via the harness).
Deep verification harness (Boom 4). Specialist routing (Boom 3 — the research specialist will inherit this
grounding capability).
