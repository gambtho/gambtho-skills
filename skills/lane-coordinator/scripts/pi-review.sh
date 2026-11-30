#!/usr/bin/env bash
# Helper-absent Copilot review fallback.
# Usage: pi-review.sh <author-family> <prompt-file> <out-prefix>
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: pi-review.sh <author-family> <prompt-file> <out-prefix>" >&2
  exit 2
fi
author=$1 prompt=$2 out=$3
if [[ ! -f "$prompt" || ! -r "$prompt" ]]; then
  echo "pi-review.sh: prompt file not readable: $prompt" >&2
  exit 2
fi
for suffix in md model stderr exit; do
  if [[ "$prompt" -ef "$out.$suffix" ]]; then
    echo "pi-review.sh: output $out.$suffix would overwrite the prompt" >&2
    exit 2
  fi
done
if [[ ! -d "$(dirname -- "$out")" ]]; then
  echo "pi-review.sh: output directory missing: $(dirname -- "$out")" >&2
  exit 2
fi

repo_root=${REVIEW_MODEL_REPO_ROOT:-}
prompt="$(cd -- "$(dirname -- "$prompt")" && pwd -P)/$(basename -- "$prompt")"
if [[ -z "$repo_root" ]]; then
  if command -v git >/dev/null; then
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)
  else
    repo_root=$(pwd -P)
  fi
fi
repo_root=$(cd -- "$repo_root" && pwd -P) || {
  echo "pi-review.sh: repository root is not a directory" >&2
  exit 2
}
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
source "$script_dir/review-mode.sh"
if ! mode=$(review_mode "$repo_root"); then
  echo "pi-review.sh: invalid trusted repository review mode" >&2
  exit 70
fi

case "$author" in
  gpt|openai|sol|astra|gpt-6|gpt-6-astra|gpt-6.1-sol) family=gpt ;;
  claude|opus|claude-opus-5.5|claude-opus-5-5) family=claude ;;
  mai|mai-code|mai-code-2) family=mai ;;
  gemini) family=gemini ;;
  grok) family=grok ;;
  human) family=human ;;
  *) echo "pi-review.sh: unknown author family: $author" >&2; exit 2 ;;
esac

if ! command -v pi >/dev/null; then
  echo "pi-review.sh: pi not found on PATH" >&2
  echo 127 >"$out.exit"
  exit 127
fi

raw=""
cleanup() {
  [[ -z "${raw:-}" ]] || rm -f -- "$raw"
}
trap cleanup EXIT
trap 'cleanup; exit 130' HUP INT TERM

