#!/usr/bin/env bash
# UserPromptSubmit hook — surfaces the grading queue from the REVIEW db.
# FAIL-SAFE: always exits 0; never pollutes stdout unless emitting valid JSON.
# Reads from the HOME-level review db (CUB_REVIEW_DB or cub review-db-path),
# NOT the per-project cub.db.

command -v cub >/dev/null 2>&1 || exit 0

# Resolve the review db path: prefer $CUB_REVIEW_DB, else ask cub.
if [ -n "$CUB_REVIEW_DB" ]; then
    review_db="$CUB_REVIEW_DB"
else
    review_db="$(cub review-db-path 2>/dev/null)" || exit 0
fi

[ -n "$review_db" ] || exit 0
[ -f "$review_db" ] || exit 0

# Get pending_audit count from the review db.
pending_json="$(cub dataset-list --db "$review_db" --audit-status pending_audit 2>/dev/null)" || exit 0

n="$(python3 -c '
import json, sys
try:
    data = json.loads(sys.stdin.read())
    print(len(data))
except Exception:
    print(0)
' <<< "$pending_json" 2>/dev/null)" || n=0

[ "${n:-0}" -gt 0 ] 2>/dev/null || exit 0

# Get gold progress from review-next --limit 0 (returns progress block, no cards).
progress_json="$(cub review-next --db "$review_db" --limit 0 2>/dev/null)" || progress_json="{}"

gold_x="$(python3 -c '
import json, sys
try:
    d = json.loads(sys.stdin.read())
    p = d.get("progress", {})
    print(p.get("gold_n", 0))
except Exception:
    print(0)
' <<< "$progress_json" 2>/dev/null)" || gold_x=0

python3 -c '
import json, sys
n, gold = sys.argv[1], sys.argv[2]
msg = f"⚖ {n} item(s) in your grading queue — run /cub-review (gold {gold}/20 → reward model)"
print(json.dumps({"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":msg}}))
' "$n" "$gold_x" 2>/dev/null || exit 0
