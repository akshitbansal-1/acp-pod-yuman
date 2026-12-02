#!/usr/bin/env bash
# Hold P3 acceptance after measured overload; preserve all state and broker data.
set -euo pipefail
kubectl --context kind-ops-lab -n ops scale deployment/ops-capture deployment/ops-worker --replicas=0
bash "$(dirname "$0")/pause_load.sh"
