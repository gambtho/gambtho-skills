#!/usr/bin/env bats

load test_helper

setup() {
  setup_package_test
  unset LANES_GATEWAY_REVIEW_ROUTE
  REVIEW_MODEL="$REPO_ROOT/skills/lane-coordinator/scripts/review-model"
  ROUTES="$REPO_ROOT/skills/lane-coordinator/scripts/review-models.json"
  TEST_REPO="$TEST_ROOT/repo"
  mkdir -p "$TEST_REPO"
  git -C "$TEST_REPO" init -q
  git -C "$TEST_REPO" config user.email test@example.invalid
  git -C "$TEST_REPO" config user.name Test
  git -C "$TEST_REPO" commit --allow-empty -qm initial
  printf '%s\n' 'review this change' >"$TEST_ROOT/prompt.md"
}

set_repo_policy() {
  printf '%s\n' "$1" >"$TEST_REPO/.review-model.json"
  git -C "$TEST_REPO" add .review-model.json
  git -C "$TEST_REPO" commit -qm policy
  git -C "$TEST_REPO" update-ref refs/remotes/origin/main HEAD
  git -C "$TEST_REPO" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
}

resolve_routes() {
  local author=$1 mode="" args=()
  shift
  while [ "$#" -gt 0 ]; do
    if [ "$1" = --mode ]; then
      mode=$2
      shift 2
    else
      args+=("$1")
      shift
    fi
  done
  if [ -n "$mode" ]; then
    set_repo_policy "{\"mode\":\"$mode\"}"
  fi
  run "$REVIEW_MODEL" resolve \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family "$author" \
    "${args[@]}"
}

stub_pi() {
  local review_body=$1
  stub_command pi "if [ \"\$1\" = auth ]; then
  printf '%s\\n' '{\"status\":\"ready\",\"provider\":\"github-copilot\"}'
  exit 0
fi
$review_body"
}

