#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/_common.sh"; clone_gitops
set_track master v1 none; set_track pilot v1 none
push "reset master and pilot to v1 fault=none"
