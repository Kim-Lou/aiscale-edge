#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 ]]; then
    echo 'Usage: probe.sh {scan|weight|camera} /path/to/k1mini.conf' >&2
    exit 2
fi

mode=$1
config=$(realpath -- "$2")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
# The operator supplies a trusted shell configuration file.
source "$config"

case "$mode" in
    scan)
        exec ./build/serial-probe scan "${SCAN_PORT:?}" "${SCAN_BAUD:?}" "${SCAN_FORMAT:?}"
        ;;
    weight)
        exec ./build/serial-probe weight "${SCALE_PORT:?}" "${SCALE_BAUD:?}" "${SCALE_FORMAT:?}" \
            "${SCALE_UNIT:?}" "${SCALE_FUNCTION:?}" "${SCALE_START:?}" "${SCALE_COUNT:?}"
        ;;
    camera)
        default_sdk=../HCnetARM/HCNetSDKV6.1.11.30_build20260805_ArmLinux64
        installed_sdk="$HOME/.local/share/aiscale-edge/sdk"
        if [[ -f "$installed_sdk/MakeAll/libhcnetsdk.so" ]]; then
            default_sdk="$installed_sdk"
        fi
        sdk=${HCNET_SDK:-$default_sdk}
        HCNET_LIB_DIR=$(realpath -- "$sdk/MakeAll")
        export HCNET_LIB_DIR
        export LD_LIBRARY_PATH="$HCNET_LIB_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
        export AISCALE_CAMERA_USER="${CAMERA_USER:?}"
        : "${CAMERA_HOST:?}" "${CAMERA_PORT:?}" "${CAMERA_CHANNEL:?}" "${CAPTURE_DIR:?}"
        if [[ $CAPTURE_DIR != /* || ! -d $CAPTURE_DIR ]]; then
            echo 'CAPTURE_DIR must be an existing absolute directory.' >&2
            exit 2
        fi
        if [[ -z ${AISCALE_CAMERA_PASSWORD:-} ]]; then
            read -r -s -p 'Camera password: ' AISCALE_CAMERA_PASSWORD
            printf '\n' >&2
        fi
        export AISCALE_CAMERA_PASSWORD
        output="$CAPTURE_DIR/capture-$(date -u +%Y%m%dT%H%M%S)-$$.jpg"
        exec timeout 30s ./build/hcnet-probe "$CAMERA_HOST" "$CAMERA_PORT" "$CAMERA_CHANNEL" "$output"
        ;;
    *)
        echo "Unknown probe: $mode" >&2
        exit 2
        ;;
esac
