#!/usr/bin/env bats

load test_helper

setup() {
  setup_package_test
  cd "$TEST_ROOT"
  unset LANES_COORDINATOR_PROFILE
  export FOLLOW_HELP='  --follow  Stream attention'
  stub_command lane '
if [[ "$*" == "wait --help" ]]; then
  printf "%s\n" "$FOLLOW_HELP"
else
  printf "%s\n" "$*" "$LANES_COORDINATOR_PROFILE"
fi'
  command=$(jq -r '.experimental.monitors[] | select(.name == "lane-attention") | .command' "$REPO_ROOT/.claude-plugin/plugin.json")
  export CLAUDE_PLUGIN_ROOT="$REPO_ROOT"
}

@test "monitor arms on the plugin-qualified skill invocation" {
  run jq -r '.experimental.monitors[] | select(.name == "lane-attention") | .when' "$REPO_ROOT/.claude-plugin/plugin.json"
  [ "$status" -eq 0 ]
  [ "$output" = 'on-skill-invoke:gambtho-skills:lane-coordinator' ]
}

@test "monitor reads a home-relative profile from the session folder" {
  mkdir -p "$HOME/attention"
  touch "$HOME/attention/my profile.json"
  printf 'Coordinator profile: ~/attention/my profile.json\r\n' >COORDINATION.md
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$output" = "$(printf 'wait --attention --follow\n%s' "$HOME/attention/my profile.json")" ]
}

@test "monitor preserves the environment override" {
  printf 'Coordinator profile: local.json\n' >COORDINATION.md
  touch local.json
  export LANES_COORDINATOR_PROFILE="$HOME/override.json"
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$output" = "$(printf 'wait --attention --follow\n%s' "$LANES_COORDINATOR_PROFILE")" ]
}

@test "monitor stays quiet without an existing profile" {
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  printf 'Coordinator profile: ~/missing.json\n' >COORDINATION.md
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
}

@test "monitor stays quiet without the follow option" {
  touch local.json
  printf 'Coordinator profile: local.json\n' >COORDINATION.md
  export FOLLOW_HELP='  --follow-other  Not the follow option'
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
}

@test "monitor stays quiet when lane is not installed" {
  ln -s /bin/sh "$TEST_ROOT/sh"
  run env PATH="$TEST_ROOT" LANES_COORDINATOR_PROFILE="$HOME/override.json" sh -c "$command"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
}
