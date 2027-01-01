#!/usr/bin/env bats

load test_helper

setup() {
  setup_package_test
  SKILL_DIR="$REPO_ROOT/skills/lane-coordinator"
  REVIEW_HELPER="$TEST_ROOT/dotfiles/libexec/review-model"
  REVIEW_BIN="$TEST_ROOT/review-bin"
  mkdir -p "${REVIEW_HELPER%/*}" "$REVIEW_BIN" "$TEST_ROOT/repo"
  git -C "$TEST_ROOT/repo" init -q
  git -C "$TEST_ROOT/repo" config user.email test@example.invalid
  git -C "$TEST_ROOT/repo" config user.name Test
  printf 'find bugs\n' >"$TEST_ROOT/prompt.md"
  set_review_mode microsoft
  for tool in basename bash cat dirname git grep mkdir mktemp python3 rm; do
    ln -sf "$(command -v "$tool")" "$REVIEW_BIN/$tool"
  done
}

set_review_mode() {
  printf '{"mode":"%s"}\n' "$1" >"$TEST_ROOT/repo/.review-model.json"
  git -C "$TEST_ROOT/repo" add .review-model.json
  git -C "$TEST_ROOT/repo" commit -qm "policy $1"
  git -C "$TEST_ROOT/repo" update-ref refs/remotes/origin/main HEAD
  git -C "$TEST_ROOT/repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
}

stub_pi_review() {
  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''
      exit 0
    fi
    model=""
    while [ "$#" -gt 0 ]; do
      if [ "$1" = --model ]; then model=$2; break; fi
      shift
    done
    if [ -n "${BLOCK_REVIEW_OUTPUT:-}" ]; then mkdir "$TEST_ROOT/out.$BLOCK_REVIEW_OUTPUT"; fi
    bare=${model#github-copilot/}
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"pi review body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
}

write_helper() {
  cat >"$REVIEW_HELPER" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$@" >"$TEST_ROOT/helper-args"
body=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --body-file) body=$2; shift 2 ;;
    *) shift ;;
  esac
done
printf '%s\n' 'helper review body' >"$body"
printf '%s\n' 'REVIEW_MODEL_RECORD={"route":"pi","model":"github-copilot/gpt-6.1-sol","model_observed":true}'
SH
  chmod +x "$REVIEW_HELPER"
}

@test "review scripts delegate to the installed review-model helper" {
  write_helper
  DOTFILES="${REVIEW_HELPER%/libexec/review-model}" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/out.md")" = "helper review body" ]
  [ "$(cat "$TEST_ROOT/out.exit")" = 0 ]
  grep -Fxq -- run "$TEST_ROOT/helper-args"
  grep -Fxq -- --author-family "$TEST_ROOT/helper-args"
  grep -Fxq -- claude "$TEST_ROOT/helper-args"
  grep -Fxq 'REVIEW_MODEL_RECORD={"route":"pi","model":"github-copilot/gpt-6.1-sol","model_observed":true}' "$TEST_ROOT/out.model"

  DOTFILES="${REVIEW_HELPER%/libexec/review-model}" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out2"
  [ "$status" -eq 0 ]
  grep -Fxq -- gpt "$TEST_ROOT/helper-args"
}

@test "failed preflight replaces an earlier success in all review wrappers" {
  for script in claude codex pi; do
    args=()
    if [ "$script" = pi ]; then args=(claude); fi
    for failure in missing-prompt invalid-root; do
      prompt="$TEST_ROOT/prompt.md"
      root="$TEST_ROOT/repo"
      case "$failure" in
        missing-prompt) prompt="$TEST_ROOT/missing" ;;
        invalid-root) root="$TEST_ROOT/missing" ;;
      esac
      for suffix in md model stderr; do printf 'old\n' >"$TEST_ROOT/out.$suffix"; done
      printf '0\n' >"$TEST_ROOT/out.exit"
      REVIEW_MODEL_REPO_ROOT="$root" PATH="$STUB_BIN:$REVIEW_BIN" \
        run bash "$SKILL_DIR/scripts/$script-review.sh" "${args[@]}" "$prompt" "$TEST_ROOT/out"
      [ "$status" -eq 2 ]
      [ "$(<"$TEST_ROOT/out.exit")" = 2 ]
      for suffix in md model stderr; do [ ! -e "$TEST_ROOT/out.$suffix" ] || return 1; done
    done
  done
}

