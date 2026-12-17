#!/usr/bin/env bash
set -euo pipefail
mode=$1
name=$2
stage=$3
[[ "$stage" =~ ^/tmp/aiscale-release\.[a-zA-Z0-9]+$ ]]
trap 'rm -rf -- "$stage"' EXIT
[[ $(hostname) == "$name" && $(uname -m) == aarch64 ]]

store="$HOME/.local/share/aiscale-edge"
config="$HOME/.config/aiscale-edge"
autostart="$HOME/.config/autostart"
mkdir -p "$store/releases" "$config" "$autostart"
kiosk=false
if [[ $name =~ ^scale00[12]$ && $(id -un) == kickpi ]]; then
    if [[ -f "$config/device-id" ]]; then
        [[ $(cat "$config/device-id") == "$name" ]] || { echo "Device ID mismatch" >&2; exit 1; }
        kiosk=true
    elif [[ $mode == update ]]; then
        echo 'Missing device-id. Pair this board before updating.' >&2
        exit 1
    fi
fi
exec 9>"$store/update.lock"
flock -n 9
sdk="$store/sdk"
if [[ "$mode" == full ]]; then
    sudo apt-get update
    sudo apt-get install -y build-essential python3 python3-gi python3-gi-cairo \
        gir1.2-gtk-3.0 libsqlite3-dev curl libcurl4-openssl-dev libturbojpeg0-dev libssl-dev fontconfig fonts-noto-cjk \
        wmctrl x11-xserver-utils network-manager-gnome
    if ! command -v xfce4-session >/dev/null; then
        sudo apt-get install -y xfce4
    fi
    manager=$(systemctl show display-manager -p Id --value)
    if [[ -z "$manager" || "$manager" == display-manager.service ]]; then
        sudo apt-get install -y lightdm lightdm-gtk-greeter
        manager=$(systemctl show display-manager -p Id --value)
    fi
    case "$manager" in
        lightdm.service|aiscale-kiosk.service)
            # Keep an existing dedicated AIScale session as the boot entry.
            ;;
        slim.service)
            sudo cp -a /etc/slim.conf "/etc/slim.conf.aiscale.$(date +%Y%m%d-%H%M%S)"
            sudo sed -i -E '/^[[:space:]]*(default_user|auto_login)[[:space:]]/d' /etc/slim.conf
            printf '\ndefault_user %s\nauto_login yes\n' "$(id -un)" |
                sudo tee -a /etc/slim.conf >/dev/null
            ;;
        *) printf 'Unsupported display manager: %s\n' "$manager" >&2; exit 1 ;;
    esac
    if [[ ! -r "$sdk/MakeAll/libhcnetsdk.so" ]]; then
        cp -R "$stage/sdk" "$store/sdk.new"
        mv -T "$store/sdk.new" "$sdk"
    fi
fi
if [[ "$mode" == update ]] && ! dpkg-query -W -f='${db:Status-Status}\n' libturbojpeg0-dev libssl-dev 2>/dev/null | awk '$0 == "installed" { count++ } END { exit count != 2 }'; then
    sudo apt-get update
    sudo apt-get install -y libturbojpeg0-dev libssl-dev
fi
if [[ ! -r "$sdk/MakeAll/libhcnetsdk.so" ]]; then
    echo 'Install the complete package on this board first.' >&2
    exit 1
fi

release=$(mktemp -d "$store/releases/app.XXXXXXXX")
cp -R "$stage/source/." "$release/"
cp "$stage/revision" "$release/revision"
ln -s deploy/k1mini/field-screen.py "$release/field-screen.py"
make -C "$release" all probes hcnet-probe "HCNET_SDK=$sdk"
"$release/build/aiscale-edge" --help
"$release/build/aiscale-edge" status "$stage/smoke.db"
(cd "$release" && python3 tests/replay/probe_smoke.py)
/usr/bin/python3 -c '
import ast, sys, gi
with open(sys.argv[1], encoding="utf-8") as screen:
    ast.parse(screen.read())
gi.require_foreign("cairo")
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, PangoCairo
' "$release/deploy/k1mini/field-screen.py"

