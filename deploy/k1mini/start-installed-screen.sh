#!/bin/sh
set -eu
store="$HOME/.local/share/aiscale-edge"
exec >>"$store/field-screen.log" 2>&1
date
if [ "$(hostname)" = scale002 ]; then
    xrandr --output LVDS-1 --off \
           --output HDMI-1 --mode 1024x600 --pos 0x0 --primary
fi
exec /usr/bin/python3 "$store/current/deploy/k1mini/field-screen.py"