@test "failed output cleanup records status without touching a blocked sidecar" {
  for script in claude codex pi; do
    args=()
    if [ "$script" = pi ]; then args=(claude); fi
    mkdir "$TEST_ROOT/out.md"
    printf '0\n' >"$TEST_ROOT/out.exit"
    printf 'old model\n' >"$TEST_ROOT/out.model"
    run bash "$SKILL_DIR/scripts/$script-review.sh" "${args[@]}" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
    [ "$status" -eq 2 ]
    [ "$(<"$TEST_ROOT/out.exit")" = 2 ]
    [ ! -e "$TEST_ROOT/out.model" ]
    [ -d "$TEST_ROOT/out.md" ]
    rmdir "$TEST_ROOT/out.md"
  done
  rm "$TEST_ROOT/out.exit"
  mkdir "$TEST_ROOT/out.exit"
  printf 'leave alone\n' >"$TEST_ROOT/out.exit/marker"
  run bash "$SKILL_DIR/scripts/pi-review.sh" claude "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 2 ]
  [ "$(<"$TEST_ROOT/out.exit/marker")" = 'leave alone' ]
}

@test "Pi reports failure when old output files cannot be removed" {
  stub_command rm 'if [[ ${3:-} == "$TEST_ROOT/out.model" ]]; then exit 1; fi; exec /bin/rm "$@"'
  stub_command pi 'echo ran >"$TEST_ROOT/pi-called"; exit 1'
  printf 'old review\n' >"$TEST_ROOT/out.md"
  printf 'old model\n' >"$TEST_ROOT/out.model"
  printf '0\n' >"$TEST_ROOT/out.exit"
  run bash "$SKILL_DIR/scripts/pi-review.sh" claude "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 2 ]
  [[ "$output" != *REVIEW_MODEL_RECORD=* ]]
  [ "$(<"$TEST_ROOT/out.exit")" = 0 ]
  [ "$(<"$TEST_ROOT/out.model")" = 'old model' ]
  [ "$(<"$TEST_ROOT/out.md")" = 'old review' ]
  assert_file_absent "$TEST_ROOT/pi-called"
}

@test "a prompt that aliases an output is left alone" {
  ln "$TEST_ROOT/prompt.md" "$TEST_ROOT/out.md"
  printf '0\n' >"$TEST_ROOT/out.exit"
  run bash "$SKILL_DIR/scripts/pi-review.sh" claude "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 2 ]
  [[ "$output" == *"would overwrite the prompt"* ]]
  [ "$(<"$TEST_ROOT/out.md")" = 'find bugs' ]
  [ "$(<"$TEST_ROOT/out.exit")" = 0 ]
}

@test "a late Codex failure retains raw diagnostics but not earlier success" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null
    if [ -e "$TEST_ROOT/codex-fails" ]; then
      echo '\''{"type":"turn.failed","error":{"message":"internal error"}}'\''
      exit 1
    fi
    printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"first review"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  export DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo"
  PATH="$STUB_BIN:$REVIEW_BIN" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(<"$TEST_ROOT/out.md")" = 'first review' ]
  [ -s "$TEST_ROOT/out.model" ]

  touch "$TEST_ROOT/codex-fails"
  PATH="$STUB_BIN:$REVIEW_BIN" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 1 ]
  [ "$(<"$TEST_ROOT/out.exit")" = 1 ]
  [[ "$(<"$TEST_ROOT/out.md")" == *'internal error'* ]]
  [ ! -e "$TEST_ROOT/out.model" ]
}

