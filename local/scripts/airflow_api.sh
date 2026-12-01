# Sourced. Needs `kubectl port-forward` to the Airflow webserver on :8082 (started by `af_pf`).
AF=http://localhost:8082
af_pf() {
  kubectl --context kind-ops-lab -n airflow port-forward svc/airflow-webserver 8082:8080 >/dev/null 2>&1 &
  AF_PF=$!; trap 'kill $AF_PF 2>/dev/null' EXIT
  for _ in $(seq 30); do curl -s -o /dev/null $AF/health && return; sleep 2; done
  echo "airflow webserver not reachable" >&2; return 1
}
af() { curl -sf -u "$AIRFLOW_USER:$AIRFLOW_PASSWORD" -H 'Content-Type: application/json' "$@"; }
