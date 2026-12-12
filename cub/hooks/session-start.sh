#!/usr/bin/env bash
dir="${CLAUDE_PROJECT_DIR:-$PWD}"
blob="$(cub state-get --project "$dir" --format text 2>/dev/null)" || exit 0
[ -z "$blob" ] && exit 0

# Append briefing summary if cub.db exists in $dir and cub is on PATH
db="$dir/cub.db"
if [ -f "$db" ] && command -v cub >/dev/null 2>&1; then
  briefing_json="$(cub briefing --db "$db" --json 2>/dev/null)" || briefing_json=""
  if [ -n "$briefing_json" ]; then
    needs_you="$(python3 -c 'import json,sys; d=json.loads(sys.stdin.read()); print(d.get("needs_you_count",0))' <<< "$briefing_json" 2>/dev/null)" || needs_you=0
    could_do="$(python3 -c 'import json,sys; d=json.loads(sys.stdin.read()); print(d.get("could_do_count",0))' <<< "$briefing_json" 2>/dev/null)" || could_do=0
    programs_count="$(python3 -c 'import json,sys; d=json.loads(sys.stdin.read()); print(len(d.get("programs",[])))' <<< "$briefing_json" 2>/dev/null)" || programs_count=0
    programs_review="$(python3 -c 'import json,sys; d=json.loads(sys.stdin.read()); print(sum(1 for p in d.get("programs",[]) if p.get("needs_review")))' <<< "$briefing_json" 2>/dev/null)" || programs_review=0
    programs_note=""
    if [ "${programs_count:-0}" -gt 0 ]; then
      programs_note=" · ${programs_count:-0} programs (${programs_review:-0} needs review)"
    fi
    if [ "${needs_you:-0}" -gt 0 ] || [ "${could_do:-0}" -gt 0 ]; then
      blob="$blob
⚠ ${needs_you:-0} items need you, ${could_do:-0} ready${programs_note} — run /cub-briefing"
    elif [ "${programs_count:-0}" -gt 0 ]; then
      blob="$blob
· ${programs_count:-0} programs (${programs_review:-0} needs review) — run /cub-briefing"
    fi
  fi
fi

# Append grading line from the HOME-level review db (FAIL-SAFE: never crash startup).
if command -v cub >/dev/null 2>&1; then
  if [ -n "$CUB_REVIEW_DB" ]; then
    _review_db="$CUB_REVIEW_DB"
  else
    _review_db="$(cub review-db-path 2>/dev/null)" || _review_db=""
  fi
  if [ -n "$_review_db" ] && [ -f "$_review_db" ]; then
    # Get pending_audit count from dataset-list (accurate count).
    _pending_json="$(cub dataset-list --db "$_review_db" --audit-status pending_audit 2>/dev/null)" || _pending_json="[]"
    # Get progress block from review-next (gold_n, calibrator_at).
    _rn_json="$(cub review-next --db "$_review_db" --limit 1 2>/dev/null)" || _rn_json="{}"
    _grade_info="$(python3 -c '
import json, sys
try:
    pending_raw, rn_raw = sys.argv[1], sys.argv[2]
    pending = json.loads(pending_raw)
    n = len(pending)
    rn = json.loads(rn_raw)
    p = rn.get("progress", {})
    gold_n = p.get("gold_n", 0)
    calibrator_at = p.get("calibrator_at", "0/10")
    calibrator_ready = p.get("calibrator_ready", False)
    calibrator_str = "ACTIVE" if calibrator_ready else calibrator_at
    print(f"{n}|{gold_n}|{calibrator_str}")
except Exception:
    print("0|0|0/10")
' "$_pending_json" "$_rn_json" 2>/dev/null)" || _grade_info="0|0|0/10"
    _grade_n="$(echo "$_grade_info" | cut -d'|' -f1)"
    _grade_gold="$(echo "$_grade_info" | cut -d'|' -f2)"
    _grade_cal="$(echo "$_grade_info" | cut -d'|' -f3)"
    if [ "${_grade_n:-0}" -gt 0 ] 2>/dev/null; then
      blob="$blob
⚖ ${_grade_n} to grade — /cub-review; gold ${_grade_gold}/20; calibrator ${_grade_cal}"
    fi
  fi
fi

blob="$blob

TRUST PROTOCOL: When you produce work the user cannot directly certify, or any high_stakes/above_paygrade task, you MUST run the diversified verification loop (cub-verify-loop) before reporting done — gate it with 'cub verify-trigger'. Follow the provenance/gold rules: human-adjudicated divergences become provenance=adjudicated gold; independent convergence with >=1 machine_anchored_rounds is provenance=corroborated (NOT certified); never present Claude-only agreement as certified."

python3 -c 'import json,sys; print(json.dumps({"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":sys.stdin.read()}}))' <<< "$blob" 2>/dev/null || exit 0
