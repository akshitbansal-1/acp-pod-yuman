#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
old=$(kubectl --context kind-ops-lab -n ops get pods -l app=ops-copilot -o jsonpath='{.items[0].metadata.name}')
[[ -n "$old" ]]
kubectl --context kind-ops-lab -n ops delete pod -l app=ops-copilot
kubectl --context kind-ops-lab -n ops rollout status deployment/ops-copilot --timeout=180s
new=$(kubectl --context kind-ops-lab -n ops get pods -l app=ops-copilot -o jsonpath='{.items[0].metadata.name}')
[[ -n "$new" && "$new" != "$old" ]]
mkdir -p local/out/.pf
kubectl --context kind-ops-lab -n ops port-forward deployment/ops-copilot 8080:8080 </dev/null >local/out/.pf/ops-copilot.log 2>&1 &
echo $! >> local/out/.pf/pids
for ((i=0; i<180; i++)); do
  if curl -fsS http://localhost:8080/healthz >/dev/null 2>&1; then
    echo "old_pod=$old new_pod=$new"
    exit 0
  fi
  sleep 1
done
echo "ops-copilot health check timed out" >&2
exit 1
