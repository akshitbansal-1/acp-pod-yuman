#!/usr/bin/env bash
# P3 acceptance only; preserves the broker PVC and topic data.
set -euo pipefail
case "${1:?usage: bus_outage.sh down|up}" in
  down)
    kubectl --context kind-ops-lab -n ops scale statefulset/redpanda --replicas=0
    kubectl --context kind-ops-lab -n ops wait --for=delete pod/redpanda-0 --timeout=180s
    ;;
  up)
    kubectl --context kind-ops-lab -n ops scale statefulset/redpanda --replicas=1
    kubectl --context kind-ops-lab -n ops rollout status statefulset/redpanda --timeout=300s
    kubectl --context kind-ops-lab top nodes
    ;;
  *) echo "usage: bus_outage.sh down|up" >&2; exit 2 ;;
esac
