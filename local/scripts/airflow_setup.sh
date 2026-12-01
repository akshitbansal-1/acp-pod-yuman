#!/usr/bin/env bash
# Create the ml_pool pool (default_pool exists already). Idempotent.
set -euo pipefail
. "$(dirname "$0")/_common.sh"; . "$(dirname "$0")/airflow_api.sh"
af_pf
af $AF/api/v1/pools/ml_pool >/dev/null 2>&1 && { echo "ml_pool exists"; exit 0; }
af -X POST $AF/api/v1/pools -d '{"name":"ml_pool","slots":8,"description":"lab ML pool"}' >/dev/null
echo "ml_pool created"
