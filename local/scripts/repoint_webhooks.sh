#!/usr/bin/env bash
# Run between scenarios only; sync just the two P3 webhook senders.
set -euo pipefail
cd "$(dirname "$0")/../.."
kubectl --context kind-ops-lab -n monitoring scale \
  deployment/kube-prometheus-stack-operator --replicas=1
kubectl --context kind-ops-lab -n monitoring rollout status \
  deployment/kube-prometheus-stack-operator --timeout=180s
cd local
helmfile --kube-context kind-ops-lab -l name=argocd sync
helmfile --kube-context kind-ops-lab -l name=kube-prometheus-stack sync
kubectl --context kind-ops-lab top nodes
