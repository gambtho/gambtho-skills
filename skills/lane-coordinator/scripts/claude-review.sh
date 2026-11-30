#!/usr/bin/env bash
# Cross-family review for GPT-family lanes: Opus through Claude when the repository is open source.
# Usage: claude-review.sh <prompt-file> <out-prefix>
# Writes <out-prefix>.md, .model, .stderr and .exit. The installed dotfiles helper is preferred.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: claude-review.sh <prompt-file> <out-prefix>" >&2
  exit 2
fi
prompt=$1 out=$2
if [[ ! -f "$prompt" || ! -r "$prompt" ]]; then
  echo "claude-review.sh: prompt file not readable: $prompt" >&2
  exit 2
fi
for suffix in md model stderr exit; do
  if [[ "$prompt" -ef "$out.$suffix" ]]; then
    echo "claude-review.sh: output $out.$suffix would overwrite the prompt" >&2
    exit 2
  fi
done
if [[ ! -d "$(dirname -- "$out")" ]]; then
  echo "claude-review.sh: output directory missing: $(dirname -- "$out")" >&2
  exit 2
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo_root=${REVIEW_MODEL_REPO_ROOT:-}
if [[ -z "$repo_root" ]]; then
  if command -v git >/dev/null; then
    repo_root=$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)
  else
    repo_root=$(pwd -P)
  fi
fi
source "$script_dir/review-mode.sh"
helper=${REVIEW_MODEL_HELPER:-${DOTFILES:-$HOME/.dotfiles}/libexec/review-model}
selected_model=${REVIEW_MODEL_SELECTED_MODEL:-}
explicit_model=${REVIEW_MODEL_EXPLICIT_MODEL:-0}
author_family_input=${REVIEW_MODEL_AUTHOR_FAMILY:-gpt}
case "$author_family_input" in
  gpt|openai|sol|astra|gpt-6|gpt-6-astra|gpt-6.1-sol) author_family=gpt ;;
  claude|opus|claude-opus-5.5|claude-opus-5-5) author_family=claude ;;
  mai|mai-code|mai-code-2) author_family=mai ;;
  gemini) author_family=gemini ;;
  grok) author_family=grok ;;
  human) author_family=human ;;
  *) echo "claude-review.sh: unknown author family: $author_family_input" >&2; exit 2 ;;
esac
status=0
if [[ -x "$helper" && -z "$selected_model" ]]; then
  "$helper" run --repo-root "$repo_root" --author-family "$author_family" \
    --prompt-file "$prompt" --body-file "$out.md" >"$out.model" 2>"$out.stderr" || status=$?
  echo "$status" >"$out.exit"
  cat "$out.model" 2>/dev/null || true
  echo "$status"
  exit "$status"
fi

if ! mode=$(review_mode "$repo_root"); then
  echo "claude-review.sh: invalid trusted repository review mode" >&2
  echo 70 >"$out.exit"
  exit 70
