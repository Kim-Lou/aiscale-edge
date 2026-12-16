#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
mode=${1:?Usage: package-release.sh full|update OUTPUT [SDK]}
output=${2:?Specify the output archive}
case "$output" in /*) ;; *) output="$PWD/$output" ;; esac
case "$mode" in full|update) ;; *) exit 2 ;; esac
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cd "$root"
mkdir -p "$stage/source/preview" "$stage/source/config"
cp -R README.md Makefile src deploy tools tests "$stage/source/"
cp config/k1mini.conf.example "$stage/source/config/"
cp preview/DS-DIGIB-2.ttf "$stage/source/preview/"
if [[ "$mode" == full ]]; then
    sdk=${3:-"$root/../HCnetARM/HCNetSDKV6.1.11.30_build20260805_ArmLinux64"}
    test -r "$sdk/incCn/HCNetSDK.h"
    test -r "$sdk/MakeAll/libhcnetsdk.so"
    mkdir "$stage/sdk"
    cp -R "$sdk/incCn" "$sdk/MakeAll" "$stage/sdk/"
fi
git -C "$root" rev-parse --short HEAD >"$stage/revision"
if [[ -n $(git -C "$root" status --porcelain) ]]; then
    printf '%s\n' 'local changes included' >>"$stage/revision"
fi
tar_options=()
if tar --version | head -1 | grep -q libarchive; then
    tar_options+=(--no-xattrs --no-acls --no-fflags)
fi
COPYFILE_DISABLE=1 tar "${tar_options[@]}" --exclude=.DS_Store --exclude='._*' \
    --exclude=k1mini.conf --exclude=__pycache__ --exclude='*.pyc' -czf "$output" -C "$stage" .
printf 'Created %s\n' "$output"
