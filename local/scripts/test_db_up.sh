#!/usr/bin/env bash
set -euo pipefail

name=ops-copilot-test-db
if docker inspect "$name" >/dev/null 2>&1; then
  if [[ $(docker inspect --format '{{.Config.Image}}' "$name") != postgres:16.16 ]] || \
     [[ $(docker inspect --format '{{(index (index .HostConfig.PortBindings "5432/tcp") 0).HostIp}}:{{(index (index .HostConfig.PortBindings "5432/tcp") 0).HostPort}}' "$name") != 127.0.0.1:55432 ]]; then
    echo "Existing $name has a different image or port binding; leaving it untouched." >&2
    exit 1
  fi
  docker start "$name" >/dev/null
else
  docker run -d --name "$name" -p 127.0.0.1:55432:5432 \
    -e POSTGRES_USER=ops_test -e POSTGRES_PASSWORD=ops_test -e POSTGRES_DB=ops_test \
    postgres:16.16 >/dev/null
fi

for ((i=0; i<60; i++)); do
  if docker exec "$name" pg_isready -U ops_test -d ops_test >/dev/null 2>&1; then
    echo "Test database is ready on 127.0.0.1:55432"
    exit 0
  fi
  sleep 1
done
echo "Test database did not become ready" >&2
exit 1
