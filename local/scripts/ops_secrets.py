#!/usr/bin/env python3
"""Apply lab secrets from Make's environment without exposing their values."""
import base64
import json
import os
import subprocess
from urllib.parse import quote


def apply_secret(name: str, values: dict[str, str]) -> None:
    document = {
        "apiVersion": "v1", "kind": "Secret",
        "metadata": {"name": name, "namespace": "ops"},
        "data": {key: base64.b64encode(value.encode()).decode()
                 for key, value in values.items()},
    }
    result = subprocess.run(
        ["kubectl", "--context", "kind-ops-lab", "apply", "-f", "-"],
        input=json.dumps(document), text=True, capture_output=True,
    )
    if result.returncode:
        raise SystemExit(f"Could not apply Secret {name}; secret values withheld")
    print(result.stdout.strip())


if __name__ == "__main__":
    password = os.environ.get("OPS_POSTGRES_PASSWORD", "")
    if not password:
        raise SystemExit("Set OPS_POSTGRES_PASSWORD in .env before make ops-secrets/db-up")
    defined = os.environ.get("ANTHROPIC_FROM_ENV_FILE", "").split()
    values = {key: os.environ[key] for key in defined if os.environ.get(key)}
    if "ANTHROPIC_AUTH_TOKEN" in defined:
        values.pop("ANTHROPIC_API_KEY", None)
    values.update({key: os.environ.get(key, "")
                   for key in ("AIRFLOW_USER", "AIRFLOW_PASSWORD")})
    values["GITHUB_TOKEN"] = os.environ.get("GITHUB_TOKEN", "")
    values["OPS_DATABASE_URL"] = (
        f"postgresql://ops_copilot:{quote(password, safe='')}@postgres.ops:5432/ops_copilot")
    apply_secret("ops-postgres", {"POSTGRES_PASSWORD": password})
    apply_secret("ops-copilot-secrets", values)
