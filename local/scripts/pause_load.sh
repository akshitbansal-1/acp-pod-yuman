#!/usr/bin/env bash
# Safety stop while no acceptance scenario is running; prepare_v2.sh restores k6 to one replica.
set -euo pipefail
kubectl --context kind-ops-lab -n load scale deployment/k6 --replicas=0
