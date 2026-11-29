#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."

if [[ $(uname -s) != Linux || $(uname -m) != aarch64 ]]; then
    echo 'This deployment build requires Linux aarch64.' >&2
    exit 1
fi

sdk=${HCNET_SDK:-../HCnetARM/HCNetSDKV6.1.11.30_build20260805_ArmLinux64}
if [[ ! -f "$sdk/incCn/HCNetSDK.h" || ! -f "$sdk/MakeAll/libhcnetsdk.so" ]]; then
    printf 'ARM64 HCNetSDK is missing at %s. Set HCNET_SDK to its root.\n' "$sdk" >&2
    exit 1
fi

make all probes hcnet-probe "HCNET_SDK=$sdk"
printf 'Built AIScale probes for %s\n' "$(git rev-parse --short HEAD)"
