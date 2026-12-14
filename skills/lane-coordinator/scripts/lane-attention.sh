#!/bin/sh
# Claude Code starts plugin monitors in the session directory.
if [ -z "${LANES_COORDINATOR_PROFILE:-}" ]; then
    [ -f COORDINATION.md ] || exit 0
    profile=$(sed -n '/^Coordinator profile:/ { s/^Coordinator profile:[[:space:]]*//; s/[[:space:]]*$//; p; q; }' COORDINATION.md 2>/dev/null)
    case $profile in
        \~/*) profile=$HOME/${profile#\~/} ;;
    esac
    [ -n "$profile" ] && [ -f "$profile" ] || exit 0
    export LANES_COORDINATOR_PROFILE="$profile"
fi

if command -v lane >/dev/null 2>&1 &&
    lane wait --help 2>/dev/null | grep -Eq '^[[:space:]]+--follow([[:space:],=]|$)'; then
    exec lane wait --attention --follow
fi
