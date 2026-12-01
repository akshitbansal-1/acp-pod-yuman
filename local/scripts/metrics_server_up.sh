#!/usr/bin/env bash
# Official installation and kind's test-only kubelet certificate override:
# https://github.com/kubernetes-sigs/metrics-server/tree/v0.9.1#installation
# https://github.com/kubernetes-sigs/metrics-server/tree/v0.9.1#configuration
set -euo pipefail

manifest="$(mktemp)"
trap 'rm -f "$manifest"' EXIT
curl --fail --silent --show-error --location \
  https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.9.1/components.yaml \
  --output "$manifest"
yq -i '(select(.kind == "Deployment").spec.template.spec.containers[0].args) += ["--kubelet-insecure-tls"]' "$manifest"
kubectl --context kind-ops-lab apply -f "$manifest"
kubectl --context kind-ops-lab -n kube-system rollout status deployment/metrics-server --timeout=180s
kubectl --context kind-ops-lab wait apiservice/v1beta1.metrics.k8s.io --for=condition=Available --timeout=60s
kubectl --context kind-ops-lab top nodes