fi
if [[ -n "$selected_model" && "$selected_model" == github-copilot/* ]]; then
  REVIEW_MODEL_SELECTED_MODEL="$selected_model" REVIEW_MODEL_FALLBACKS=0 exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi
if [[ -n "$selected_model" && "$selected_model" != claude-opus-5-5 ]]; then
  echo "claude-review.sh: selected model does not match this route" >&2
  echo 70 >"$out.exit"
  exit 70
fi
if [[ -n "$selected_model" && "$author_family" == claude ]]; then
  echo "claude-review.sh: selected model conflicts with author/current family" >&2
  echo 70 >"$out.exit"
  exit 70
fi
if [[ "$mode" != open-source ]]; then
  if [[ -n "$selected_model" ]]; then
    echo "claude-review.sh: Microsoft/default mode forbids selected personal Claude route" >&2
    echo 70 >"$out.exit"
    exit 70
  fi
  REVIEW_MODEL_FALLBACKS=0 exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi
if [[ -z "$selected_model" && "$author_family" == claude ]]; then
  REVIEW_MODEL_AUTHOR_FAMILY="$author_family" REVIEW_MODEL_FALLBACKS=0 exec "$script_dir/codex-review.sh" "$prompt" "$out"
fi
if ! command -v claude >/dev/null; then
  if [[ -n "$selected_model" ]]; then
    echo 127 >"$out.exit"
    exit 127
  fi
  REVIEW_MODEL_AUTHOR_FAMILY="$author_family" REVIEW_MODEL_FALLBACKS=1 exec "$script_dir/codex-review.sh" "$prompt" "$out"
fi

classified_advance=0
raw=$(mktemp "${TMPDIR:-/tmp}/claude-review.XXXXXX")
mcp=$(mktemp "${TMPDIR:-/tmp}/claude-review-mcp.XXXXXX")
trap 'rm -f -- "$raw" "$mcp"' EXIT
printf '%s\n' '{"mcpServers":{}}' >"$mcp"
claude -p --model claude-opus-5-5 --restricted --safe-mode --strict-mcp-config \
  --mcp-config "$mcp" --tools Read,Grep,Glob --no-session-persistence \
  --permission-mode dontAsk --output-format stream-json --verbose \
  <"$prompt" >"$raw" 2>"$out.stderr" || status=$?
if ((status == 0)); then
  observed=$(python3 - "$raw" "$out.md" <<'PY'
import json, sys
from pathlib import Path

events = []
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if line.strip():
        events.append(json.loads(line))
if not events:
    raise SystemExit("missing Claude terminal result")
final = events[-1]
if final.get("type") != "result" or final.get("subtype") != "success" or final.get("is_error"):
    raise SystemExit("Claude review did not complete successfully")
if final.get("permission_denials"):
    raise SystemExit("Claude review completed with permission denials")
models = []
for event in events:
    if event.get("type") == "system" and isinstance(event.get("model"), str):
        models.append(event["model"])
    if event.get("type") == "assistant" and isinstance(event.get("message"), dict):
        model = event["message"].get("model")
        if isinstance(model, str):
            models.append(model)
if not models or any(model != "claude-opus-5-5" for model in models):
    raise SystemExit("Claude model identity mismatch")
body = final.get("result")
if not isinstance(body, str) or not body:
    raise SystemExit("Claude review returned no body")
Path(sys.argv[2]).write_text(body + ("" if body.endswith("\n") else "\n"), encoding="utf-8")
print(models[-1])
PY
  ) || status=$?
else
  if ((status >= 128)); then
    echo "claude-review.sh: review process terminated by signal $((status - 128))" >>"$out.stderr"
    echo "$status" >"$out.exit"
    exit "$status"
  fi
  if ((status == 127)); then
    classified_advance=1
  fi
  advance=$(python3 - "$raw" <<'PY'
import json, sys
from pathlib import Path
events = []
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if line.strip(): events.append(json.loads(line))
models = []
for event in events:
    if event.get("type") == "system" and isinstance(event.get("model"), str): models.append(event["model"])
    if event.get("type") == "assistant" and isinstance(event.get("message"), dict) and isinstance(event["message"].get("model"), str):
        models.append(event["message"]["model"])
if any(model != "claude-opus-5-5" for model in models):
    print("mismatch")
    raise SystemExit
if not events or events[-1].get("type") != "result" or not events[-1].get("is_error"):
    raise SystemExit(1)
final = events[-1]
if final.get("permission_denials"):
    print("permission-denial")
    raise SystemExit
if str(final.get("subtype") or "").lower() in {"cancelled", "canceled", "aborted"}:
    raise SystemExit(1)
errors = []
if isinstance(final.get("result"), str): errors.append(final["result"])
if isinstance(final.get("error"), str): errors.append(final["error"])
if isinstance(final.get("errors"), list): errors.extend(e for e in final["errors"] if isinstance(e, str))
text = " ".join(errors).lower()
if any(term in text for term in ("usage limit", "quota", "rate limit", "authentication required", "please run /login", "not logged in", "not signed in", "provider unavailable", "service unavailable", "temporarily unavailable")):
    print("advance")
PY
  ) || true
  if [[ "$advance" == mismatch ]]; then
    echo "claude-review.sh: model identity mismatch" >>"$out.stderr"
    ((status == 75)) && status=70
    echo "$status" >"$out.exit"
    exit "$status"
  fi
  if [[ "$advance" == permission-denial ]]; then
    echo "claude-review.sh: completed with permission denials" >>"$out.stderr"
    ((status == 75)) && status=70
    echo "$status" >"$out.exit"
    exit "$status"
  fi
  [[ "$advance" == advance ]] && classified_advance=1
fi
if ((status == 75 && classified_advance == 0)); then
  status=70
fi
if ((classified_advance == 1)); then
  if [[ -n "$selected_model" && "$explicit_model" == 1 ]]; then
    ((status == 75)) && status=70
    echo "$status" >"$out.exit"
    exit "$status"
  fi
  if [[ -n "$selected_model" ]]; then
    echo 75 >"$out.exit"
    exit 75
  fi
  rm -f -- "$raw" "$mcp"
  REVIEW_MODEL_AUTHOR_FAMILY="$author_family" REVIEW_MODEL_FALLBACKS=1 exec "$script_dir/codex-review.sh" "$prompt" "$out"
fi
if ((status == 0)); then
  printf 'REVIEW_MODEL_RECORD={"route":"claude","model":"%s","model_observed":true}\n' "$observed" >"$out.model"
  cat -- "$out.model"
fi
echo "$status" >"$out.exit"
echo "$status"
exit "$status"
