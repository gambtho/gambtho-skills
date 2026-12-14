#!/bin/sh
# Claude Code starts plugin monitors in the session directory.
command -v lane >/dev/null 2>&1 || exit 0

# Only start lane once a profile is available. The file may be set up mid-session.
while [ -z "${LANES_COORDINATOR_PROFILE:-}" ]; do
    if [ -f COORDINATION.md ]; then
        profile=$(sed -n '/^Coordinator profile:/ { s/^Coordinator profile:[[:space:]]*//; s/[[:space:]]*$//; p; q; }' COORDINATION.md 2>/dev/null)
        case $profile in
            \~/*) profile=$HOME/${profile#\~/} ;;
        esac
        if [ -n "$profile" ] && [ -f "$profile" ]; then
            export LANES_COORDINATOR_PROFILE="$profile"
            break
        fi
    fi
    sleep 5 || exit 0
done

if lane wait --help 2>/dev/null | grep -Eq '^[[:space:]]+--follow([[:space:],=]|$)'; then
    exec lane wait --attention --follow
fi