@test "Pi records a rejected model and clears the old result" {
  stub_pi_review
  printf '0\n' >"$TEST_ROOT/out.exit"
  printf 'old review\n' >"$TEST_ROOT/out.md"
  printf 'old model\n' >"$TEST_ROOT/out.model"
  REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" REVIEW_MODEL_SELECTED_MODEL=other/model \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" claude "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [ "$(<"$TEST_ROOT/out.exit")" = 70 ]
  [ ! -e "$TEST_ROOT/out.md" ]
  [ ! -e "$TEST_ROOT/out.model" ]
}

@test "feature-branch open-source declaration cannot enable personal CLIs over Microsoft base" {
  printf '%s\n' '{"mode":"open-source"}' >"$TEST_ROOT/repo/.review-model.json"
  git -C "$TEST_ROOT/repo" add .review-model.json
  git -C "$TEST_ROOT/repo" commit -qm feature-policy
  stub_command codex 'echo personal-cli-ran >>"$TEST_ROOT/personal-cli"; exit 0'
  stub_command claude 'echo personal-cli-ran >>"$TEST_ROOT/personal-cli"; exit 0'
  stub_pi_review
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ ! -e "$TEST_ROOT/personal-cli" ]
  [[ "$output" == REVIEW_MODEL_RECORD=* ]]
}

@test "explicit personal route bypasses installed helper and never chains" {
  set_review_mode open-source
  write_helper
  rm -f "$TEST_ROOT/out.md" "$TEST_ROOT/out.model" "$TEST_ROOT/out.exit" "$TEST_ROOT/out.stderr"
  stub_command claude 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"success","is_error":false,"result":"exact body"}'\'''
  DOTFILES="${REVIEW_HELPER%/libexec/review-model}" REVIEW_MODEL_SELECTED_MODEL=claude-opus-5-5 REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ ! -e "$TEST_ROOT/helper-args" ]
  grep -Fq '"model":"claude-opus-5-5"' "$TEST_ROOT/out.model"
}

@test "selected personal routes reject same-family exclusion" {
  set_review_mode open-source
  stub_command claude 'echo personal-cli-ran >>"$TEST_ROOT/personal-cli"; exit 0'
  stub_command codex 'echo personal-cli-ran >>"$TEST_ROOT/personal-cli"; exit 0'
  REVIEW_MODEL_AUTHOR_FAMILY=claude REVIEW_MODEL_SELECTED_MODEL=claude-opus-5-5 DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  REVIEW_MODEL_AUTHOR_FAMILY=gpt REVIEW_MODEL_SELECTED_MODEL=gpt-6.1-sol DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out2"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/personal-cli" ]
}

@test "legacy scripts use Copilot and avoid personal CLIs in default Microsoft mode" {
  stub_command codex 'echo personal-cli-ran >>"$TEST_ROOT/personal-cli"; exit 0'
  stub_command claude 'echo personal-cli-ran >>"$TEST_ROOT/personal-cli"; exit 0'
  stub_pi_review
  for script in codex-review.sh claude-review.sh; do
    DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
      PATH="$STUB_BIN:$REVIEW_BIN" \
      run bash "$SKILL_DIR/scripts/$script" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out-$script"
    [ "$status" -eq 0 ]
    [[ "$output" == REVIEW_MODEL_RECORD=* ]]
  done
  [ ! -e "$TEST_ROOT/personal-cli" ]
}

@test "legacy scripts run exact open-source models and publish identity metadata" {
  set_review_mode open-source
  stub_command codex 'printf "%s\n" "$@" >"$TEST_ROOT/codex-args"; cat >"$TEST_ROOT/codex-stdin"; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"codex-body"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/out.md")" = codex-body ]
  grep -Fxq -- gpt-6.1-sol "$TEST_ROOT/codex-args"
  grep -Fxq -- 'REVIEW_MODEL_RECORD={"route":"codex","model":"gpt-6.1-sol","model_observed":false}' "$TEST_ROOT/out.model"

  stub_command claude 'printf "%s\n" "$@" >"$TEST_ROOT/claude-args"; cat >"$TEST_ROOT/claude-stdin"; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"assistant","message":{"model":"claude-opus-5-5","content":[{"type":"text","text":"claude-body"}]}}'\'' '\''{"type":"result","subtype":"success","is_error":false,"result":"claude-body"}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out2"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/out2.md")" = claude-body ]
  grep -Fxq -- claude-opus-5-5 "$TEST_ROOT/claude-args"
  grep -Fxq -- 'REVIEW_MODEL_RECORD={"route":"claude","model":"claude-opus-5-5","model_observed":true}' "$TEST_ROOT/out2.model"
}

