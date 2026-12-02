#!/usr/bin/env bash
# P2 acceptance needs metrics collection, but not the operator or host exporters.
set -euo pipefail
case "${1:?usage: monitoring_window.sh pause|resume}" in
  pause)
    kubectl --context kind-ops-lab -n monitoring scale \
      deployment/kube-prometheus-stack-operator --replicas=0
    kubectl --context kind-ops-lab -n monitoring patch \
      daemonset/kube-prometheus-stack-prometheus-node-exporter --type=merge \
      -p '{"spec":{"template":{"spec":{"nodeSelector":{"ops-p2-paused":"true"}}}}}'
    ;;
  resume)
    kubectl --context kind-ops-lab -n monitoring patch \
      daemonset/kube-prometheus-stack-prometheus-node-exporter --type=merge \
      -p '{"spec":{"template":{"spec":{"nodeSelector":{"ops-p2-paused":null}}}}}'
    kubectl --context kind-ops-lab -n monitoring scale \
      deployment/kube-prometheus-stack-operator --replicas=1
    ;;
  *) echo "usage: monitoring_window.sh pause|resume" >&2; exit 2 ;;
esac
