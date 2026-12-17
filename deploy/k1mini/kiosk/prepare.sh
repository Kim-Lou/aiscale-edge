#!/bin/sh
set -eu
umask 077
auth=/run/aiscale-kiosk/auth
: > "$auth"
printf 'add :0 . %s\n' "$(mcookie)" | xauth -f "$auth" source -
test -s "$auth"
chgrp kickpi "$auth"
chmod 0640 "$auth"
