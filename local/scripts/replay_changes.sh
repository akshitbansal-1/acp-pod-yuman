#!/usr/bin/env bash
# P3 acceptance: rewind intake; database idempotency must preserve business state.
set -euo pipefail
restore() {
  kubectl --context kind-ops-lab -n ops scale deployment/ops-worker --replicas=2
  kubectl --context kind-ops-lab -n ops rollout status deployment/ops-worker --timeout=180s
}
trap restore EXIT
kubectl --context kind-ops-lab -n ops scale deployment/ops-worker --replicas=0
kubectl --context kind-ops-lab -n ops wait --for=delete pod -l app=ops-worker --timeout=180s
kubectl --context kind-ops-lab -n ops exec redpanda-0 -- \
  rpk group seek ops-worker-changes --to start --topics ops.changes
