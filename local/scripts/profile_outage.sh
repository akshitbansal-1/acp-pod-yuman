#!/usr/bin/env bash
# P2 acceptance: keep Gitea down for five minutes, then restore the existing workload.
set -euo pipefail
restore() {
  kubectl --context kind-ops-lab -n gitea scale deployment/gitea --replicas=1
  kubectl --context kind-ops-lab -n gitea rollout status deployment/gitea --timeout=180s
}
trap restore EXIT
kubectl --context kind-ops-lab -n gitea scale deployment/gitea --replicas=0
kubectl --context kind-ops-lab -n gitea wait --for=delete pod -l app.kubernetes.io/name=gitea --timeout=120s
echo "Gitea stopped: $(date -u +%FT%TZ)"
sleep 300
echo "Five-minute outage finished: $(date -u +%FT%TZ)"
