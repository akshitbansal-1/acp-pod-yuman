#!/usr/bin/env bash
# All ops workloads use pool=apps; load only that node to avoid parallel imports in Colima.
set -euo pipefail
kind load docker-image ops-copilot:dev --name ops-lab --nodes ops-lab-worker
