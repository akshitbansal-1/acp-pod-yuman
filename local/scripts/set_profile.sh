#!/usr/bin/env bash
# Change the service profile and pilot in the same local Gitea commit.
set -euo pipefail
DELAY="${1:?usage: set_profile.sh <initial-delay-seconds> <version> [fault] [valid|invalid]}"
VERSION="${2:?usage: set_profile.sh <initial-delay-seconds> <version> [fault] [valid|invalid]}"
FAULT="${3:-none}"
MODE="${4:-valid}"
[[ "$DELAY" =~ ^[0-9]+$ ]] || { echo "delay must be a nonnegative integer" >&2; exit 2; }
[[ "$MODE" = valid || "$MODE" = invalid ]] || { echo "mode must be valid or invalid" >&2; exit 2; }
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
D=apps/dummy-adserver
DELAY="$DELAY" yq -i '
  .spec.verification.initialDelaySeconds = (strenv(DELAY) | tonumber) |
  del(.spec.unexpectedP2Field)' "$D/ops-profile.yaml"
if [ "$MODE" = invalid ]; then
  yq -i '.spec.unexpectedP2Field = true' "$D/ops-profile.yaml"
fi
set_track pilot "$VERSION" "$FAULT"
git add "$D/ops-profile.yaml" "$D/pilot/deployment.yaml"
if ! git diff --cached --quiet; then
  git commit -qm "profile delay=$DELAY pilot=$VERSION fault=$FAULT mode=$MODE"
  git push -q origin main
fi
git rev-parse HEAD
