#!/bin/bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
cd "$(dirname "$0")"
home=/home/kickpi
store=$home/.local/share/aiscale-edge
name=$(hostname)
[[ $EUID == 0 && $name =~ ^scale00[12]$ && $(uname -m) == aarch64 ]]
[[ $(cat "$home/.config/aiscale-edge/device-id") == "$name" ]]
unit=aiscale-kiosk.service
alias_path=/etc/systemd/system/display-manager.service
override=/etc/systemd/system/$unit.d/95-aiscale-standard.conf
base=/usr/local/lib/aiscale-kiosk
exec 8>/run/aiscale-display-switch.lock
flock -n 8 || exit 1
as_user() { runuser -u kickpi -- "$@"; }
idle() {
    as_user python3 -I -c '
import json,sys
from pathlib import Path
p=Path(sys.argv[1])/"weighing/current-cycle/state.json"
sys.exit(0 if (not p.exists() and sys.argv[2]=="full") or
    (p.is_file() and json.loads(p.read_text()).get("state")=="idle") else 1)' "$store" "${1:-update}"
}
windows() {
    timeout 3 runuser -u kickpi -- env DISPLAY=:0 XAUTHORITY="$home/.Xauthority" wmctrl -lGp
}
select_app() {
    as_user ln -sfn "$1" "$store/current.next"
    as_user mv -Tf "$store/current.next" "$store/current"
}
restore() {
    systemctl stop "$unit" || true
    if [[ -f $dest/prior.conf ]]; then
        install -m644 "$dest/prior.conf" "$override"
    elif [[ -e $override ]]; then
        unlink "$override"
    fi
    ln -sfn "$(cat "$dest/prior.link")" "$alias_path"
    if [[ -s $dest/prior.app ]]; then
        select_app "$(cat "$dest/prior.app")"
    fi
    systemctl daemon-reload
    systemctl start "$(basename "$(cat "$dest/prior.link")")"
    echo 'Restored previous display configuration'
}
if [[ ${1:-} == rollback ]]; then
    dest=$(pwd -P)
    [[ $dest == "$base"/standard.* && -f $dest/prior.link ]]
    grep -Fxq "ExecStart=$dest/display.sh" "$override"
    idle
    restore
    exit
fi
[[ $1 == apply && $2 =~ ^(full|update)$ ]]
release=$3
[[ $release == "$store"/releases/app.* && -x $store/start-screen.sh ]]
[[ $(readlink -f "$release/deploy/k1mini/kiosk") == "$(pwd -P)" ]]
manager=$(systemctl show display-manager -p Id --value)
case $manager in
    aiscale-kiosk.service) ;;
    lightdm.service)
        seat=$(loginctl show-seat seat0 -p ActiveSession --value)
        case $(loginctl show-session "$seat" -p Class --value) in
            greeter) ;;
            user)
                [[ $(loginctl show-session "$seat" -p Name --value) == kickpi ]]
                windows | awk '$9!="AIScale" && $9!="Desktop" && $9!="xfce4-panel"{exit 1}'
                ;;
            *) exit 1 ;;
        esac ;;
    *) echo "Unsupported display manager: $manager"; exit 1 ;;
esac
for tool in mcookie xfwm4 xauth dbus-run-session runuser wmctrl flock chvt xset timeout; do
    command -v "$tool" >/dev/null
done
[[ -c /dev/fb0 && $(cat /sys/class/graphics/fb0/virtual_size) == 1024,600 &&
   $(cat /sys/class/graphics/fb0/bits_per_pixel) == 32 ]] || {
    echo 'Expected 1024x600 32-bit framebuffer. Display unchanged.' >&2; exit 1;
}
test -x /usr/lib/xorg/Xorg
test -r /usr/lib/xorg/modules/libfbdevhw.so
install -d -m755 "$base" "$(dirname "$override")"
dest=$(mktemp -d "$base/standard.XXXXXXXX")
chmod 755 "$dest"
install -d "$dest/conf" "$dest/modules/drivers" "$dest/software"
install -m644 20-software.conf "$dest/software/"
install -m755 prepare.sh display.sh session.sh client.sh switch.sh "$dest/"
install -m644 20-fbdev.conf "$dest/conf/"
driver=/usr/lib/xorg/modules/drivers/fbdev_drv.so
if [[ ! -f $driver ]]; then
    driver=$base/fbdev/pkg/usr/lib/xorg/modules/drivers/fbdev_drv.so
fi
if [[ ! -f $driver && -f $override ]]; then
    prior=$(sed -n 's|^ExecStart=\(/usr/local/lib/aiscale-kiosk/standard\.[A-Za-z0-9]*\)/display.sh$|\1|p' "$override")
    if [[ -n $prior ]]; then driver=$prior/modules/drivers/fbdev_drv.so; fi
fi
if [[ ! -f $driver ]]; then
    # Extract only the board distribution's authenticated driver, never replace Xorg.
    (cd "$dest" && apt-get download xserver-xorg-video-fbdev &&
        dpkg-deb -x ./*.deb unpacked)
    driver=$dest/unpacked/usr/lib/xorg/modules/drivers/fbdev_drv.so
fi
install -m644 "$driver" "$dest/modules/drivers/"
readlink "$alias_path" > "$dest/prior.link"
if [[ -f $override ]]; then cp "$override" "$dest/prior.conf"; fi
if [[ -L $store/current ]]; then readlink "$store/current" > "$dest/prior.app"; fi
if [[ ! -f /etc/systemd/system/$unit ]]; then
    sed "s|/usr/local/lib/aiscale-kiosk/|$dest/|g" "$unit" > "/etc/systemd/system/$unit"
fi
idle "$2" || { echo 'Scale busy. No switch made.'; exit 1; }
# Verify before stopping the active session. A verification failure must not interrupt it.
trap 'if [[ -f $dest/prior.conf ]]; then cp "$dest/prior.conf" "$override"; else unlink "$override"; fi' EXIT
trap 'exit 1' HUP INT TERM
printf '[Service]\nExecStartPre=\nExecStartPre=%s/prepare.sh\nExecStart=\nExecStart=%s/display.sh\n' "$dest" "$dest" > "$override"
systemd-analyze verify "/etc/systemd/system/$unit" > "$dest/verify.log" 2>&1 || { cat "$dest/verify.log"; exit 1; }
idle "$2"
trap restore EXIT
systemctl stop "$manager"
select_app "$release"
ln -sfn "$unit" "$alias_path"
systemctl daemon-reload
systemctl start "$unit"
ok=0
for n in {1..40}; do
    if [[ $(cat /sys/class/tty/tty0/active) == tty7 ]] &&
       grep -q 'FBDEV(0)' /var/log/Xorg.0.log &&
       windows 2>/dev/null | awk '$6==1024 && $7==600 && $9=="AIScale"{ok=1} END{exit !ok}'; then
        ((++ok))
        if ((ok >= 5)); then
            trap - EXIT
            echo "FBDEV 1024x600 OK. Rollback: sudo bash $dest/switch.sh rollback"
            exit 0
        fi
    else
        ok=0
    fi
    sleep 1
done
echo 'FBDEV screen check failed' >&2
exit 1
