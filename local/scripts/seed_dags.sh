#!/usr/bin/env bash
# Push local/dags-seed into Gitea ops/dags (git-sync picks it up within 30 s).
set -euo pipefail
. "$(dirname "$0")/_common.sh"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
git clone -q "http://ops:${GITEA_ADMIN_PASSWORD}@${GITEA}/ops/dags.git" "$WORK/d" 2>/dev/null
cd "$WORK/d"; git config user.name ops; git config user.email ops@example.local
git checkout -q -B main
cp -R "$ROOT/local/dags-seed/." .
git add -A
git diff --cached --quiet && { echo "dags: no change"; exit 0; }
git commit -qm "seed dags"; git push -q origin main; echo "dags pushed"
