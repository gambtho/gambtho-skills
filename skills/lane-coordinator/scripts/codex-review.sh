#!/usr/bin/env bash
# Cross-family review for Claude-family lanes: Sol through Codex when the repository is open source.
# Usage: codex-review.sh <prompt-file> <out-prefix>
# Writes <out-prefix>.md, .model, .stderr and .exit. The installed dotfiles helper is preferred.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: codex-review.sh <prompt-file> <out-prefix>" >&2
  exit 2
fi
prompt=$1 out=$2
if [[ ! -f "$prompt" || ! -r "$prompt" ]]; then
  echo "codex-review.sh: prompt file not readable: $prompt" >&2
  exit 2
fi
for suffix in md model stderr exit; do
  if [[ "$prompt" -ef "$out.$suffix" ]]; then
    echo "codex-review.sh: output $out.$suffix would overwrite the prompt" >&2
    exit 2
  fi
done
if [[ ! -d "$(dirname -- "$out")" ]]; then
  echo "codex-review.sh: output directory missing: $(dirname -- "$out")" >&2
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
author_family_input=${REVIEW_MODEL_AUTHOR_FAMILY:-claude}
case "$author_family_input" in
  gpt|openai|sol|astra|gpt-6|gpt-6-astra|gpt-6.1-sol) author_family=gpt ;;
  claude|opus|claude-opus-5.5|claude-opus-5-5) author_family=claude ;;
  mai|mai-code|mai-code-2) author_family=mai ;;
  gemini) author_family=gemini ;;
  grok) author_family=grok ;;
  human) author_family=human ;;
  *) echo "codex-review.sh: unknown author family: $author_family_input" >&2; exit 2 ;;
esac
status=0
if [[ -x "$helper" && -z "$selected_model" ]]; then
  "$helper" run --repo-root "$repo_root" --author-family "$author_family" \
    --prompt-file "$prompt" --body-file "$out.md" >"$out.model" 2>"$out.stderr" || status=$?
  echo "$status" >"$out.exit"
  cat -- "$out.model" 2>/dev/null || true
  echo "$status"
  exit "$status"
fi

if ! mode=$(review_mode "$repo_root"); then
  echo "codex-review.sh: invalid trusted repository review mode" >&2
  echo 70 >"$out.exit"
  exit 70