@test "author aliases are canonicalized before helper-absent routing" {
  set_review_mode open-source
  stub_command claude 'echo claude-called >>"$TEST_ROOT/route-attempts"; cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 1'
  stub_command codex 'echo codex-called >>"$TEST_ROOT/route-attempts"; exit 0'
  stub_pi_review
  REVIEW_MODEL_AUTHOR_FAMILY=sol DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ ! -e "$TEST_ROOT/route-attempts" ] || ! grep -Fxq codex-called "$TEST_ROOT/route-attempts"
  grep -Fq '"model":"github-copilot/mai-code-2"' "$TEST_ROOT/out.model"
}

@test "unknown author family stops before personal CLI routing" {
  set_review_mode open-source
  stub_command claude 'echo personal-cli-ran >>"$TEST_ROOT/personal-cli"; exit 0'
  REVIEW_MODEL_AUTHOR_FAMILY=maintainer DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 2 ]
  [ ! -e "$TEST_ROOT/personal-cli" ]
  [[ "$output" == *"unknown author family"* ]]
}

@test "automatically selected exact route returns classified 75, explicit stays terminal" {
  set_review_mode open-source
  stub_command claude 'echo attempt >>"$TEST_ROOT/claude-attempts"; cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 75'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" REVIEW_MODEL_SELECTED_MODEL=claude-opus-5-5 \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 75 ]
  : >"$TEST_ROOT/claude-attempts"
  REVIEW_MODEL_EXPLICIT_MODEL=1 DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" REVIEW_MODEL_SELECTED_MODEL=claude-opus-5-5 \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -ne 0 ]
  [ "$status" -ne 75 ]
  [ "$(wc -l <"$TEST_ROOT/claude-attempts")" -eq 1 ]
}

@test "native exit 75 without classified availability evidence is normalized terminal" {
  set_review_mode open-source
  stub_command claude 'cat >/dev/null; exit 75'
  stub_command codex 'echo codex-called >>"$TEST_ROOT/next-route"; exit 0'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/next-route" ]
}

@test "mise missing-Codex exit advances to Copilot" {
  set_review_mode open-source
  stub_command mise 'exit 127'
  stub_pi_review
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  grep -Fq '"route":"pi"' "$TEST_ROOT/out.model"
}

@test "personal CLI availability failure advances once to the next Copilot route" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"turn.failed","error":{"message":"usage limit exceeded"}}'\''; exit 1'
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    model=""
    while [ "$#" -gt 0 ]; do if [ "$1" = --model ]; then model=$2; break; fi; shift; done
    printf '\''%s\n'\'' "$model" >>"$TEST_ROOT/pi-attempts"
    bare=${model#github-copilot/}
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"fallback body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/pi-attempts")" = github-copilot/gpt-6.1-sol ]
  grep -Fq '"fallback_count":1' "$TEST_ROOT/out.model"
}

@test "signal-terminated personal CLIs never launch a fallback" {
  set_review_mode open-source
  stub_command claude 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 143'
  stub_command codex 'echo codex-called >>"$TEST_ROOT/next-route"; exit 0'
  stub_pi_review
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 143 ]
  [ ! -e "$TEST_ROOT/next-route" ]
}

