#!/usr/bin/env bash
set -euo pipefail
kubectl --context kind-ops-lab -n capacity scale deploy/hog --replicas=0 2>/dev/null || true
echo "hogs removed"