models=(
  "gpt|github-copilot/gpt-6.1-sol"
  "gpt|github-copilot/gpt-6-astra"
  "mai|github-copilot/mai-code-2"
)
fallbacks=${REVIEW_MODEL_FALLBACKS:-0}
[[ "$fallbacks" =~ ^[0-9]+$ ]] || fallbacks=0
selected_model=${REVIEW_MODEL_SELECTED_MODEL:-}
explicit_model=${REVIEW_MODEL_EXPLICIT_MODEL:-0}
if [[ -n "$selected_model" && "$selected_model" != github-copilot/* ]]; then
  echo "pi-review.sh: selected model must be a GitHub Copilot model" >&2
  exit 70
fi
for candidate in "${models[@]}"; do
  candidate_family=${candidate%%|*}
  model=${candidate#*|}
  [[ "$candidate_family" == "$family" ]] && continue
  [[ -n "$selected_model" && "$model" != "$selected_model" ]] && continue

  auth_status=0
  auth=$(cd -- "$repo_root" && pi auth check --provider github-copilot --model "$model" --json --no-refresh 2>/dev/null) || auth_status=$?
  ready=$(printf '%s' "$auth" | python3 -c 'import json,sys; value=json.load(sys.stdin); print(value.get("status", ""))' 2>/dev/null || true)
  provider=$(printf '%s' "$auth" | python3 -c 'import json,sys; value=json.load(sys.stdin); print(value.get("provider", ""))' 2>/dev/null || true)
  if [[ "$ready" != ready && "$ready" != not_ready && "$ready" != invalid ]]; then
    echo "pi-review.sh: malformed Copilot auth result for $model" >&2
    echo 70 >"$out.exit"
    exit 70
  fi
  if [[ "$provider" != github-copilot ]] || { [[ "$ready" == ready ]] && ((auth_status != 0)); } || { [[ "$ready" != ready ]] && ((auth_status == 0)); }; then
    echo "pi-review.sh: inconsistent Copilot auth result for $model" >&2
    echo 70 >"$out.exit"
    exit 70
  fi
  if [[ "$ready" != ready ]]; then
    if [[ -n "$selected_model" ]]; then
      echo $(( explicit_model == 1 ? 70 : 75 )) >"$out.exit"
      exit $(( explicit_model == 1 ? 70 : 75 ))
    fi
    fallbacks=$((fallbacks + 1))
    continue
  fi

  raw=$(mktemp "${TMPDIR:-/tmp}/pi-review.XXXXXX")
  status=0
  (cd -- "$repo_root" && pi --mode json --print --no-session --no-extensions --no-mcp --no-skills \
    --no-prompt-templates --no-context-files --no-themes --no-approve --offline \
    --provider github-copilot --model "$model" --tools read,grep,find,ls) \
    <"$prompt" >"$raw" 2>"$out.stderr" || status=$?

  result=$(python3 - "$raw" "$model" <<'PY'
import json, sys
from pathlib import Path

expected = sys.argv[2]
events = []
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if line.strip():
        events.append(json.loads(line))
for event in events:
    if event.get("type") in {"tool_execution_start", "tool_call_start"}:
        name = str(event.get("toolName") or event.get("tool") or "")
        if name and name.lower() not in {"read", "grep", "find", "ls"}:
            print(json.dumps({"class":"hard","reason":"unavailable-tool"})); raise SystemExit
terminal = events[-1]
final = None
if terminal.get("type") == "message_end" and isinstance(terminal.get("message"), dict):
    final = terminal["message"]
elif terminal.get("type") == "agent_end":
    if terminal.get("aborted"):
        print(json.dumps({"class":"hard","reason":"cancelled"})); raise SystemExit
    for entry in reversed(terminal.get("messages") or []):
        if isinstance(entry, dict) and entry.get("role") == "assistant":
            final = entry
            break
    if final is None:
        error = terminal.get("errorMessage") or ""
        advance = any(term in error.lower() for term in ("usage limit", "quota", "rate limit", "authentication required", "not logged in", "not signed in", "provider unavailable", "service unavailable", "temporarily unavailable"))
        print(json.dumps({"class":"advance" if advance else "hard","reason":error or "missing terminal assistant"})); raise SystemExit
else:
    print(json.dumps({"class":"hard","reason":"missing terminal receipt"})); raise SystemExit
if final.get("provider") != "github-copilot" or f"github-copilot/{final.get('model')}" != expected:
    print(json.dumps({"class":"hard","reason":"model-mismatch"})); raise SystemExit
if final.get("stopReason") != "stop":
    error = final.get("errorMessage") or ""
    cancelled = final.get("stopReason") in {"aborted", "cancelled", "canceled"}
    advance = not cancelled and any(term in error.lower() for term in ("usage limit", "quota", "rate limit", "authentication required", "not logged in", "not signed in", "provider unavailable", "service unavailable", "temporarily unavailable"))
    print(json.dumps({"class":"hard" if not advance else "advance","reason":final.get("stopReason") or error})); raise SystemExit
content = final.get("content")
if isinstance(content, str): body = content
elif isinstance(content, list): body = "".join(part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text")
else: body = ""
if not body:
    print(json.dumps({"class":"hard","reason":"missing-body"})); raise SystemExit
print(json.dumps({"class":"success","body":body}))
PY
  ) || parse_status=$?
  parse_status=${parse_status:-0}
  if ((parse_status != 0)); then
    echo "pi-review.sh: malformed Pi output for $model" >>"$out.stderr"
    rm -f -- "$raw"
    echo 70 >"$out.exit"
    exit 70
  fi
  outcome=$(printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin)["class"])')
  if ((status >= 128)); then
    echo "pi-review.sh: Copilot route terminated by signal for $model" >>"$out.stderr"
    echo 70 >"$out.exit"
    rm -f -- "$raw"
    exit 70
  fi
  if [[ "$outcome" == success ]] && ((status == 0)); then
    printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin)["body"])' >"$out.md"
    printf 'REVIEW_MODEL_RECORD={"mode":"%s","route":"pi","model":"%s","model_observed":true,"fallback_count":%d}\n' "$mode" "$model" "$fallbacks" >"$out.model"
    cat -- "$out.model"
    echo 0 >"$out.exit"
    rm -f -- "$raw"
    echo 0
    exit 0
  fi
  if [[ "$outcome" == success ]] && ((status != 0)); then
    echo "pi-review.sh: successful Pi output followed by nonzero exit for $model" >>"$out.stderr"
    echo 70 >"$out.exit"
    rm -f -- "$raw"
    exit 70
  fi
  rm -f -- "$raw"
  if [[ "$outcome" == advance ]]; then
    if [[ -n "$selected_model" ]]; then
      echo $(( explicit_model == 1 ? 70 : 75 )) >"$out.exit"
      exit $(( explicit_model == 1 ? 70 : 75 ))
    fi
    fallbacks=$((fallbacks + 1))
    continue
  fi
  echo "pi-review.sh: hard Pi review failure for $model" >>"$out.stderr"
  echo 70 >"$out.exit"
  exit 70
done

echo "pi-review.sh: review incomplete: all eligible Copilot routes unavailable" >&2
echo 70 >"$out.exit"
exit 70