@test "MAI authors preserve Claude to Codex to Copilot order" {
  set_review_mode open-source
  mkdir -p "$TEST_ROOT/tmp"
  stub_command claude 'echo claude-called >>"$TEST_ROOT/route-attempts"; cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 1'
  stub_command codex 'echo codex-called >>"$TEST_ROOT/route-attempts"; cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"turn.failed","error":{"message":"usage limit exceeded"}}'\''; exit 1'
  stub_pi_review
  TMPDIR="$TEST_ROOT/tmp" REVIEW_MODEL_AUTHOR_FAMILY=mai DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/route-attempts")" = $'claude-called\ncodex-called' ]
  grep -Fq '"model":"github-copilot/gpt-6.1-sol"' "$TEST_ROOT/out.model"
  grep -Fq '"fallback_count":2' "$TEST_ROOT/out.model"
  [ -z "$(find "$TEST_ROOT/tmp" -mindepth 1 -maxdepth 1 -print -quit)" ]
}

@test "Copilot availability failure advances to the next eligible model once" {
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    model=""
    while [ "$#" -gt 0 ]; do if [ "$1" = --model ]; then model=$2; break; fi; shift; done
    printf '\''%s\n'\'' "$model" >>"$TEST_ROOT/pi-attempts"
    bare=${model#github-copilot/}
    if [ "$bare" = gpt-6.1-sol ]; then
      printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"error\",\"errorMessage\":\"usage limit exceeded\"}}"
      exit 1
    fi
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"astra body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
  REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/pi-attempts")" = $'github-copilot/gpt-6.1-sol\ngithub-copilot/gpt-6-astra' ]
  grep -Fq '"model":"github-copilot/gpt-6-astra","model_observed":true,"fallback_count":1' "$TEST_ROOT/out.model"
}

@test "Pi nonterminal availability error cannot trigger fallback" {
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    echo prompt-attempt >>"$TEST_ROOT/pi-attempts"
    printf '\''%s\n'\'' '\''{"type":"event","errorMessage":"usage limit exceeded"}'\'' '\''{"type":"stream.incomplete"}'\''
    exit 1
  '
  REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [ "$(wc -l <"$TEST_ROOT/pi-attempts")" -eq 1 ]
}

