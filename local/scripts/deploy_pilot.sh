#!/usr/bin/env bash
set -euo pipefail
V="${1:?usage: deploy_pilot.sh <version> <fault>}"; F="${2:-none}"
. "$(dirname "$0")/_common.sh"; clone_gitops
set_track pilot "$V" "$F"
push "deploy pilot $V fault=$F"
