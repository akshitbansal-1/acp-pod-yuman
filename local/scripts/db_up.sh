#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
kubectl --context kind-ops-lab apply -f local/manifests/ops-copilot/namespace.yaml
kubectl --context kind-ops-lab apply -f local/manifests/postgres.yaml
kubectl --context kind-ops-lab -n ops rollout status statefulset/postgres --timeout=300s
kubectl --context kind-ops-lab top nodes