@test "all review routes use the selected repository as their working directory" {
  set_review_mode open-source
  mkdir -p "$TEST_ROOT/caller"
  cp "$TEST_ROOT/prompt.md" "$TEST_ROOT/caller/"
  stub_command claude 'pwd >"$TEST_ROOT/claude-cwd"; cat >"$TEST_ROOT/claude-prompt"; printf '\''%s\n'\'' '\''{"type":"system","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"success","result":"body"}'\'''
  stub_command codex 'pwd >"$TEST_ROOT/codex-cwd"; cat >"$TEST_ROOT/codex-prompt"; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"body"}}'\'' '\''{"type":"turn.completed"}'\'''
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    pwd >"$TEST_ROOT/pi-cwd"
    cat >"$TEST_ROOT/pi-prompt"
    model=""
    while [ "$#" -gt 0 ]; do if [ "$1" = --model ]; then model=$2; break; fi; shift; done
    bare=${model#github-copilot/}
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
  for route in pi claude codex; do
    local args=()
    if [[ "$route" == pi ]]; then args+=(mai); fi
    (
      cd "$TEST_ROOT/caller"
      DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT=../repo PATH="$STUB_BIN:$REVIEW_BIN" \
        bash "$SKILL_DIR/scripts/$route-review.sh" "${args[@]}" prompt.md "out-$route"
    )
    [ "$(cat "$TEST_ROOT/$route-cwd")" = "$TEST_ROOT/repo" ]
    [ "$(cat "$TEST_ROOT/$route-prompt")" = 'find bugs' ]
    [ "$(cat "$TEST_ROOT/caller/out-$route.md")" = body ]
    [ ! -e "$TEST_ROOT/repo/out-$route.md" ]
  done
}

@test "Pi fallback records failure and removes raw output when writing the body or model fails" {
  mkdir -p "$TEST_ROOT/tmp"
  stub_pi_review
  for suffix in md model; do
    BLOCK_REVIEW_OUTPUT="$suffix" TMPDIR="$TEST_ROOT/tmp" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$STUB_BIN:$REVIEW_BIN" \
      run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
    [ "$status" -eq 70 ]
    [ "$(cat "$TEST_ROOT/out.exit")" = 70 ]
    [ ! -f "$TEST_ROOT/out.model" ]
    [[ "$output" != *REVIEW_MODEL_RECORD=* ]]
    [ -d "$TEST_ROOT/out.$suffix" ]
    [ -z "$(find "$TEST_ROOT/tmp" -mindepth 1 -maxdepth 1 -print -quit)" ]
    rmdir "$TEST_ROOT/out.$suffix"
  done
}

@test "Pi fallback can execute one explicitly selected model" {
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    model=""
    while [ "$#" -gt 0 ]; do if [ "$1" = --model ]; then model=$2; break; fi; shift; done
    printf '\''%s\n'\'' "$model" >>"$TEST_ROOT/pi-attempts"
    bare=${model#github-copilot/}
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"selected body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
  REVIEW_MODEL_SELECTED_MODEL=github-copilot/gpt-6-astra REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/pi-attempts")" = github-copilot/gpt-6-astra ]
}

@test "Pi tool-result availability text is not a terminal fallback" {
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    echo prompt-attempt >>"$TEST_ROOT/pi-attempts"
    printf '\''%s\n'\'' '\''{"type":"agent_end","messages":[{"role":"toolResult","errorMessage":"quota exceeded"}]}'\''
    exit 1
  '
  REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [ "$(wc -l <"$TEST_ROOT/pi-attempts")" -eq 1 ]
}

@test "Pi provider unavailable advances to the next model" {
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    model=""
    while [ "$#" -gt 0 ]; do if [ "$1" = --model ]; then model=$2; break; fi; shift; done
    printf '\''%s\n'\'' "$model" >>"$TEST_ROOT/pi-attempts"
    bare=${model#github-copilot/}
    if [ "$bare" = gpt-6.1-sol ]; then
      printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"error","errorMessage":"provider temporarily unavailable"}}'\''
      exit 1
    fi
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"astra body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
  REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  grep -Fq '"model":"github-copilot/gpt-6-astra"' "$TEST_ROOT/out.model"
}

@test "Pi auth state resets before the next Copilot candidate" {
  stub_command pi '
    if [ "$1" = auth ]; then
      while [ "$#" -gt 0 ]; do if [ "$1" = --model ]; then model=$2; break; fi; shift; done
      if [ "$model" = github-copilot/gpt-6.1-sol ]; then
        printf '\''%s\n'\'' '\''{"status":"not_ready","provider":"github-copilot"}'\''
        exit 1
      fi
      printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''
      exit 0
    fi
    model=""
    while [ "$#" -gt 0 ]; do if [ "$1" = --model ]; then model=$2; break; fi; shift; done
    bare=${model#github-copilot/}
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"astra body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
  REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  grep -Fq '"model":"github-copilot/gpt-6-astra"' "$TEST_ROOT/out.model"
}

@test "Codex malformed later event prevents availability fallback" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"turn.failed","error":{"message":"usage limit exceeded"}}'\'' '\''not-json'\''; exit 1'
  stub_command pi 'echo pi-called >>"$TEST_ROOT/next-route"; exit 0'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -ne 0 ]
  [ ! -e "$TEST_ROOT/next-route" ]
}

@test "Codex provider unavailable advances to the next route" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"turn.failed","error":{"message":"service unavailable"}}'\''; exit 1'
  stub_pi_review
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  grep -Fq '"route":"pi"' "$TEST_ROOT/out.model"
}

@test "Codex nonzero sandbox failure beats availability fallback" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"command_execution","exit_code":1,"aggregated_output":"bwrap: setting up uid map: Permission denied"}}'\'' '\''{"type":"turn.failed","error":{"message":"service unavailable"}}'\''; exit 1'
  stub_command pi 'echo pi-called >>"$TEST_ROOT/next-route"; exit 0'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 69 ]
  [ ! -e "$TEST_ROOT/next-route" ]
}

