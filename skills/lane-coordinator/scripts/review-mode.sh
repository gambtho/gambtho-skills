#!/usr/bin/env bash
# Resolve helper-absent review policy from the trusted base; default to Microsoft.
set -euo pipefail

# Once the prefix is safe, even a failed preflight must replace prior evidence.
review_prepare() {
  local directory prompt_directory suffix
  [[ "$out" == /* ]] || out="${PWD%/}/$out"
  [[ "$prompt" == /* ]] || prompt="${PWD%/}/$prompt"
  directory=${out%/*}/
  prompt_directory=${prompt%/*}/
  if [[ -z "${out##*/}" ]]; then
    echo "${0##*/}: invalid output prefix: $out" >&2
    return 2
  fi
  if [[ ! -d "$directory" ]]; then
    echo "${0##*/}: output directory missing: $directory" >&2
    return 2
  fi
  for suffix in md model stderr exit; do
    if [[ "$prompt" -ef "$out.$suffix" ]] ||
      [[ "${prompt##*/}" == "${out##*/}.$suffix" && "$prompt_directory" -ef "$directory" ]]; then
      echo "${0##*/}: output $out.$suffix would overwrite the prompt" >&2
      return 2
    fi
  done
  if ! rm -f -- "$out.model" "$out.exit" "$out.md" "$out.stderr"; then
    # Do not write through a receipt that cleanup could not remove.
    if [[ ! -e "$out.exit" && ! -L "$out.exit" ]]; then
      (set -C; printf '2\n' >"$out.exit") || true
    fi
    return 2
  fi
  if [[ ! -f "$prompt" || ! -r "$prompt" ]]; then
    echo "${0##*/}: prompt file not readable: $prompt" >&2
  elif review_resolve_root; then
    return 0
  fi
  echo 2 >"$out.exit"
  return 2
}

# Policy and provider execution share one root.
review_resolve_root() {
  repo_root=${REVIEW_MODEL_REPO_ROOT:-}
  if [[ -z "$repo_root" ]]; then
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)
  fi
  repo_root=$(CDPATH='' cd -- "$repo_root" && pwd -P) || {
    echo "${0##*/}: repository root is not a directory" >&2
    return 2
  }
}

review_in_repo() (
  cd -- "$repo_root" && exec "$@"
)

# Prepend the shared classifier to a provider's structured terminal parser.
review_with_error_classifier() {
  {
    cat <<'PY'
def review_error(text, kind=None):
    """Only structured terminal availability errors can advance a review."""
    cancelled = ("cancelled", "canceled", "aborted")
    text = text.lower() if isinstance(text, str) else ""
    if str(kind).lower() in cancelled or any(term in text for term in (
        *cancelled, "permission denied", "permission denial", "sandbox denied", "sandbox denial",
    )):
        return "stop"
    if any(term in text for term in (
        "usage limit", "quota", "rate limit", "authentication required", "please run /login",
        "not logged in", "not signed in", "provider unavailable", "service unavailable",
        "temporarily unavailable",
    )):
        return "advance"
    return "stop"
PY
    cat
  } | python3 -I - "$@"
}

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
