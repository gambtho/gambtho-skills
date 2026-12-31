#!/usr/bin/env bash
# Shared body of claude-review.sh, codex-review.sh and pi-review.sh.
# The route, the model and every fallback are review-model's; this only names the output files.
set -euo pipefail

# review_run <script-name> <author-family> <prompt-file> <out-prefix>
# Writes <out-prefix>.stderr and .exit every run, and .md and .model only after a completed review.
review_run() {
  local name=$1 author=$2 prompt=$3 out=$4 suffix caller repo_root script_dir status=0
  local -a model=()
  if [[ ! -f "$prompt" || ! -r "$prompt" ]]; then
    echo "$name: prompt file not readable: $prompt" >&2
    return 2
  fi
  for suffix in md model stderr exit; do
    if [[ "$prompt" -ef "$out.$suffix" ]]; then
      echo "$name: output $out.$suffix would overwrite the prompt" >&2
      return 2
    fi
  done
  if [[ ! -d "$(dirname -- "$out")" ]]; then
    echo "$name: output directory missing: $(dirname -- "$out")" >&2
    return 2
  fi
  caller=$(pwd -P) || return 2
  [[ "$prompt" == /* ]] || prompt="$caller/$prompt"
  [[ "$out" == /* ]] || out="$caller/$out"
  repo_root=${REVIEW_MODEL_REPO_ROOT:-}
  if [[ -z "$repo_root" ]]; then
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null || printf '%s\n' "$caller")
  fi
  [[ -z "${REVIEW_MODEL_SELECTED_MODEL:-}" ]] || model=(--model "$REVIEW_MODEL_SELECTED_MODEL")
  script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

  # A failed run must not leave an earlier run's review, record or status behind.
  rm -f -- "$out.md" "$out.model" "$out.exit"
  python3 "$script_dir/review-model" run --repo-root "$repo_root" --author-family "$author" \
    "${model[@]}" --prompt-file "$prompt" --body-file "$out.md" >"$out.model" 2>"$out.stderr" || status=$?
  if ((status == 0)); then
    cat -- "$out.model"
  else
    rm -f -- "$out.model"
    cat -- "$out.stderr" >&2
  fi
  echo "$status" >"$out.exit"
  echo "$status"
  return "$status"
}
