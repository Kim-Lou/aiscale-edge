#!/usr/bin/env bash
set -euo pipefail
mode=${1:?Usage: rollout-release.sh full|update PACKAGE [scale001|scale002]}
archive=${2:?Specify the release archive}
board=${3:-both}
case "$mode" in full|update) ;; *) exit 2 ;; esac
case "$board" in scale001|scale002|both) ;; *) exit 2 ;; esac
[[ -r "$archive" ]]
failed=0

rollout() {
    local name=$1 target=$2 stage
    printf '\n%s %s\n' "$mode" "$name"
    if ! stage=$(ssh -o ConnectTimeout=5 "$target" "
        actual=\$(hostname) || exit 1
        if [ \"\$actual\" != '$name' ]; then
            printf 'Expected hostname %s, got %s\\n' '$name' \"\$actual\" >&2
            exit 1
        fi
        arch=\$(uname -m) || exit 1
        if [ \"\$arch\" != aarch64 ]; then
            printf 'Expected aarch64, got %s\\n' \"\$arch\" >&2
            exit 1
        fi
        mktemp -d /tmp/aiscale-release.XXXXXXXX
    "); then
        printf '%s: SSH preflight failed before upload.\n' "$name" >&2
        return 1
    fi
    if [[ ! "$stage" =~ ^/tmp/aiscale-release\.[a-zA-Z0-9]+$ ]]; then
        printf '%s: unexpected staging path: %q\n' "$name" "$stage" >&2
        return 1
    fi
    if scp -o ConnectTimeout=5 "$archive" "$target:$stage/release.tgz"; then
        ssh -tt -o ConnectTimeout=5 "$target" \
            "tar -xzf '$stage/release.tgz' -C '$stage' &&
             bash '$stage/source/deploy/k1mini/install-release.sh' '$mode' '$name' '$stage'" </dev/tty
    else
        return 1
    fi
}

if [[ "$board" == both || "$board" == scale001 ]]; then
    rollout scale001 "kickpi@${SCALE001_HOST:-192.168.1.121}" || failed=1
fi
if [[ "$board" == both || "$board" == scale002 ]]; then
    rollout scale002 "kickpi@${SCALE002_HOST:-192.168.1.137}" || failed=1
fi
exit "$failed"
