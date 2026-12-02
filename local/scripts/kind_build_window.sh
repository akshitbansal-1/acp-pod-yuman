#!/usr/bin/env bash
# Preserve kind containers/data while isolating test/build work in the small Colima VM.
set -euo pipefail
case "${1:?usage: kind_build_window.sh pause|resume}" in
  pause)
    docker --context colima-ops-lab stop --timeout 30 \
      ops-lab-worker ops-lab-worker2 ops-lab-control-plane
    ;;
  resume)
    docker --context colima-ops-lab start \
      ops-lab-control-plane ops-lab-worker ops-lab-worker2
    for ((attempt=0; attempt<30; attempt++)); do
      if kubectl --context kind-ops-lab wait --for=condition=Ready node --all \
          --timeout=10s --request-timeout=15s; then
        exit 0
      fi
      sleep 2
    done
    echo "kind nodes did not become Ready" >&2; exit 1
    ;;
  *) echo "usage: kind_build_window.sh pause|resume" >&2; exit 2 ;;
esac
