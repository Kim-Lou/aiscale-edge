#!/usr/bin/env bash
set -euo pipefail

name=$1
stage=$2
[[ "$stage" =~ ^/tmp/aiscale-screen\.[a-zA-Z0-9]+$ ]]
trap 'rm -rf -- "$stage"' EXIT
[[ $(hostname) == "$name" ]]
case "$name" in
    scale001) entry="$HOME/.local/bin/aiscale-field-screen.py" ;;
    scale002) entry="$HOME/aiscale-deploy.CK41bU/aiscale-edge/deploy/k1mini/field-screen.py" ;;
    *) exit 1 ;;
esac

export DISPLAY=:0.0
store="$HOME/.local/share/aiscale-edge"
font_dir="$HOME/.local/share/fonts"
mkdir -p "$store/releases" "$font_dir"
exec 9>"$store/update.lock"
flock -n 9
[[ -r "$entry" ]]
wmctrl -m >/dev/null
/usr/bin/python3 -c '
import ast, sys, gi
with open(sys.argv[1], encoding="utf-8") as script:
    ast.parse(script.read())
gi.require_foreign("cairo")
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, PangoCairo
' "$stage/field-screen.py"
version=$(sed -nE 's/^DISPLAY_VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' "$stage/field-screen.py")
[[ -n "$version" ]]
checksum=$(sha256sum "$stage/field-screen.py")
checksum=${checksum%% *}
release="$store/releases/$version-${checksum:0:12}"
install -d "$release"
install -m 0644 "$stage/field-screen.py" "$release/field-screen.py"
if ! cmp -s "$stage/DS-DIGIB-2.ttf" "$font_dir/DS-DIGIB-2.ttf"; then
    install -m 0644 "$stage/DS-DIGIB-2.ttf" "$font_dir/DS-DIGIB-2.ttf"
    fc-cache -f "$font_dir"
fi

# Keep the existing desktop launcher working through its established entry path.
if [[ $(readlink "$entry" || true) != "$store/current/field-screen.py" ]]; then
    previous=$(mktemp -d "$store/releases/previous.XXXXXXXX")
    cp -p "$entry" "$previous/field-screen.py"
    ln -s "$previous" "$store/current.next"
    mv -Tf "$store/current.next" "$store/current"
    ln -s "$store/current/field-screen.py" "$entry.next"
    mv -Tf "$entry.next" "$entry"
else
    previous=$(readlink "$store/current")
fi

stop_screen() {
    local pid
    while read -r pid; do
        kill "$pid" 2>/dev/null || true
    done < <(ps -u "$(id -un)" -o pid=,args= |
        awk -v entry="$entry" '$3 == entry && $2 ~ /(^|\/)python3([.][0-9]+)?$/ {print $1}')
}

start_screen() {
    nohup /usr/bin/python3 "$entry" </dev/null >"$store/field-screen.log" 2>&1 9>&- &
    screen_pid=$!
}

switch_release() {
    ln -sfn "$1" "$store/current.next"
    mv -Tf "$store/current.next" "$store/current"
}

stop_screen
switch_release "$release"
start_screen
for attempt in {1..10}; do
    if wmctrl -lGp | awk -v pid="$screen_pid" \
        '$3 == pid && $6 == 1024 && $7 == 600 && /AIScale Edge/ {found=1} END {exit !found}'; then
        printf '%s running v%s (%s), 1024x600\n' "$name" "$version" "${checksum:0:12}"
        exit 0
    fi
    kill -0 "$screen_pid" 2>/dev/null || break
    sleep 1
done

printf '%s: new screen did not reach 1024x600; restoring previous release.\n' "$name" >&2
cat "$store/field-screen.log" >&2
stop_screen
switch_release "$previous"
start_screen
exit 1
