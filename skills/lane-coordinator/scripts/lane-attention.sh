#!/bin/sh
# Claude Code starts plugin monitors in the session directory.
command -v lane >/dev/null 2>&1 || exit 0

# Wait for one child at a time and stop it if the session stops the monitor.
child=
trap 'if [ -n "$child" ]; then kill "$child" 2>/dev/null; wait "$child" 2>/dev/null; fi; exit 0' HUP INT TERM
run_child() {
    "$@" &
    child=$!
    wait "$child"
    result=$?
    child=
    return "$result"
}

# Only start lane once a profile is available. The file may be set up mid-session.
while [ -z "${LANES_COORDINATOR_PROFILE:-}" ]; do
    if [ -f COORDINATION.md ]; then
        profile=$(sed -n '/^Coordinator profile:/ { s/^Coordinator profile:[[:space:]]*//; s/[[:space:]]*$//; p; q; }' COORDINATION.md 2>/dev/null)
        case $profile in
            \~/*) profile=$HOME/${profile#\~/} ;;
        esac
        if [ -n "$profile" ] && [ -f "$profile" ]; then
            break
        fi
    fi
    run_child sleep 5 || exit 0
done

backoff=5
while :; do
    # Recheck after a restart: lane can be missing briefly during an upgrade.
    if help=$(lane wait --help 2>/dev/null); then
        printf '%s\n' "$help" | grep -Eq '^[[:space:]]+--follow([[:space:],=]|$)' || exit 0
        # Probe with the session environment, not a profile we read from the file.
        if run_child lane coordinator claude-wake --check >/dev/null 2>&1; then
            printf '%s\n' 'Lanes wake is active here.'
            exit 0
        fi
        started=$(date +%s)
        LANES_COORDINATOR_PROFILE="${LANES_COORDINATOR_PROFILE:-$profile}" run_child lane wait --attention --follow
        if [ "$(($(date +%s) - started))" -gt 600 ]; then
            backoff=5
        fi
    fi
    run_child sleep "$backoff" || exit 0
    backoff=$((backoff * 2))
    [ "$backoff" -le 300 ] || backoff=300
done
