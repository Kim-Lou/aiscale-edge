#!/bin/bash
set -euo pipefail
test "$(id -un)" = kickpi
xauth -f "$HOME/.Xauthority" merge "$XAUTHORITY"
# Use the same cookie file that passed the server readiness check.
ready=0
for attempt in 1 2 3; do
    xfwm4 --compositor=off &
    wm=$!
    for n in {1..25}; do
        kill -0 "$wm" 2>/dev/null || break
        if wmctrl -m >/dev/null 2>&1; then ready=1; break; fi
        sleep 0.2
    done
    if ((ready)); then break; fi
    if kill -0 "$wm" 2>/dev/null; then exit 1; fi
    wait "$wm" || true
    sleep 0.3
done
((ready)) || exit 1
store="$HOME/.local/share/aiscale-edge"
while kill -0 "$wm" 2>/dev/null; do
    if flock -n "$store/update.lock" true && flock -n "$store/weighing/screen.lock" true; then
        "$store/start-screen.sh" &
        screen=$!
        wait -n "$wm" "$screen" || true
        kill -0 "$wm" 2>/dev/null || exit 1
    fi
    sleep 3
done
