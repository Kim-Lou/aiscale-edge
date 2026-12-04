#!/usr/bin/env bash
set -euo pipefail

work=$(mktemp -d "${TMPDIR:-/tmp}/aiscale-github.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

git clone --depth 1 --single-branch --branch main \
    https://github.com/Kim-Lou/aiscale-edge.git "$work/source"
cd "$work/source"
printf 'GitHub commit: %s\n' "$(git rev-parse --short HEAD)"

if [[ ! -f deploy/k1mini/package-release.sh || ! -f deploy/k1mini/rollout-release.sh ]]; then
    printf 'The full release updater has not been published to GitHub main yet.\n' >&2
    exit 1
fi
bash deploy/k1mini/package-release.sh update "$work/update.tgz"
bash deploy/k1mini/rollout-release.sh update "$work/update.tgz"
