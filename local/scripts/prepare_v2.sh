#!/usr/bin/env bash
# Run only the servers needed for P0/P1 scenarios; keep UIs and Airflow stopped.
set -euo pipefail

kubectl --context kind-ops-lab -n airflow scale deployment --all --replicas=0
kubectl --context kind-ops-lab -n capacity scale deployment/hog --replicas=0
kubectl --context kind-ops-lab -n airflow scale statefulset/airflow-postgresql --replicas=0
kubectl --context kind-ops-lab -n argocd scale deployment/argocd-applicationset-controller deployment/argocd-server --replicas=0
if kubectl --context kind-ops-lab -n argocd get deployment/argocd-dex-server >/dev/null 2>&1; then
  kubectl --context kind-ops-lab -n argocd scale deployment/argocd-dex-server --replicas=0
fi
kubectl --context kind-ops-lab -n argocd scale deployment/argocd-notifications-controller deployment/argocd-redis deployment/argocd-repo-server --replicas=1
kubectl --context kind-ops-lab -n argocd scale statefulset/argocd-application-controller --replicas=1
kubectl --context kind-ops-lab -n monitoring scale deployment/kube-prometheus-stack-grafana --replicas=0
kubectl --context kind-ops-lab -n logging scale deployment/opensearch-dashboards --replicas=0
kubectl --context kind-ops-lab -n load scale deployment/k6 --replicas=1
