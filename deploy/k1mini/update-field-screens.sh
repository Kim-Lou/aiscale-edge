#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
failed=0

update_board() {
    local name=$1 target=$2 stage
    printf '\nUpdating %s (%s)\n' "$name" "$target"
    stage=$(ssh -o ConnectTimeout=5 "$target" \
        "test \"\$(hostname)\" = '$name' && mktemp -d /tmp/aiscale-screen.XXXXXXXX") || return 1
    [[ "$stage" =~ ^/tmp/aiscale-screen\.[a-zA-Z0-9]+$ ]] || return 1

    if ! scp -o ConnectTimeout=5 field-screen.py ../../preview/DS-DIGIB-2.ttf "$target:$stage/"; then
        ssh -o ConnectTimeout=5 "$target" "rm -rf -- '$stage'" || true
        return 1
    fi
    ssh -o ConnectTimeout=5 "$target" "bash -s -- '$name' '$stage'" < apply-field-screen.sh
}

update_board scale001 kickpi@192.168.1.121 || failed=1
update_board scale002 kickpi@192.168.1.136 || failed=1
exit "$failed"
