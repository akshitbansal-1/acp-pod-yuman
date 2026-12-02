"""Print the API's OpenAPI schema (no database needed): `python -m ops_copilot.api.openapi`."""
import json

from .app import create_app

if __name__ == "__main__":
    print(json.dumps(create_app().openapi(), indent=2))
