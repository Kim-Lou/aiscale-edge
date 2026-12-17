#!/bin/sh
set -eu
store="$HOME/.local/share/aiscale-edge"
exec >>"$store/field-screen.log" 2>&1
date
if [ "$(hostname)" = scale002 ] && [ "${AISCALE_FBDEV:-0}" != 1 ]; then
    xrandr --output LVDS-1 --off \
           --output HDMI-1 --mode 1024x600 --pos 0x0 --primary
fi
# Keep the display awake for each kiosk session after Xorg initialization.
if command -v xfconf-query >/dev/null 2>&1; then
    xfconf-query -c xfce4-screensaver -p /xfce4-screensaver/saver/enabled -n -t bool -s false || true
    xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/dpms-enabled -n -t bool -s false || true
    xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/blank-on-ac -n -t int -s 0 || true
    xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/blank-on-battery -n -t int -s 0 || true
fi
if command -v xset >/dev/null 2>&1; then
    xset s off || true
    xset s noblank || true
    xset -dpms || true
fi
exec /usr/bin/python3 "$store/current/deploy/k1mini/field-screen.py"
