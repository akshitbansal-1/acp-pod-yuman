#!/usr/bin/env bash
# Sync local/gitops-seed into Gitea ops/gitops and apply ArgoCD Applications.
set -euo pipefail
. "$(dirname "$0")/_common.sh"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
# Git receives credentials through askpass, never through its URL or output.
cat > "$WORK/askpass" <<'ASKPASS'
#!/usr/bin/env bash
case "$1" in
  *Username*) printf '%s\n' ops ;;
  *Password*) printf '%s\n' "$GITEA_ADMIN_PASSWORD" ;;
esac
ASKPASS
chmod 700 "$WORK/askpass"
export GIT_ASKPASS="$WORK/askpass" GIT_TERMINAL_PROMPT=0
git clone -q "http://${GITEA}/ops/gitops.git" "$WORK/g"
cd "$WORK/g"; git config user.name ops; git config user.email ops@example.local
git checkout -q -B main
cp -R "$ROOT/local/gitops-seed/." .
git add -A
git diff --cached --quiet || { git commit -qm "seed gitops"; git push -q origin main; }
kubectl --context kind-ops-lab apply -f "$ROOT/local/gitops-seed/argocd/"
