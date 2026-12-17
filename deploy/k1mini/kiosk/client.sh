#!/bin/sh
set -eu
cd /home/kickpi
exec /usr/sbin/runuser -u kickpi -- /usr/bin/env HOME=/home/kickpi USER=kickpi LOGNAME=kickpi DISPLAY=:0 AISCALE_FBDEV="${AISCALE_FBDEV:-0}" XAUTHORITY=/run/aiscale-kiosk/auth /usr/bin/dbus-run-session -- "$(dirname "$0")/session.sh"
