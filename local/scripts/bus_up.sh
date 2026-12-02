#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
kubectl --context kind-ops-lab apply -f local/manifests/ops-copilot/namespace.yaml
kubectl --context kind-ops-lab apply -f local/manifests/redpanda.yaml
kubectl --context kind-ops-lab -n ops rollout status statefulset/redpanda --timeout=300s
kubectl --context kind-ops-lab top nodes
kubectl --context kind-ops-lab apply -f local/manifests/redpanda-topics.yaml
kubectl --context kind-ops-lab -n ops wait --for=condition=complete job/ops-topics --timeout=300s
kubectl --context kind-ops-lab -n ops logs job/ops-topics