if [[ "$mode" == full ]]; then
    install -d "$HOME/.local/share/fonts"
    install -m 0644 "$release/preview/DS-DIGIB-2.ttf" "$HOME/.local/share/fonts/"
    fc-cache -f "$HOME/.local/share/fonts"
    ln -sfn "$store/current/deploy/k1mini/start-installed-screen.sh" "$store/start-screen.sh"
    if [[ ! -e "$config/k1mini.conf" ]]; then
        install -m 0600 "$release/config/k1mini.conf.example" "$config/k1mini.conf"
    fi
    if [[ -e "$autostart/aiscale-field-screen.desktop" ]]; then
        cp -p "$autostart/aiscale-field-screen.desktop" "$autostart/aiscale-field-screen.desktop.before-release"
    fi
    if [[ -e "$autostart/aiscale-screen.desktop" ]]; then
        mv "$autostart/aiscale-screen.desktop" "$autostart/aiscale-screen.desktop.before-release"
    fi
    cat >"$autostart/aiscale-field-screen.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=AIScale Field Screen
Exec=$store/start-screen.sh
Terminal=false
DESKTOP
fi

# Persist the verified LightDM path even on existing images with a vendor X wrapper.
if [[ $kiosk == false && $(systemctl show display-manager -p Id --value) == lightdm.service ]]; then
    lightdm_config=/etc/lightdm/lightdm.conf.d/99-aiscale-xorg.conf
    cat >"$stage/aiscale-lightdm.conf" <<LIGHTDM
[Seat:*]
autologin-user=$(id -un)
autologin-user-timeout=0
autologin-session=xfce
user-session=xfce
xserver-command=/usr/lib/xorg/Xorg -s 0 -dpms
LIGHTDM
    test -x /usr/lib/xorg/Xorg
    if ! cmp -s "$stage/aiscale-lightdm.conf" "$lightdm_config"; then
        sudo install -d /etc/lightdm/lightdm.conf.d
        if [[ -e "$lightdm_config" ]]; then
            sudo cp -a "$lightdm_config" "$lightdm_config.before-aiscale-$(date +%Y%m%d-%H%M%S)"
        fi
        sudo install -m 0644 "$stage/aiscale-lightdm.conf" "$lightdm_config"
    fi
fi

if ! timeout 60 python3 -B "$release/deploy/k1mini/camera_time.py" --config "$config" --name "$name" --apply --if-configured; then
    printf '%s\n' 'Camera setup incomplete. Run camera_time.py --name "$(hostname)" --apply after camera and board NTP are ready.' >&2
fi

chmod 0755 "$release/deploy/k1mini/start-installed-screen.sh"
if [[ $kiosk == true ]]; then
    # The dedicated session takes update.lock before launching the application.
    # Serialize display switches separately and release the build lock first.
    exec 9>&-
    sudo bash "$release/deploy/k1mini/kiosk/switch.sh" apply "$mode" "$release"
    printf '%s: installed ' "$name"
    cat "$release/revision"
    exit 0
fi
previous=$(readlink "$store/current" || true)
switch_release() {
    ln -sfn "$1" "$store/current.next"
    mv -Tf "$store/current.next" "$store/current"
}
switch_release "$release"
if [[ "$mode" == update ]]; then
    export DISPLAY=:0.0
    if wmctrl -m >/dev/null 2>&1; then
        stop_screen() {
            local pid
            while read -r pid; do kill "$pid" 2>/dev/null || true; done < <(
                ps -u "$(id -un)" -o pid=,args= |
                    awk -v script="$store/current/deploy/k1mini/field-screen.py" '$3 == script {print $1}')
        }
        stop_screen
        nohup "$store/start-screen.sh" </dev/null >/dev/null 2>&1 9>&- &
        screen_pid=$!
        for attempt in {1..10}; do
            if wmctrl -lGp | awk -v pid="$screen_pid" '$3==pid && $6==1024 && $7==600 && /AIScale/ {ok=1} END {exit !ok}'; then
                printf '%s: updated to ' "$name"
                cat "$release/revision"
                exit 0
            fi
            kill -0 "$screen_pid" 2>/dev/null || break
            sleep 1
        done
        echo 'New screen did not reach 1024x600.' >&2
        if [[ -n "$previous" ]]; then
            stop_screen
            switch_release "$previous"
            nohup "$store/start-screen.sh" </dev/null >/dev/null 2>&1 9>&- &
            echo 'Restored previous release.' >&2
        fi
        exit 1
    fi
fi
printf '%s: release installed; next desktop session will start AIScale: ' "$name"
cat "$release/revision"
