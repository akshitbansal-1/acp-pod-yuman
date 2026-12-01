#!/usr/bin/env bash
# Fill the airflow-workers pool: add one hog replica at a time until one hog pod is Pending, then
# over-subscribe with extra Pending hogs so capacity freed by finishing workers goes to hogs, not new workers.
set -euo pipefail
K="kubectl --context kind-ops-lab"
$K apply -f "$(dirname "$0")/../manifests/hog.yaml" >/dev/null
for n in $(seq 1 30); do
  $K -n capacity scale deploy/hog --replicas=$n >/dev/null
  for _ in $(seq 10); do
    sleep 3
    pending=$($K -n capacity get pods --field-selector=status.phase=Pending --no-headers 2>/dev/null | wc -l)
    [ "$pending" -ge 1 ] && {
      $K -n capacity scale deploy/hog --replicas=$((n + 8)) >/dev/null
      echo "pool full with $n hog replicas ($pending Pending), over-subscribed to $((n + 8))"; exit 0; }
    ready=$($K -n capacity get deploy hog -o jsonpath='{.status.readyReplicas}')
    [ "${ready:-0}" -ge "$n" ] && break
  done
done
echo "pool never filled" >&2; exit 1
