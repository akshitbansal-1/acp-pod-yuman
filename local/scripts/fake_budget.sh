#!/usr/bin/env bash
# User-approved P3 fake-only allowance; never change a real-model worker's budget.
set -euo pipefail
mode=$(kubectl --context kind-ops-lab -n ops get deployment/ops-worker \
  -o 'jsonpath={.spec.template.spec.containers[0].env[?(@.name=="OPS_LLM_MODE")].value}')
[[ "$mode" == fake ]] || { echo "worker must be in fake mode" >&2; exit 1; }
case "${1:?usage: fake_budget.sh raise|restore}" in
  raise) value=OPS_LLM_MAX_RUNS_PER_DAY=30 ;;
  restore) value=OPS_LLM_MAX_RUNS_PER_DAY- ;;
  *) echo "usage: fake_budget.sh raise|restore" >&2; exit 2 ;;
esac
kubectl --context kind-ops-lab -n ops set env deployment/ops-worker "$value"
kubectl --context kind-ops-lab -n ops rollout status deployment/ops-worker --timeout=180s
kubectl --context kind-ops-lab top nodes
