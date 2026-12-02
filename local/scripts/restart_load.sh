#!/usr/bin/env bash
# Run between scenarios only; preserve the configured load rate and script.
set -euo pipefail
kubectl --context kind-ops-lab -n load delete pod -l app=k6
kubectl --context kind-ops-lab -n load rollout status deployment/k6 --timeout=180s