fi
if [[ -n "$selected_model" && "$selected_model" == github-copilot/* ]]; then
  REVIEW_MODEL_SELECTED_MODEL="$selected_model" REVIEW_MODEL_FALLBACKS=0 exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi
if [[ -n "$selected_model" && "$selected_model" != gpt-6.1-sol ]]; then
  echo "codex-review.sh: selected model does not match this route" >&2
  echo 70 >"$out.exit"
  exit 70
fi
if [[ -n "$selected_model" && "$author_family" == gpt ]]; then
  echo "codex-review.sh: selected model conflicts with author/current family" >&2
  echo 70 >"$out.exit"
  exit 70
fi
if [[ "$mode" != open-source ]]; then
  if [[ -n "$selected_model" ]]; then
    echo "codex-review.sh: Microsoft/default mode forbids selected personal Codex route" >&2
    echo 70 >"$out.exit"
    exit 70
  fi
  REVIEW_MODEL_FALLBACKS=${REVIEW_MODEL_FALLBACKS:-0} exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi
if [[ -z "$selected_model" && "$author_family" == gpt ]]; then
  REVIEW_MODEL_FALLBACKS=${REVIEW_MODEL_FALLBACKS:-0} exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi

if command -v codex >/dev/null; then
  codex_cmd=(codex)
elif command -v mise >/dev/null; then
  codex_cmd=(mise exec -- codex)
else
  if [[ -n "$selected_model" ]]; then
    echo 127 >"$out.exit"
    exit 127
  fi
  REVIEW_MODEL_FALLBACKS=$(( ${REVIEW_MODEL_FALLBACKS:-0} + 1 )) exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi

raw=$(mktemp "${TMPDIR:-/tmp}/codex-review.XXXXXX")
trap 'rm -f -- "$raw"' EXIT
classified_advance=0
"${codex_cmd[@]}" exec --skip-git-repo-check --sandbox read-only \
  --model gpt-6.1-sol --json -- - <"$prompt" >"$raw" 2>"$out.stderr" || status=$?
if ((status >= 128)); then
  echo "codex-review.sh: review process terminated by signal $((status - 128))" >>"$out.stderr"
  echo "$status" >"$out.exit"
  exit "$status"
fi
sandbox_failed='bwrap: (loopback: Failed RTM_NEWADDR|setting up uid map|No permissions to create|Creating new namespace failed)'
sandbox_status=0
if grep -Eq "$sandbox_failed" <"$out.stderr"; then
  sandbox_status=69
fi
if ((sandbox_status == 0)); then
  python3 - "$raw" <<'PY' || sandbox_status=$?
import json, re, sys
from pathlib import Path

pattern = re.compile(r"bwrap: (loopback: Failed RTM_NEWADDR|setting up uid map|No permissions to create|Creating new namespace failed)")
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    event = json.loads(line)
    item = event.get("item")
    if not isinstance(item, dict) or item.get("type") != "command_execution":
        continue
    exit_code = item.get("exit_code")
    status = str(item.get("status") or "").lower()
    failed = (isinstance(exit_code, int) and exit_code != 0) or status in {"failed", "error", "denied", "cancelled"}
    output = item.get("aggregated_output")
    if failed and isinstance(output, str) and pattern.search(output):
        raise SystemExit(69)
PY
fi
if ((sandbox_status == 69)); then
  status=69
  guidance="codex-review.sh: Codex's sandbox could not run commands (see the bwrap lines in $out.stderr), so the review read no files. On Ubuntu 24.04 or later, install bubblewrap and its AppArmor profile with make codex-sandbox, then check 'codex sandbox -- true'."
  printf '%s\n' "$guidance" >&2
  printf '%s\n' "$guidance" >>"$out.stderr" || true
fi
if ((status == 69)); then
  echo 69 >"$out.exit"
  exit 69
fi
if ((status == 127)); then
  if [[ -n "$selected_model" && "$explicit_model" == 1 ]]; then
    ((status == 75)) && status=70
    echo "$status" >"$out.exit"
    exit "$status"
  fi
  if [[ -n "$selected_model" ]]; then
    echo 75 >"$out.exit"
    exit 75
  fi
  rm -f -- "$raw"
  REVIEW_MODEL_FALLBACKS=$(( ${REVIEW_MODEL_FALLBACKS:-0} + 1 )) exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi
if ((status != 0)); then
  cat -- "$raw" >"$out.md"
  advance=$(python3 - "$raw" <<'PY'
import json, sys
from pathlib import Path

events = []
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if not line.strip(): continue
    events.append(json.loads(line))
if not events or events[-1].get("type") != "turn.failed":
    raise SystemExit(1)
error = events[-1].get("error")
if isinstance(error, dict): error = error.get("message")
text = error.lower() if isinstance(error, str) else ""
if any(term in text for term in ("request cancelled", "request canceled", "aborted", "cancelled", "canceled")):
    raise SystemExit(1)
if any(term in text for term in ("usage limit", "quota", "rate limit", "authentication required", "not logged in", "not signed in", "provider unavailable", "service unavailable", "temporarily unavailable")):
    print("advance")
PY
  ) || true
  [[ "$advance" == advance ]] && classified_advance=1
fi
if ((status == 0)); then
  python3 - "$raw" "$out.md" <<'PY' || status=$?
import json, sys
from pathlib import Path

events = []
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if line.strip():
        events.append(json.loads(line))
if not events or events[-1].get("type") != "turn.completed":
    print("codex-review.sh: missing terminal completion", file=sys.stderr)
    raise SystemExit(1)
bodies = [
    event.get("item", {}).get("text")
    for event in events
    if event.get("type") == "item.completed"
    and isinstance(event.get("item"), dict)
    and event["item"].get("type") == "agent_message"
    and isinstance(event["item"].get("text"), str)
]
if not bodies or not bodies[-1]:
    print("codex-review.sh: missing review body", file=sys.stderr)
    raise SystemExit(1)
body = bodies[-1]
Path(sys.argv[2]).write_text(body + ("" if body.endswith("\n") else "\n"), encoding="utf-8")
PY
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
  rm -f -- "$raw"
  REVIEW_MODEL_FALLBACKS=$(( ${REVIEW_MODEL_FALLBACKS:-0} + 1 )) exec "$script_dir/pi-review.sh" "$author_family" "$prompt" "$out"
fi
if ((status == 0)); then
  printf '%s\n' 'REVIEW_MODEL_RECORD={"route":"codex","model":"gpt-6.1-sol","model_observed":false}' >"$out.model"
  cat -- "$out.model"
fi
echo "$status" >"$out.exit"
echo "$status"
exit "$status"
