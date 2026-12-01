#!/usr/bin/env python3
"""Fail ops-test early with a useful, credential-free test database prerequisite."""
import os

import psycopg

try:
    with psycopg.connect(os.environ.get(
        "OPS_TEST_DATABASE_URL",
        "postgresql://ops_test:ops_test@127.0.0.1:55432/ops_test",
    ), connect_timeout=2):
        pass
except psycopg.Error:
    raise SystemExit("Test Postgres is unavailable; run make test-db-up, then make ops-test") from None
