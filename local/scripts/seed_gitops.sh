#!/usr/bin/env bash
# Push local/gitops-seed into Gitea ops/gitops (only if repo empty) and apply ArgoCD Applications.
set -euo pipefail
. "$(dirname "$0")/_common.sh"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
git clone -q "http://ops:${GITEA_ADMIN_PASSWORD}@${GITEA}/ops/gitops.git" "$WORK/g" 2>/dev/null
cd "$WORK/g"; git config user.name ops; git config user.email ops@example.local
git checkout -q -B main
cp -R "$ROOT/local/gitops-seed/." .
git add -A
git diff --cached --quiet || { git commit -qm "seed gitops"; git push -q origin main; }
kubectl --context kind-ops-lab apply -f "$ROOT/local/gitops-seed/argocd/"