@test "personal routes do not fall back when terminal error text mixes cancellation and rate limit" {
  set_review_mode open-source
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"Request canceled after rate limit"}'\''; exit 1'
  stub_command codex 'echo codex >>"$TEST_ROOT/attempts"; printf '\''%s\n'\'' '\''{"type":"turn.failed","error":{"message":"Request canceled after rate limit"}}'\''; exit 1'
  stub_command pi 'echo pi >>"$TEST_ROOT/attempts"; exit 1'
  for route in claude codex; do
    DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" REVIEW_MODEL_AUTHOR_FAMILY=mai \
      PATH="$STUB_BIN:$REVIEW_BIN" \
      run bash "$SKILL_DIR/scripts/$route-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
    [ "$status" -eq 1 ]
    if [[ "$route" == claude ]]; then
      [ ! -e "$TEST_ROOT/attempts" ]
    else
      [ "$(cat "$TEST_ROOT/attempts")" = codex ]
    fi
  done
}

@test "Pi does not fall back when terminal error text mixes cancellation and rate limit" {
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    echo pi >>"$TEST_ROOT/attempts"
    printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"error","errorMessage":"Request canceled after rate limit"}}'\''
    exit 1
  '
  REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/pi-review.sh" mai "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [ "$(cat "$TEST_ROOT/attempts")" = pi ]
}

@test "Codex structured sandbox failure cannot produce a success record" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"command_execution","exit_code":1,"aggregated_output":"bwrap: setting up uid map: Permission denied"}}'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"could not read"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 69 ]
  [ ! -e "$TEST_ROOT/out.model" ]
}

@test "Codex quoted sandbox text does not trigger sandbox failure" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"command_execution","exit_code":0,"aggregated_output":"tests mention bwrap: setting up uid map"}}'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"The test mentions bwrap: setting up uid map"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ -e "$TEST_ROOT/out.model" ]
}

@test "Codex direct fallback requires terminal completion and a body" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"thread.started"}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -ne 0 ]
  [ ! -e "$TEST_ROOT/out.model" ]
  [[ "$output" == *"terminal completion"* ]]
}

@test "successful direct scripts support dash-prefixed output names" {
  set_review_mode open-source
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"codex-body"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  (
    cd "$TEST_ROOT"
    DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
      PATH="$STUB_BIN:$REVIEW_BIN" \
      bash "$SKILL_DIR/scripts/codex-review.sh" prompt.md -out >/dev/null
  )
  [ "$(cat "$TEST_ROOT/-out.exit")" = 0 ]
  [ "$(cat "$TEST_ROOT/-out.md")" = codex-body ]
  grep -Fxq 'REVIEW_MODEL_RECORD={"route":"codex","model":"gpt-6.1-sol","model_observed":false}' "$TEST_ROOT/-out.model"
}

@test "Claude permission denial takes precedence over provider unavailability" {
  set_review_mode open-source
  stub_command claude 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"service unavailable","permission_denials":[{"tool_name":"Read"}]}'\''; exit 1'
  stub_command codex 'echo codex-called >>"$TEST_ROOT/next-route"; exit 0'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -ne 0 ]
  [ ! -e "$TEST_ROOT/next-route" ]
  [[ "$(cat "$TEST_ROOT/out.stderr")" == *"permission denials"* ]]
}

@test "Claude provider unavailable advances to the next route" {
  set_review_mode open-source
  stub_command claude 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"service temporarily unavailable"}'\''; exit 1'
  stub_command codex 'echo should-not-run >>"$TEST_ROOT/personal-cli"; exit 0'
  stub_pi_review
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ ! -e "$TEST_ROOT/personal-cli" ]
  grep -Fq '"route":"pi"' "$TEST_ROOT/out.model"
  grep -Fq '"model":"github-copilot/mai-code-2"' "$TEST_ROOT/out.model"
}

