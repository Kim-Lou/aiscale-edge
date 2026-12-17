#!/bin/bash
# Keep Xorg and its client in the unit's cgroup. PID 1 reaps all children
# before restarting, including a window manager left by a failed display.
set -euo pipefail
export DISPLAY=:0
dir=$(dirname "$0")
state=/run/aiscale-kiosk
# Keep DPMS available during driver initialization. start-screen.sh disables it later.
args=(:0 -seat seat0 -auth "$XAUTHORITY" -nolisten tcp vt7 -novtswitch -noreset -s 0)
if [[ ! -e "$state/fb-failed" && -c /dev/fb0 && $(cat /sys/class/graphics/fb0/virtual_size) == 1024,600 ]]; then
    export AISCALE_FBDEV=1
    touch "$state/fb-failed"
    args+=(-configdir "$dir/conf" -modulepath "$dir/modules,/usr/lib/xorg/modules")
else
    echo "FBDEV unavailable, using vendor display"
    if [[ -e "$state/software" ]]; then
        args+=(-configdir "$dir/software")
        rm -f "$state/software"
    else
        touch "$state/software"
    fi
fi
/usr/lib/xorg/Xorg "${args[@]}" &
server=$!
for ((n=0; n<60; n++)); do
    kill -0 "$server" 2>/dev/null || break
    if timeout 2 runuser -u kickpi -- env DISPLAY=:0 XAUTHORITY="$XAUTHORITY" xset q >/dev/null 2>&1; then
        if [[ $(cat /sys/class/tty/tty0/active) != tty7 ]]; then chvt 7; fi
        rm -f "$state/fb-failed" "$state/software"
        echo "Xorg ready, starting AIScale"
        "$dir/client.sh" &
        client=$!
        wait -n "$server" "$client" || true
        echo "Display or client exited" >&2
        exit 1
    fi
    sleep 0.2
done
echo "Xorg did not become ready; retrying" >&2
exit 1