write_fake_pi() {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"private review body"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\'''
}

@test "review resolver preserves open-source order after family filtering" {
  resolve_routes gpt --mode open-source
  [ "$status" -eq 0 ]
  run jq -c '[.[] | [.route,.model,.family]]' <<<"$output"
  [ "$status" -eq 0 ]
  [ "$output" = '[["claude","claude-opus-5-5","claude"],["pi","github-copilot/mai-code-2","mai"]]' ]
}

@test "human authors leave the complete route order eligible" {
  resolve_routes human --mode open-source
  [ "$status" -eq 0 ]
  run jq -e 'length == 5 and .[0].route == "claude" and .[4].route == "pi"' <<<"$output"
  [ "$status" -eq 0 ]
}

@test "unknown author aliases are not matched by substring" {
  resolve_routes maintainer --mode open-source
  [ "$status" -eq 2 ]
  [[ "$output" == *"unknown author/model family"* ]]
}

@test "model aliases normalize to the route family" {
  resolve_routes gpt-6-astra --mode microsoft
  [ "$status" -eq 0 ]
  run jq -e 'length == 1 and .[0].family == "mai"' <<<"$output"
  [ "$status" -eq 0 ]
}

@test "new prefixed model IDs normalize without adding aliases" {
  resolve_routes claude-fable-5-2 --mode open-source
  [ "$status" -eq 0 ]
  run jq -e 'all(.[]; .family != "claude") and .[0].route == "codex"' <<<"$output"
  [ "$status" -eq 0 ]
  resolve_routes gpt-6.2
  [ "$status" -eq 0 ]
  run jq -e 'all(.[]; .family != "gpt") and .[0].route == "claude"' <<<"$output"
  [ "$status" -eq 0 ]
}

@test "review resolver starts Claude authors at Codex" {
  resolve_routes claude --mode open-source
  [ "$status" -eq 0 ]
  run jq -r '.[0] | [.route,.model] | @tsv' <<<"$output"
  [ "$status" -eq 0 ]
  [ "$output" = $'codex\tgpt-6.1-sol' ]
}

@test "missing mode defaults to Microsoft and never includes personal CLIs" {
  resolve_routes gpt
  [ "$status" -eq 0 ]
  run jq -e '
    length == 1
    and .[0].route == "pi"
    and .[0].model == "github-copilot/mai-code-2"
    and ([.[].route] | all(. == "pi"))
  ' <<<"$output"
  [ "$status" -eq 0 ]
}

@test "a gateway grant with no review route never probes worker credentials" {
  export LANES_GATEWAY_REVIEW_ROUTE=
  set_repo_policy '{"mode":"open-source"}'
  stub_command pi 'touch "$TEST_ROOT/probed"; exit 1'
  stub_command claude 'touch "$TEST_ROOT/probed"; exit 1'
  run "$REVIEW_MODEL" run \
    --repo-root "$TEST_REPO" --author-family gpt \
    --prompt-file "$TEST_ROOT/prompt.md" --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"no eligible review routes"* ]]
  [ ! -e "$TEST_ROOT/probed" ]
  [ ! -e "$TEST_ROOT/review.md" ]
}

@test "gateway grants require the review profile and a matching, independent family" {
  local model label author profile mode expected
  while read -r model label author profile mode expected; do
    if [[ "$mode" == open-source && ! -e "$TEST_REPO/.review-model.json" ]]; then
      set_repo_policy '{"mode":"open-source"}'
    fi
    export LANES_GATEWAY_REVIEW_ROUTE="{\"model\":\"$model\",\"family\":\"$label\"}"
    run "$REVIEW_MODEL" resolve --repo-root "$TEST_REPO" --author-family "$author" --profile "$profile" --mode "$mode"
    if [[ "$expected" == reject ]]; then
      [ "$status" -eq 2 ]
      [[ "$output" == *"no eligible $profile routes"* ]]
    else
      [ "$status" -eq 0 ]
      jq -e --arg model "$model" --arg family "$expected" '
        [.[] | [.id,.route,.provider,.model,.family,.profiles]] ==
        [[$model,"pi","lanes-gateway",("lanes-gateway/" + $model),$family,["review"]]]
      ' <<<"$output"
    fi
  done <<'CASES'
mai-code-2       mai       sol              review    microsoft   mai
mai-code-2-flash mai       gpt              review    microsoft   mai
mai-code-2-flash microsoft gpt              review    microsoft   mai
mai-code-2-flash microsoft gpt              cold-read microsoft   reject
gpt-6.1-sol      gpt       mai-code-2-flash review    microsoft   gpt
mai-code-2-flash unknown   gpt              review    microsoft   reject
gpt-6.1-sol      mai       gpt              review    microsoft   reject
mai-code-2       mai       gpt              review    open-source mai
mai-code-2       microsoft mai-code-2-flash review    open-source reject
CASES
}

@test "a mislabeled configured route cannot bypass author independence" {
  jq '.modes.microsoft[0].family = "mai"' "$ROUTES" >"$TEST_ROOT/mislabeled.json"
  run "$REVIEW_MODEL" resolve --repo-root "$TEST_REPO" --author-family gpt --config "$TEST_ROOT/mislabeled.json"
  [ "$status" -eq 2 ]
  [[ "$output" == *"model does not match its family"* ]]
}

@test "gateway review refuses malformed grants" {
  for grant in '{' '{"model":"mai-code-2-flash"}' \
    '{"model":"mai-code-2-flash","family":"mai","extra":true}' \
    '{"model":["mai-code-2-flash"],"family":"mai"}' \
    '{"model":"mai-code-2-flash","family":null}'; do
    export LANES_GATEWAY_REVIEW_ROUTE="$grant"
    resolve_routes gpt
    [ "$status" -ne 0 ]
    [[ "$output" == *"invalid gateway review route"* ]]
  done
}

@test "gateway review checks Pi gateway readiness and requires matching model evidence" {
  export LANES_GATEWAY_REVIEW_ROUTE='{"model":"mai-code-2-flash","family":"microsoft"}'
  export GATEWAY_RESPONSE_PROVIDER=lanes-gateway GATEWAY_RESPONSE_MODEL=mai-code-2-flash
  stub_command pi '
    if [ "$1" = auth ]; then
      [ "$*" = "auth check --provider lanes-gateway --model lanes-gateway/mai-code-2-flash --json --no-refresh" ] || exit 1
      echo '\''{"status":"ready","provider":"lanes-gateway"}'\''
      exit 0
    fi
    [[ " $* " == *" --provider lanes-gateway --model lanes-gateway/mai-code-2-flash "* ]] || exit 1
    printf '\''{"type":"message_end","message":{"role":"assistant","content":"gateway review","provider":"%s","model":"%s","stopReason":"stop"}}\n'\'' "$GATEWAY_RESPONSE_PROVIDER" "$GATEWAY_RESPONSE_MODEL"
  '
  local args=(run --repo-root "$TEST_REPO" --author-family gpt
    --prompt-file "$TEST_ROOT/prompt.md" --body-file "$TEST_ROOT/review.md")
  run "$REVIEW_MODEL" "${args[@]}"
  [ "$status" -eq 0 ]
  run jq -e '.provider == "lanes-gateway" and .model == "lanes-gateway/mai-code-2-flash"
    and .family == "mai" and .model_observed == true and .fallback_count == 0' <<<"${output#REVIEW_MODEL_RECORD=}"
  [ "$status" -eq 0 ]
  [ "$(<"$TEST_ROOT/review.md")" = "gateway review" ]

  export GATEWAY_RESPONSE_MODEL=mai-code-2
  run "$REVIEW_MODEL" "${args[@]}"
  [ "$status" -eq 70 ]
  [[ "$output" == *"actual model did not match"* ]]

  export GATEWAY_RESPONSE_PROVIDER=github-copilot GATEWAY_RESPONSE_MODEL=mai-code-2-flash
  run "$REVIEW_MODEL" "${args[@]}"
  [ "$status" -eq 70 ]
  [[ "$output" == *"actual model did not match"* ]]
  [ "$(<"$TEST_ROOT/review.md")" = "gateway review" ]
}

@test "unavailable gateway review never probes a worker route" {
  export LANES_GATEWAY_REVIEW_ROUTE='{"model":"mai-code-2-flash","family":"mai"}'
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'touch "$TEST_ROOT/probed"; exit 1'
  stub_command pi '
    if [ "$*" = "auth check --provider lanes-gateway --model lanes-gateway/mai-code-2-flash --json --no-refresh" ]; then
      echo '\''{"status":"not_ready","provider":"lanes-gateway"}'\''
    else
      touch "$TEST_ROOT/probed"
    fi
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --repo-root "$TEST_REPO" --author-family gpt \
    --prompt-file "$TEST_ROOT/prompt.md" --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"all eligible routes unavailable"* ]]
  [ ! -e "$TEST_ROOT/probed" ]
  [ ! -e "$TEST_ROOT/review.md" ]
}

@test "repository root must be a Git worktree root" {
  run "$REVIEW_MODEL" resolve \
    --config "$ROUTES" \
    --repo-root "$TEST_ROOT/missing" \
    --author-family gpt
  [ "$status" -ne 0 ]
  [[ "$output" == *"not an existing Git worktree root"* ]]

  mkdir -p "$TEST_REPO/subdir"
  run "$REVIEW_MODEL" resolve \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO/subdir" \
    --author-family gpt
  [ "$status" -ne 0 ]
  [[ "$output" == *"not an existing Git worktree root"* ]]

  mkdir -p "$TEST_ROOT/plain"
  GIT_CEILING_DIRECTORIES="$TEST_ROOT" run "$REVIEW_MODEL" resolve \
    --config "$ROUTES" \
    --repo-root "$TEST_ROOT/plain" \
    --author-family claude
  [ "$status" -eq 2 ]
  [[ "$output" == *"not an existing Git worktree root"* ]]
}

@test "route config prevents cold-read from using personal CLIs" {
  jq '.modes["open-source"][0].profiles += ["cold-read"]' "$ROUTES" >"$TEST_ROOT/routes.json"
  resolve_routes human --config "$TEST_ROOT/routes.json" --mode open-source --profile cold-read
  [ "$status" -ne 0 ]
  [[ "$output" == *"cold-read route must use Pi"* ]]
}

@test "route config requires fully qualified Copilot model IDs" {
  jq '.modes["microsoft"][0].model = "gpt-6.1-sol"' "$ROUTES" >"$TEST_ROOT/routes.json"
  resolve_routes human --config "$TEST_ROOT/routes.json" --mode microsoft
  [ "$status" -ne 0 ]
  [[ "$output" == *"qualified github-copilot model"* ]]
}

@test "route config reports non-string route fields as configuration errors" {
  jq '.modes["microsoft"][0].family = []' "$ROUTES" >"$TEST_ROOT/routes.json"
  resolve_routes human --config "$TEST_ROOT/routes.json" --mode microsoft
  [ "$status" -ne 0 ]
  [[ "$output" == *"empty or non-string field"* ]]
  [[ "$output" != *"TypeError"* ]]
}

@test "CLI mode cannot override the repository declaration" {
  set_repo_policy '{"mode":"microsoft"}'
  printf '%s\n' '{"mode":"open-source"}' >"$TEST_REPO/.review-model.json"
  stub_command claude 'echo personal-cli >>"$TEST_ROOT/personal-cli-probes"; exit 0'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --mode open-source \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -ne 0 ]
  [ ! -e "$TEST_ROOT/personal-cli-probes" ]
  [[ "$output" == *"does not match repository mode"* ]]
}

@test "review policy comes from the trusted merge-base, not the feature branch" {
  local policy_repo="$TEST_ROOT/policy-repo"
  mkdir -p "$policy_repo"
  git -C "$policy_repo" init -q
  git -C "$policy_repo" config user.email test@example.invalid
  git -C "$policy_repo" config user.name Test
  printf '%s\n' '{"mode":"microsoft"}' >"$policy_repo/.review-model.json"
  git -C "$policy_repo" add .review-model.json
  git -C "$policy_repo" commit -qm base-policy
  git -C "$policy_repo" update-ref refs/remotes/origin/main HEAD
  git -C "$policy_repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
  printf '%s\n' '{"mode":"open-source"}' >"$policy_repo/.review-model.json"
  git -C "$policy_repo" commit -qam feature-policy

  run "$REVIEW_MODEL" resolve \
    --config "$ROUTES" \
    --repo-root "$policy_repo" \
    --mode microsoft \
    --author-family human
  [ "$status" -eq 0 ]
  run jq -e 'length == 3 and ([.[].route] | all(. == "pi"))' <<<"$output"
  [ "$status" -eq 0 ]
}

@test "an unrelated origin ref fails closed to Microsoft policy" {
  local policy_repo="$TEST_ROOT/policy-repo"
  mkdir -p "$policy_repo"
  git -C "$policy_repo" init -q
  git -C "$policy_repo" config user.email test@example.invalid
  git -C "$policy_repo" config user.name Test
  printf '%s\n' '{"mode":"open-source"}' >"$policy_repo/.review-model.json"
  git -C "$policy_repo" add .review-model.json
  git -C "$policy_repo" commit -qm feature-policy
  tree=$(git -C "$policy_repo" mktree </dev/null)
  unrelated=$(printf 'unrelated\n' | GIT_AUTHOR_NAME=Test GIT_AUTHOR_EMAIL=test@example.invalid GIT_COMMITTER_NAME=Test GIT_COMMITTER_EMAIL=test@example.invalid git -C "$policy_repo" commit-tree "$tree")
  git -C "$policy_repo" update-ref refs/remotes/origin/main "$unrelated"
  git -C "$policy_repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main

  run "$REVIEW_MODEL" resolve \
    --config "$ROUTES" \
    --repo-root "$policy_repo" \
    --author-family human
  [ "$status" -eq 0 ]
  run jq -e 'length == 3 and ([.[].route] | all(. == "pi"))' <<<"$output"
  [ "$status" -eq 0 ]
}

@test "an empty committed policy is malformed, not absent" {
  local policy_repo="$TEST_ROOT/policy-repo"
  mkdir -p "$policy_repo"
  git -C "$policy_repo" init -q
  git -C "$policy_repo" config user.email test@example.invalid
  git -C "$policy_repo" config user.name Test
  : >"$policy_repo/.review-model.json"
  git -C "$policy_repo" add .review-model.json
  git -C "$policy_repo" commit -qm empty-policy
  git -C "$policy_repo" update-ref refs/remotes/origin/main HEAD
  git -C "$policy_repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main

  run "$REVIEW_MODEL" resolve \
    --config "$ROUTES" \
    --repo-root "$policy_repo" \
    --author-family human
  [ "$status" -ne 0 ]
  [[ "$output" == *"invalid JSON"* ]]
}

@test "invalid repository mode fails before probing an executable" {
  set_repo_policy '{"mode":"other"}'
  stub_command pi 'echo probed >>"$TEST_ROOT/probed"; exit 0'
  resolve_routes gpt
  [ "$status" -ne 0 ]
  [[ "$output" == *"unknown review mode"* ]]
  [ ! -e "$TEST_ROOT/probed" ]
}

@test "cap failure falls back to the next eligible route and reports the model" {
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 1'
  stub_command codex 'printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"private review body"}}'\'' '\''{"type":"turn.completed","usage":{"input_tokens":1}}'\'''
  set_repo_policy '{"mode":"open-source"}'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/review.md")" = "private review body" ]
  record_line="${output##*$'\n'}"
  [[ "$record_line" == REVIEW_MODEL_RECORD=* ]]
  record="${record_line#REVIEW_MODEL_RECORD=}"
  run jq -e '.model == "gpt-6.1-sol" and .route == "codex" and .fallback_count == 1 and .model_observed == false and .complete == true' <<<"$record"
  [ "$status" -eq 0 ]
}

@test "Claude model mismatch is hard even on an availability error" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude '
    printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"gpt-other"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''
    exit 1
  '
  stub_command codex 'echo wrong-fallback >>"$TEST_ROOT/fallback-probe"; exit 0'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/fallback-probe" ]
  [[ "$output" == *"actual model did not match"* ]]
}

@test "Claude permission denial beats availability fallback" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded","permission_denials":[{"tool_name":"Read"}]}'\''; exit 1'
  stub_command codex 'echo wrong-fallback >>"$TEST_ROOT/fallback-probe"; exit 0'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/fallback-probe" ]
  [[ "$output" == *"permission denials"* ]]
}

@test "Claude structured error arrays fall back" {
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"errors":["usage limit exceeded"]}'\''; exit 1'
  stub_command codex 'printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"fallback body"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  set_repo_policy '{"mode":"open-source"}'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  record_line="${output##*$'\n'}"
  record="${record_line#REVIEW_MODEL_RECORD=}"
  run jq -e '.route == "codex" and .fallback_count == 1' <<<"$record"
  [ "$status" -eq 0 ]
}

@test "Claude ignores stale availability errors from an incomplete stream" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"error","message":"rate limit retry"}'\'' '\''{"type":"stream.incomplete"}'\''; exit 1'
  stub_command codex 'echo wrong-fallback >>"$TEST_ROOT/fallback-probe"; exit 0'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/fallback-probe" ]
  [[ "$output" == *"did not complete successfully"* ]]
}

@test "Claude login absence falls back through its structured error" {
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"Invalid API key. Please run /login"}'\''; exit 1'
  stub_command codex 'printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"fallback body"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  set_repo_policy '{"mode":"open-source"}'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  record_line="${output##*$'\n'}"
  record="${record_line#REVIEW_MODEL_RECORD=}"
  run jq -e '.route == "codex" and .fallback_count == 1' <<<"$record"
  [ "$status" -eq 0 ]
}

@test "Codex terminal failure falls back from its structured error" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 1'
  stub_command codex 'printf '\''%s\n'\'' '\''{"type":"turn.failed","error":{"message":"usage limit exceeded"}}'\''; exit 1'
  write_fake_pi
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  record_line="${output##*$'\n'}"
  record="${record_line#REVIEW_MODEL_RECORD=}"
  run jq -e '.route == "pi" and .fallback_count == 2' <<<"$record"
  [ "$status" -eq 0 ]
}

@test "Codex ignores an earlier retry error when the terminal event is hard failure" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 1'
  stub_command codex 'printf '\''%s\n'\'' '\''{"type":"error","message":"rate limit retry"}'\'' '\''{"type":"stream.incomplete"}'\''; exit 1'
  stub_command pi 'echo wrong-fallback >>"$TEST_ROOT/fallback-probe"; exit 0'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/fallback-probe" ]
  [[ "$output" == *"completed terminal turn"* ]]
}

@test "review prompt forbids outside-repository credential reads" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"usage limit exceeded"}'\''; exit 1'
  stub_command codex '
    cat >"$TEST_ROOT/codex-prompt"
    printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"body"}}'\'' '\''{"type":"turn.completed","usage":{}}'\''
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  run cat "$TEST_ROOT/codex-prompt"
  [[ "$output" == *"Do not read files outside the repository root"* ]]
  [[ "$output" == *"Never read or repeat credentials"* ]]
  [[ "$output" == *"review this change"* ]]
}

@test "missing first executable falls back without attempting it" {
  stub_command codex 'printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"fallback body"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  set_repo_policy '{"mode":"open-source"}'
  local isolated="$TEST_ROOT/isolated-bin"
  mkdir -p "$isolated"
  ln -s "$(command -v python3)" "$isolated/python3"
  ln -s "$(command -v bash)" "$isolated/bash"
  ln -s "$(command -v git)" "$isolated/git"
  cp "$STUB_BIN/codex" "$isolated/codex"
  PATH="$isolated" run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  record_line="${output##*$'\n'}"
  [[ "$record_line" == REVIEW_MODEL_RECORD=* ]]
  record="${record_line#REVIEW_MODEL_RECORD=}"
  run jq -e '.route == "codex" and .model == "gpt-6.1-sol" and .fallback_count == 1' <<<"$record"
  [ "$status" -eq 0 ]
}

@test "cap-looking stderr cannot turn malformed output into fallback" {
  stub_pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready"}'\''; exit 0; fi
    while [ "$#" -gt 0 ]; do
      if [ "$1" = --model ]; then printf '\''%s\n'\'' "$2" >>"$TEST_ROOT/pi-attempts"; fi
      shift
    done
    printf '\''%s\n'\'' '\''not structured json'\''
    echo '\''usage limit exceeded'\'' >&2
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ "$(cat "$TEST_ROOT/pi-attempts")" = "github-copilot/gpt-6.1-sol" ]
  [ "$(wc -l <"$TEST_ROOT/pi-attempts")" -eq 1 ]
  [[ "$output" == *"malformed Pi output"* ]]
}

@test "non-string Pi text in a terminal reply fails without falling back" {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"body"},{"type":"text","text":null}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\'''
  run "$REVIEW_MODEL" run --repo-root "$TEST_REPO" --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"malformed Pi text content"* ]]
  [[ "$output" != *"trying next route"* ]]
  [[ "$output" != *REVIEW_MODEL_RECORD=* ]]
  [ ! -e "$TEST_ROOT/review.md" ]
}

@test "nonzero completed output never falls back on stderr text" {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"body"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\''; echo '\''usage limit exceeded'\'' >&2; exit 1'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"review process exited nonzero"* ]]
  [[ "$output" != *"trying next route"* ]]
}

@test "Pi preflight auth failure falls back without sending a prompt" {
  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"not_ready","provider":"github-copilot","reason":"credentials_not_configured"}'\''
      exit 1
    fi
    echo prompt-sent >>"$TEST_ROOT/pi-prompt-probes"
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/pi-prompt-probes" ]
  [[ "$output" == *"all eligible routes unavailable"* ]]
}

@test "Pi preflight exit and provider must agree with readiness" {
  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"ready","provider":"openai"}'\''
      exit 1
    fi
    echo prompt-sent >>"$TEST_ROOT/pi-prompt-probes"
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/pi-prompt-probes" ]
  [[ "$output" == *"preflight"* ]]
}

@test "Pi negative preflight with the wrong provider is a hard stop" {
  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"not_ready","provider":"openai"}'\''
      exit 1
    fi
    echo prompt-sent >>"$TEST_ROOT/pi-prompt-probes"
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ ! -e "$TEST_ROOT/pi-prompt-probes" ]
  [[ "$output" == *"preflight result is inconsistent"* ]]
}

@test "Pi terminal error reports an unavailable provider for fallback" {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"error","errorMessage":"usage limit exceeded"}}'\''; exit 1'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"trying next route"* ]]
  [[ "$output" != *"REVIEW_MODEL_RECORD"* ]]
}

@test "Pi authentication failure before an assistant message falls back" {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"agent_end","messages":[{"role":"assistant","stopReason":"error","errorMessage":"No API key found; authentication required"}]}'\''; exit 1'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"all eligible routes unavailable"* ]]
}

@test "aborted Pi turn never inherits an earlier availability error" {
  stub_command pi '
    if [ "$1" = auth ]; then printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''; exit 0; fi
    while [ "$#" -gt 0 ]; do
      if [ "$1" = --model ]; then printf '\''%s\n'\'' "$2" >>"$TEST_ROOT/pi-attempts"; fi
      shift
    done
    printf '\''%s\n'\'' '\''{"type":"error","message":"rate limit retry"}'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"aborted"}}'\''
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ "$(cat "$TEST_ROOT/pi-attempts")" = "github-copilot/gpt-6.1-sol" ]
  [ "$(wc -l <"$TEST_ROOT/pi-attempts")" -eq 1 ]
  [[ "$output" == *"Pi stopped with aborted"* ]]
}

@test "Pi assistant cancellation wins over agent availability error" {
  stub_pi '
    printf '\''%s\n'\'' '\''{"type":"agent_end","errorMessage":"rate limit exceeded","messages":[{"role":"assistant","content":[],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"aborted"}]}'\''
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"Pi stopped with aborted"* ]]
  [[ "$output" != *"trying next route"* ]]
}

@test "Pi agent terminal error supersedes a successful assistant message" {
  stub_pi '
    printf '\''%s\n'\'' '\''{"type":"agent_end","errorMessage":"usage limit exceeded","messages":[{"role":"assistant","content":[{"type":"text","text":"body"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}]}'\''
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"trying next route"* ]]
  [[ "$output" != *"REVIEW_MODEL_RECORD"* ]]
}

@test "Pi empty terminal agent outcome supersedes an earlier assistant success" {
  stub_pi '
    printf '\''%s\n'\'' \
      '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"body"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\'' \
      '\''{"type":"agent_end","aborted":true,"messages":[]}'\''
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"Pi stopped with aborted"* ]]
}

@test "Pi empty terminal error preserves an earlier cancellation" {
  stub_pi '
    printf '\''%s\n'\'' \
      '\''{"type":"message_end","message":{"role":"assistant","content":[],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"aborted"}}'\'' \
      '\''{"type":"agent_end","errorMessage":"usage limit exceeded","messages":[]}'\''
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"Pi stopped with aborted"* ]]
  [[ "$output" != *"trying next route"* ]]
}

@test "Pi terminal agent outcome supersedes an earlier assistant success" {
  stub_pi '
    printf '\''%s\n'\'' \
      '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"body"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\'' \
      '\''{"type":"agent_end","aborted":true,"messages":[{"role":"assistant","content":[],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"aborted"}]}'\''
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"Pi stopped with aborted"* ]]
}

@test "Pi ignores stale availability errors from an incomplete stream" {
  stub_pi '
    while [ "$#" -gt 0 ]; do
      if [ "$1" = --model ]; then printf '\''%s\n'\'' "$2" >>"$TEST_ROOT/pi-attempts"; fi
      shift
    done
    printf '\''%s\n'\'' '\''{"type":"error","message":"rate limit retry"}'\'' '\''{"type":"stream.incomplete"}'\''
    exit 1
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ "$(wc -l <"$TEST_ROOT/pi-attempts")" -eq 1 ]
  [[ "$output" == *"missing Pi completion event"* ]]
}

@test "Pi model mismatch is hard even when the turn reports a cap" {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[],"provider":"openai","model":"gpt-6.1-sol","stopReason":"error","errorMessage":"rate limit exceeded"}}'\''; exit 1'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"actual model did not match"* ]]
  [[ "$output" != *"trying next route"* ]]
}

@test "Pi requires an exact provider and model identity" {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"body"}],"provider":"openai","model":"gpt-6.1-sol","stopReason":"stop"}}'\'''
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"actual model did not match"* ]]
}

@test "Microsoft mode never probes Claude or Codex" {
  stub_command claude 'echo claude >>"$TEST_ROOT/personal-cli-probes"; exit 0'
  stub_command codex 'echo codex >>"$TEST_ROOT/personal-cli-probes"; exit 0'
  write_fake_pi
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family claude \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  [ ! -e "$TEST_ROOT/personal-cli-probes" ]
  [[ "$output" == REVIEW_MODEL_RECORD=* ]]
}

@test "Claude review uses only read tools and an empty strict MCP config" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude '
    printf '\''%s\n'\'' "$@" >"$TEST_ROOT/claude-args"
    config=""
    while [ "$#" -gt 0 ]; do
      if [ "$1" = --mcp-config ]; then config=$2; fi
      shift
    done
    [ -n "$config" ] && cat "$config" >"$TEST_ROOT/mcp.json"
    printf '\''%s\n'\'' \
      '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' \
      '\''{"type":"assistant","message":{"model":"claude-opus-5-5","content":[{"type":"text","text":"private review body"}]}}'\'' \
      '\''{"type":"result","subtype":"success","is_error":false,"result":"private review body"}'\''
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  run cat "$TEST_ROOT/claude-args"
  [[ "$output" == *"--restricted"* ]]
  [[ "$output" == *"--safe-mode"* ]]
  [[ "$output" == *"--strict-mcp-config"* ]]
  [[ "$output" == *"--mcp-config"* ]]
  [[ "$output" == *"Read,Grep,Glob"* ]]
  [[ "$output" == *"stream-json"* ]]
  [[ "$output" == *"--verbose"* ]]
  [ ! -e "$TEST_ROOT/personal-cli-probes" ]
  run jq -e '.mcpServers == {}' "$TEST_ROOT/mcp.json"
  [ "$status" -eq 0 ]
}

@test "Claude permission denial is never accepted as a completed review" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"assistant","message":{"model":"claude-opus-5-5","content":[{"type":"text","text":"partial"}]}}'\'' '\''{"type":"result","subtype":"success","is_error":false,"result":"partial","permission_denials":[{"tool_name":"Read"}]}'\'''
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"permission denials"* ]]
}

@test "an exhausted eligible set is incomplete without overwriting the body" {
  cat >"$TEST_ROOT/routes.json" <<'JSON'
{"version":1,"default_mode":"microsoft","modes":{"open-source":[{"id":"gpt","family":"gpt","route":"pi","executable":"pi","provider":"github-copilot","model":"github-copilot/gpt-6.1-sol","profiles":["review"]}],"microsoft":[{"id":"gpt","family":"gpt","route":"pi","executable":"pi","provider":"github-copilot","model":"github-copilot/gpt-6.1-sol","profiles":["review"]}]}}
JSON
  printf '%s\n' 'prior private evidence' >"$TEST_ROOT/review.md"
  run "$REVIEW_MODEL" run \
    --config "$TEST_ROOT/routes.json" \
    --repo-root "$TEST_REPO" \
    --author-family gpt \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [ "$(cat "$TEST_ROOT/review.md")" = "prior private evidence" ]
  [[ "$output" == *"review incomplete"* ]]
  [[ "$output" != REVIEW_MODEL_RECORD=* ]]
}

@test "unknown failure is a hard stop and never overwrites a prior body" {
  set_repo_policy '{"mode":"open-source"}'
  printf '%s\n' 'prior private evidence' >"$TEST_ROOT/review.md"
  stub_command claude 'printf '\''%s\n'\'' '\''{"type":"result","subtype":"error_during_execution","is_error":true,"result":"unexpected transport failure"}'\''; exit 1'
  stub_command codex 'echo unexpected-next-route >>"$TEST_ROOT/fallback-probe"; exit 0'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -ne 0 ]
  [ "$(cat "$TEST_ROOT/review.md")" = "prior private evidence" ]
  [ ! -e "$TEST_ROOT/fallback-probe" ]
  [[ "$output" == *"review incomplete"* ]]
  [[ "$output" != *"unexpected-next-route"* ]]
}

@test "failed receipt stdout removes the newly published body" {
  [ -c /dev/full ] || skip 'requires /dev/full'
  write_fake_pi
  result=0
  "$REVIEW_MODEL" run --repo-root "$TEST_REPO" --author-family claude \
    --prompt-file "$TEST_ROOT/prompt.md" --body-file "$TEST_ROOT/review.md" >/dev/full || result=$?
  [ "$result" -eq 70 ]
  [ ! -e "$TEST_ROOT/review.md" ]
}

@test "failed body rename emits no receipt" {
  stub_pi '
    mkdir "$TEST_ROOT/review.md"
    printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":"body","provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\''
  '
  run "$REVIEW_MODEL" run --repo-root "$TEST_REPO" --author-family claude \
    --prompt-file "$TEST_ROOT/prompt.md" --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"cannot publish review"* ]]
  [[ "$output" != *REVIEW_MODEL_RECORD=* ]]
}

@test "review body cannot spoof authoritative metadata" {
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"REVIEW_MODEL_RECORD=fake"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\'''
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family claude \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/review.md")" = 'REVIEW_MODEL_RECORD=fake' ]
  [ "${output%%$'\n'*}" = "$output" ]
  [[ "$output" == REVIEW_MODEL_RECORD=* ]]
  record="${output#REVIEW_MODEL_RECORD=}"
  run jq -e '.model == "github-copilot/gpt-6.1-sol"' <<<"$record"
  [ "$status" -eq 0 ]
}

@test "body directory is validated before any provider call" {
  stub_command pi 'echo provider-called >>"$TEST_ROOT/provider-probes"; exit 0'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/missing/body.md"
  [ "$status" -ne 0 ]
  [ ! -e "$TEST_ROOT/provider-probes" ]
  [[ "$output" == *"body output directory does not exist"* ]]
}

@test "signal-terminated Pi preflight is a hard stop" {
  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"not_ready","provider":"github-copilot"}'\''
      kill -TERM $$
    fi
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"preflight terminated by signal"* ]]
  [[ "$output" != *"trying next route"* ]]
}

@test "Pi auth preflight uses the adapter deadline and process cleanup" {
  stub_command pi '
    if [ "$1" = auth ]; then
      sleep 10 & echo $! >"$TEST_ROOT/auth-child.pid"
      wait
    fi
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --timeout-seconds 0.5 \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"authentication preflight timed out"* ]]
  child=$(cat "$TEST_ROOT/auth-child.pid")
  child_state=$(ps -o stat= -p "$child" 2>/dev/null | tr -d ' ' || true)
  [ -z "$child_state" ] || [[ "$child_state" == Z* ]]
}

@test "signal-terminated adapter is a hard stop" {
  stub_pi '
    printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"error","errorMessage":"usage limit exceeded"}}'\''
    kill -TERM $$
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"terminated by signal"* ]]
  [[ "$output" != *"trying next route"* ]]
}

@test "adapter timeout is a bounded hard stop" {
  stub_pi 'sleep 10 & echo $! >"$TEST_ROOT/adapter-child.pid"; wait'
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --timeout-seconds 0.5 \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"timed out"* ]]
  child=$(cat "$TEST_ROOT/adapter-child.pid")
  child_state=""
  for _ in 1 2 3 4 5; do
    child_state=$(ps -o stat= -p "$child" 2>/dev/null | tr -d ' ' || true)
    [ -z "$child_state" ] || [[ "$child_state" == Z* ]] && break
    sleep 0.1
  done
  [ -z "$child_state" ] || [[ "$child_state" == Z* ]]
}

@test "launcher failure is a hard stop with the launch error" {
  printf '%s\n' '#!/definitely/missing/interpreter' >"$STUB_BIN/pi"
  chmod +x "$STUB_BIN/pi"
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"authentication preflight failed"* ]]
  [[ "$output" != *"missing body"* ]]
}

@test "cold-read rejects any tool execution evidence" {
  set_repo_policy '{"mode":"open-source"}'
  stub_pi 'printf '\''%s\n'\'' '\''{"type":"tool_execution_start","toolName":"read"}'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"body"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\'''
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --profile cold-read \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"cold-read attempted a tool"* ]]
}

@test "cold-read filters to Pi before probing external review CLIs" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude 'echo claude >>"$TEST_ROOT/cold-read-probes"; exit 0'
  stub_command codex 'echo codex >>"$TEST_ROOT/cold-read-probes"; exit 0'
  stub_pi '
    printf '\''%s\n'\'' "$@" >"$TEST_ROOT/pi-args"
    pwd >"$TEST_ROOT/pi-cwd"
    printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"private review body"}],"provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\''
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family mai \
    --profile cold-read \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  helper_output=$output
  [ ! -e "$TEST_ROOT/cold-read-probes" ]
  run cat "$TEST_ROOT/pi-args"
  [[ "$output" == *"--no-tools"* ]]
  [[ "$output" == *"--no-extensions"* ]]
  [[ "$output" == *"--provider"* ]]
  [[ "$output" == *"github-copilot"* ]]
  [[ "$output" == *"--append-system-prompt"* ]]
  [ "$(cat "$TEST_ROOT/pi-cwd")" != "$TEST_REPO" ]
  record_line="${helper_output##*$'\n'}"
  [[ "$record_line" == REVIEW_MODEL_RECORD=* ]]
  record="${record_line#REVIEW_MODEL_RECORD=}"
  run jq -e '.route == "pi" and .profile == "cold-read"' <<<"$record"
  [ "$status" -eq 0 ]
}

@test "cold read refuses a temporary directory inside the checkout before probing Pi" {
  stub_command pi 'touch "$TEST_ROOT/pi-probed"; exit 1'
  mkdir "$TEST_REPO/tmp"
  TMPDIR="$TEST_REPO/tmp" run "$REVIEW_MODEL" run --repo-root "$TEST_REPO" --profile cold-read \
    --prompt-file "$TEST_ROOT/prompt.md" --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"temporary directory is inside the checkout"* ]]
  [ ! -e "$TEST_ROOT/pi-probed" ]
  [ ! -e "$TEST_ROOT/review.md" ]
}

@test "a cold read works with an empty Git root and does not filter families" {
  write_fake_pi
  git init -q "$TEST_ROOT/empty"
  run "$REVIEW_MODEL" resolve --config "$ROUTES" --repo-root "$TEST_ROOT/empty" --profile cold-read
  [ "$status" -eq 0 ]
  run jq -r '.[0].model' <<<"$output"
  [ "$output" = github-copilot/gpt-6.1-sol ]

  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family gpt \
    --profile cold-read \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 0 ]
  run jq -e '.family == "gpt" and .profile == "cold-read"' <<<"${output#REVIEW_MODEL_RECORD=}"
  [ "$status" -eq 0 ]

  run "$REVIEW_MODEL" resolve --repo-root "$TEST_REPO" --profile cold-read --exclude-family gpt
  [ "$status" -eq 0 ]
  jq -e '.[0].family == "gpt"' <<<"$output"
}

@test "a review without an author family is refused" {
  run "$REVIEW_MODEL" resolve --config "$ROUTES" --repo-root "$TEST_REPO"
  [ "$status" -eq 2 ]
  [[ "$output" == *"--author-family is required"* ]]
}

@test "an excluded family is removed as well as the author's" {
  resolve_routes claude --mode open-source --exclude-family gpt
  [ "$status" -eq 0 ]
  run jq -c '[.[].family]' <<<"$output"
  [ "$output" = '["mai"]' ]

  resolve_routes gpt --exclude-family mai --exclude-family opus
  [ "$status" -ne 0 ]
  [[ "$output" == *"no eligible review routes outside claude, gpt, mai"* ]]
}

@test "a named model runs only that route and never the author's family" {
  resolve_routes claude --mode open-source --model github-copilot/mai-code-2
  [ "$status" -eq 0 ]
  run jq -c '[.[].model]' <<<"$output"
  [ "$output" = '["github-copilot/mai-code-2"]' ]

  resolve_routes gpt --model gpt-6.1-sol
  [ "$status" -ne 0 ]
  [[ "$output" == *"no eligible review routes outside gpt"* ]]
}

@test "unlisted explicit models are refused" {
  local model
  for model in github-copilot/gemini-3-pro opus; do
    resolve_routes gpt --model "$model"
    [ "$status" -eq 2 ]
    [[ "$output" == *"not a configured review route in microsoft mode"* ]]
  done
}

@test "a different Claude model in the same family is not a valid receipt" {
  set_repo_policy '{"mode":"open-source"}'
  stub_command claude '
    cat >/dev/null
    printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-6"}'\'' '\''{"type":"result","subtype":"success","is_error":false,"result":"body"}'\''
  '
  run "$REVIEW_MODEL" run \
    --config "$ROUTES" \
    --repo-root "$TEST_REPO" \
    --author-family gpt \
    --prompt-file "$TEST_ROOT/prompt.md" \
    --body-file "$TEST_ROOT/review.md"
  [ "$status" -eq 70 ]
  [[ "$output" == *"Claude actual model did not match"* ]]
  [ ! -e "$TEST_ROOT/review.md" ]
}
