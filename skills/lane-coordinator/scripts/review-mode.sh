#!/usr/bin/env bash
# Resolve helper-absent review policy from the trusted base; default to Microsoft.
set -euo pipefail

review_mode() {
  local repo_root=$1 origin_head base policy
  if ! git -C "$repo_root" rev-parse --show-toplevel >/dev/null 2>&1; then
    printf '%s\n' microsoft
    return 0
  fi
  origin_head=$(git -C "$repo_root" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)
  if [[ -z "$origin_head" ]]; then
    printf '%s\n' microsoft
    return 0
  fi
  base=$(git -C "$repo_root" merge-base HEAD "$origin_head" 2>/dev/null || true)
  if [[ -z "$base" ]]; then
    printf '%s\n' microsoft
    return 0
  fi
  if policy=$(git -C "$repo_root" show "$base:.review-model.json" 2>/dev/null); then
    REVIEW_POLICY_JSON="$policy" python3 - <<'PY'
import json, os, sys
try:
    value = json.loads(os.environ["REVIEW_POLICY_JSON"])
except Exception:
    raise SystemExit("invalid trusted review policy")
if not isinstance(value, dict) or set(value) != {"mode"} or value["mode"] not in {"open-source", "microsoft"}:
    raise SystemExit("invalid trusted review policy")
print(value["mode"])
PY
  else
    printf '%s\n' microsoft
  fi
}
