#!/usr/bin/env bash
# usage: dag_fault.sh <dag_id> slow|fail|none   (sets Airflow Variable FAULT_<dag_id>)
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: $0 <dag_id> slow|fail|none"; exit 1; }
. "$(dirname "$0")/_common.sh"; . "$(dirname "$0")/airflow_api.sh"
af_pf
body="{\"key\":\"FAULT_$1\",\"value\":\"$2\"}"
af -X PATCH "$AF/api/v1/variables/FAULT_$1" -d "$body" >/dev/null 2>&1 \
  || af -X POST $AF/api/v1/variables -d "$body" >/dev/null
echo "FAULT_$1=$2"
