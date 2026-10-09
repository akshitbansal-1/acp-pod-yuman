#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/_common.sh"; clone_gitops
V=$(get_track pilot version); F=$(get_track pilot fault)
set_track master "$V" "$F"
push "promote $V (fault=$F) to master"