@test "Claude later cancellation prevents availability fallback" {
  set_review_mode open-source
  stub_command claude 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\'' '\''{"type":"result","subtype":"cancelled","is_error":true,"result":"usage limit exceeded; request cancelled"}'\''; exit 1'
  stub_command codex 'echo codex-called >>"$TEST_ROOT/next-route"; exit 0'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -ne 0 ]
  [ ! -e "$TEST_ROOT/next-route" ]
}

@test "Claude mismatched identity stays hard on a cap exit" {
  set_review_mode open-source
  stub_command claude 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-other"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 75'
  stub_command codex 'echo codex-called >>"$TEST_ROOT/next-route"; exit 0'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/next-route" ]
  [[ "$(cat "$TEST_ROOT/out.stderr")" == *"model identity mismatch"* ]]
}

@test "Claude direct fallback rejects mismatched identity" {
  set_review_mode open-source
  stub_command claude 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-other"}'\'' '\''{"type":"result","subtype":"success","is_error":false,"result":"body"}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" \
    PATH="$STUB_BIN:$REVIEW_BIN" \
    run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -ne 0 ]
  [ ! -e "$TEST_ROOT/out.model" ]
  [[ "$output" == *"model identity mismatch"* ]]
}

@test "completed routed reviews are not duplicated by subagent dispatch" {
  run python3 - "$REPO_ROOT/skills/second-opinion-core/SKILL.md" "$REPO_ROOT/skills/adversarial-review/SKILL.md" "$REPO_ROOT/skills/polish-core/SKILL.md" <<'PY'
from pathlib import Path
import sys
opinion = " ".join(Path(sys.argv[1]).read_text().split())
adversarial = " ".join(Path(sys.argv[2]).read_text().split())
polish = " ".join(Path(sys.argv[3]).read_text().split())
assert "nonzero result is incomplete or blocked" in opinion
assert "helper-absent CLI route" in opinion
assert "Other nonzero results stop" in adversarial
assert "do not dispatch a replacement subagent" in polish
PY
  [ "$status" -eq 0 ]
}

@test "review docs distinguish the prompt input from the review output" {
  for doc in references/review-model-routing.md skills/cold-read/SKILL.md skills/second-opinion-core/SKILL.md; do
    grep -Eq '`--prompt-file` is the input' "$REPO_ROOT/$doc"
    grep -Eq '`--body-file` is the output' "$REPO_ROOT/$doc"
  done
}

@test "review workflows consume the shared ordered routing contract" {
  for skill in second-opinion-core adversarial-review cold-read pr-closeout polish-core; do
    run python3 - "$REPO_ROOT/skills/$skill/SKILL.md" <<'PY'
from pathlib import Path
import sys
text = Path(sys.argv[1]).read_text()
assert "review-model-routing.md" in text, sys.argv[1]
assert "actual" in text.lower() or "resolved model" in text.lower(), sys.argv[1]
PY
    [ "$status" -eq 0 ]
  done
  run python3 - "$REPO_ROOT/references/review-model-routing.md" <<'PY'
from pathlib import Path
import sys
text = " ".join(Path(sys.argv[1]).read_text().split())
for phrase in (
  "open-source", "microsoft", "Claude Opus 5.5", "GPT-6.1 Sol", "GPT-6 Astra",
  "MAI-Code-2", "GitHub Copilot", "model_observed", "DOTFILES", "review-model",
  "automatically selected exact CLI route", "missing executable (`127`)",
  "unavailability (`75`), not a raw provider exit `75`", "Explicit model failures",
):
    assert phrase in text, phrase
PY
  [ "$status" -eq 0 ]

  local skill
  for skill in second-opinion-core polish-core; do
    grep -Fq 'review-model-routing.md#helper-absent-fallback' "$REPO_ROOT/skills/$skill/SKILL.md"
  done
  run rg -n 'gpt-6(-astra|\.1-sol)|GPT-6\.1 Sol|GPT-6 Astra|subagent_type: (inspector|deep|review)' \
    "$REPO_ROOT/skills/second-opinion-core/SKILL.md"
  [ "$status" -eq 1 ]
}
