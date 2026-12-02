# Sourced by deploy scripts. Needs `make ui` (Gitea on localhost:3001) and .env.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
set -a; . "$ROOT/.env"; set +a
GITEA=localhost:3001
clone_gitops() {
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
  D=apps/dummy-adserver
}
set_track() { # track version fault
  local f="$D/$1/deployment.yaml"
  V="$2" F="$3" yq -i '
    .metadata.labels.version = strenv(V) |
    .spec.template.metadata.labels.version = strenv(V) |
    (.spec.template.spec.containers[0].env[] | select(.name=="VERSION")).value = strenv(V) |
    (.spec.template.spec.containers[0].env[] | select(.name=="FAULT")).value = strenv(F)' "$f"
}
get_track() { # track field(version|fault)
  local f="$D/$1/deployment.yaml"
  if [ "$2" = version ]; then yq '.metadata.labels.version' "$f"
  else yq '.spec.template.spec.containers[0].env[] | select(.name=="FAULT") | .value' "$f"; fi
}
push() { git add -A; git diff --cached --quiet && { echo "no change"; return; }; git commit -qm "$1"; git push -q origin main; echo "pushed: $1"; }
