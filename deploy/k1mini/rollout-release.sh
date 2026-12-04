#!/usr/bin/env bash
set -euo pipefail
mode=${1:?Usage: rollout-release.sh full|update PACKAGE}
archive=${2:?Specify the release archive}
case "$mode" in full|update) ;; *) exit 2 ;; esac
failed=0

rollout() {
    local name=$1 target=$2 stage
    printf '\n%s %s\n' "$mode" "$name"
    stage=$(ssh -o ConnectTimeout=5 "$target" \
        "test \"\$(hostname)\" = '$name' && mktemp -d /tmp/aiscale-release.XXXXXXXX") || return 1
    [[ "$stage" =~ ^/tmp/aiscale-release\.[a-zA-Z0-9]+$ ]] || return 1
    if scp -o ConnectTimeout=5 "$archive" "$target:$stage/release.tgz"; then
        ssh -t -o ConnectTimeout=5 "$target" \
            "tar -xzf '$stage/release.tgz' -C '$stage' &&
             bash '$stage/source/deploy/k1mini/install-release.sh' '$mode' '$name' '$stage'"
    else
        return 1
    fi
}

rollout scale001 kickpi@192.168.1.121 || failed=1
rollout scale002 kickpi@192.168.1.136 || failed=1
exit "$failed"
