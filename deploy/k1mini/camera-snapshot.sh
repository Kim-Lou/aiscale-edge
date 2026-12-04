#!/bin/bash
set -eu
umask 077
source "$HOME/.config/aiscale-edge/k1mini.conf"
: "${CAMERA_HOST:?Missing camera host}" "${CAMERA_PORT:?Missing SDK port}"
export HCNET_LIB_DIR="${HCNET_LIB_DIR:-$HOME/HCnetARM/HCNetSDKV6.1.11.30_build20260805_ArmLinux64/MakeAll}"
export LD_LIBRARY_PATH="$HCNET_LIB_DIR:$HCNET_LIB_DIR/HCNetSDKCom"
export AISCALE_CAMERA_USER="${CAMERA_USER:-admin}"
read -rsp 'Camera password: ' AISCALE_CAMERA_PASSWORD
echo
export AISCALE_CAMERA_PASSWORD
dir=$(mktemp -d "$HOME/aiscale-snapshot.XXXXXX")
state="$HOME/.config/aiscale-edge/camera-capture.state"
if timeout 30s "$HOME/aiscale-edge/build/hcnet-probe" "$CAMERA_HOST" "$CAMERA_PORT" "${CAMERA_CHANNEL:-1}" "$dir/capture.jpg"; then
    result=ok
    rc=0
else
    rc=$?
    result=failed
fi
unset AISCALE_CAMERA_PASSWORD
tmp=$(mktemp "${state}.XXXXXX")
printf '%s %s %s %s\n' "$CAMERA_HOST" "$CAMERA_PORT" "$result" "$(date +%s)" > "$tmp"
mv "$tmp" "$state"
if [[ $rc == 0 && -n ${DISPLAY:-} ]]; then xdg-open "$dir/capture.jpg" >/dev/null 2>&1 & fi
exit "$rc"
