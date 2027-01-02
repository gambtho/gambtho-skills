#!/usr/bin/env bash
# Shared output handling for the three lane review entrypoints.
set -euo pipefail

# review_run <script-name> <author-family> <prompt-file> <out-prefix>
review_run() {
  local name=$1 author=$2 prompt=$3 out=$4 directory prompt_directory suffix repo_root script_dir status=0
  umask 077
  [[ "$out" == /* ]] || out="${PWD%/}/$out"
  [[ "$prompt" == /* ]] || prompt="${PWD%/}/$prompt"
  directory=${out%/*}/
  prompt_directory=${prompt%/*}/
  if [[ -z "${out##*/}" || ! -d "$directory" ]]; then
    echo "$name: invalid output prefix or output directory missing: $out" >&2
    return 2
  fi
  for suffix in md model stderr exit; do
    if [[ "$prompt" -ef "$out.$suffix" ]] ||
      [[ "${prompt##*/}" == "${out##*/}.$suffix" && "$prompt_directory" -ef "$directory" ]]; then
      echo "$name: output $out.$suffix would overwrite the prompt" >&2
      return 2
    fi
  done
  if ! rm -f -- "$out.model" "$out.exit" "$out.md" "$out.stderr"; then
    # Record failure only if it will not write through an uncleared receipt.
    if [[ ! -e "$out.exit" && ! -L "$out.exit" ]]; then
      (set -C; printf '2\n' >"$out.exit") || true
    fi
    return 2
  fi
  if [[ ! -f "$prompt" || ! -r "$prompt" ]]; then
    echo "$name: prompt file not readable: $prompt" >&2
    (set -C; printf '2\n' >"$out.exit") || true
    return 2
  fi
  repo_root=$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)
  script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

  (set -C; python3 "$script_dir/review-model" run --repo-root "$repo_root" --author-family "$author" \
    --prompt-file "$prompt" --body-file "$out.md" >"$out.model" 2>"$out.stderr") || status=$?
  case $status in 0|2|70) ;; *) status=70 ;; esac
  if ((status != 0)); then
    rm -f -- "$out.md" "$out.model" || true
    if [[ -f "$out.stderr" ]]; then cat -- "$out.stderr" >&2; fi
  fi
  if ! (set -C; printf '%s\n' "$status" >"$out.exit"); then
    rm -f -- "$out.md" "$out.model" || true
    return 70
  fi
  if ((status == 0)); then
    if ! { cat -- "$out.model" && printf '0\n'; }; then
      rm -f -- "$out.md" "$out.model" "$out.exit" || true
      return 70
    fi
  else
    printf '%s\n' "$status" || true
  fi
  return "$status"
}
