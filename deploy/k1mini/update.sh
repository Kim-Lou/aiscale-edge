#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."

if [[ $(uname -s) != Linux || $(uname -m) != aarch64 ]]; then
    echo 'Run this script on the K1 MINI Linux aarch64 target.' >&2
    exit 1
fi
if [[ -n $(git status --porcelain) ]]; then
    echo 'The checkout has local changes. Save them before updating.' >&2
    exit 1
fi

git pull --ff-only
exec ./deploy/k1mini/build.sh
