#!/usr/bin/env bats

load test_helper

setup() {
  setup_package_test
  cd "$TEST_ROOT"
  unset LANES_COORDINATOR_PROFILE
  export FOLLOW_HELP='  --follow  Stream attention'
  stub_command lane '
printf "%s\n" "$*" >> lane-calls
if [[ "$*" == "coordinator claude-wake --check" ]]; then
  printf "%s\n" "${LANES_COORDINATOR_PROFILE-unset}" > check-profile
  echo "probe output"
  echo "probe diagnostic" >&2
  exit "${WAKE_STATUS:-1}"
elif [[ "$*" == "wait --help" ]]; then
  printf "%s\n" "$FOLLOW_HELP"
else
  printf "%s\n" "$*" "$LANES_COORDINATOR_PROFILE"
fi'
  command=$(jq -r '.experimental.monitors[] | select(.name == "lane-attention") | .command' "$REPO_ROOT/.claude-plugin/plugin.json")
  export CLAUDE_PLUGIN_ROOT="$REPO_ROOT"
  # End each monitor after its first follower run unless the test expects retries.
  stub_command sleep 'exit 1'
}

@test "monitor starts with the session without a skill invocation" {
  run jq -r '.experimental.monitors[] | select(.name == "lane-attention") | .when' "$REPO_ROOT/.claude-plugin/plugin.json"
  [ "$status" -eq 0 ]
  [ "$output" = 'always' ]
}

@test "monitor steps aside without a reader when the Lanes wake is active" {
  touch local.json
  printf 'Coordinator profile: local.json\n' >COORDINATION.md
  export WAKE_STATUS=0
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$output" = 'Lanes wake is active here.' ]
  [ "$(<check-profile)" = unset ]
  [ "$(<lane-calls)" = $'wait --help\ncoordinator claude-wake --check' ]
}

@test "monitor still follows when an older lane rejects the wake check" {
  export WAKE_STATUS=2 LANES_COORDINATOR_PROFILE=local.json
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$output" = $'wait --attention --follow\nlocal.json' ]
  [ "$(<lane-calls)" = $'wait --help\ncoordinator claude-wake --check\nwait --attention --follow' ]
}

@test "monitor reads a home-relative profile from the session folder" {
  mkdir -p "$HOME/attention"
  touch "$HOME/attention/my profile.json"
  printf 'Coordinator profile: ~/attention/my profile.json\r\n' >COORDINATION.md
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$output" = "$(printf 'wait --attention --follow\n%s' "$HOME/attention/my profile.json")" ]
}

@test "monitor checks and follows the environment override when no wake matches" {
  export WAKE_STATUS=1
  printf 'Coordinator profile: local.json\n' >COORDINATION.md
  touch local.json
  export LANES_COORDINATOR_PROFILE="$HOME/override.json"
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$(<check-profile)" = "$LANES_COORDINATOR_PROFILE" ]
  [ "$output" = "$(printf 'wait --attention --follow\n%s' "$LANES_COORDINATOR_PROFILE")" ]
}

@test "monitor follows a profile added after startup" {
  printf '# Coordination\n' >COORDINATION.md
  touch local.json
  # Advance the first poll without wall-clock sleep. Fail the test if lane ran early.
  stub_command sleep '
[[ ! -e lane-calls && ! -e polled ]] || exit 1
: >polled
printf "Coordinator profile: local.json\n" >>COORDINATION.md'
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$output" = "$(printf 'wait --attention --follow\nlocal.json')" ]
}

@test "monitor keeps polling quietly without starting lane in an unconfigured folder" {
  # Poll with no file, then with a file without the line. Stop on the second sleep.
  stub_command sleep '
printf "%s\n" "$*" >> polls
[[ ! -e COORDINATION.md ]] || exit 1
printf "# Coordination\n" >COORDINATION.md'
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  [ "$(<polls)" = $'5\n5' ]
  assert_file_absent lane-calls
}

@test "monitor restarts after follower exits and caps and resets backoff" {
  export LANES_COORDINATOR_PROFILE="$HOME/override.json"
  stub_command lane '
case "$*" in
  "wait --help") printf "%s\n" "$FOLLOW_HELP" ;;
  "wait --attention --follow") printf "%s\n" "$LANES_COORDINATOR_PROFILE"; exit 75 ;;
  *) exit 2 ;;
esac'
  stub_command date '
count=1
[[ ! -f ticks ]] || count=$(( $(<ticks) + 1 ))
printf "%s\n" "$count" > ticks
# The ninth follower run lasts 601 seconds. All others exit immediately.
if (( count >= 18 )); then printf "601\n"; else printf "0\n"; fi'
  stub_command sleep '
printf "%s\n" "$*" >> delays
[[ $(wc -l < delays) -lt 10 ]]'
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$(<delays)" = $'5\n10\n20\n40\n80\n160\n300\n300\n5\n10' ]
  [ "${#lines[@]}" -eq 10 ]
  for line in "${lines[@]}"; do
    [ "$line" = "$LANES_COORDINATOR_PROFILE" ]
  done
}

@test "monitor retries when lane is unavailable during an upgrade" {
  export LANES_COORDINATOR_PROFILE="$HOME/override.json"
  stub_command lane '
if [[ "$*" == "wait --help" ]]; then
  [[ ! -e upgrading ]] || exit 127
  printf "%s\n" "$FOLLOW_HELP"
elif [[ "$*" == "coordinator claude-wake --check" ]]; then
  exit 1
else
  [[ ! -e ran ]] || { printf "restarted\n"; exit 0; }
  : >ran
  : >upgrading
  exit 75
fi'
  stub_command sleep '
case "$*" in
  5) [[ -e upgrading ]] ;;
  10) rm upgrading ;;
  *) exit 1 ;;
esac'
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ "$output" = restarted ]
}

@test "monitor stays quiet without the follow option" {
  touch local.json
  printf 'Coordinator profile: local.json\n' >COORDINATION.md
  export FOLLOW_HELP='  --follow-other  Not the follow option'
  run sh -c "$command"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  [ "$(<lane-calls)" = 'wait --help' ]
}

@test "monitor stays quiet when lane is not installed" {
  ln -s /bin/sh "$TEST_ROOT/sh"
  run env PATH="$TEST_ROOT" LANES_COORDINATOR_PROFILE="$HOME/override.json" sh -c "$command"
  [ "$status" -eq 0 ]
  [ -z "$output" ]
}
