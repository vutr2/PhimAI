"""Export the OpenAPI schema used to generate web types (packages/contracts).

Usage: python -m phimai_api.openapi > packages/contracts/openapi.json
Uses placeholder, non-secret settings: schema generation never connects to any dependency.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from pydantic import SecretStr

from phimai.core.config import Environment, Settings
from phimai_api.main import create_app

_PLACEHOLDER = Settings(
    env=Environment.LOCAL,
    database_url=SecretStr(
        "postgresql+psycopg://schema:schema@schema.invalid:5432/schema?sslmode=verify-full"
    ),
    redis_cache_url=SecretStr("redis://schema-cache.invalid:6379/0"),
    redis_broker_url=SecretStr("redis://schema-broker.invalid:6380/0"),
)


def build_schema() -> dict[str, Any]:
    return create_app(_PLACEHOLDER).openapi()


def main() -> None:
    sys.stdout.write(
        json.dumps(build_schema(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    main()
