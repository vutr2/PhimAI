"""Create a local-only .env from .env.example with freshly generated secrets.

Every distinct ``__GENERATE_<NAME>__`` token gets one random value, reused wherever the same
token appears (e.g. the Postgres password inside the database URL). Refuses to overwrite an
existing .env so a developer's configuration is never clobbered.
"""

from __future__ import annotations

import re
import secrets
import sys
from pathlib import Path

TOKEN = re.compile(r"__GENERATE_[A-Z0-9_]+__")


def render(template: str) -> str:
    values: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token not in values:
            # URL-safe alphabet without characters that need escaping in redis:// or postgres URLs.
            values[token] = secrets.token_hex(24)
        return values[token]

    return TOKEN.sub(replace, template)


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    example = root / ".env.example"
    target = root / ".env"
    if target.exists():
        print(".env already exists; leaving it unchanged.")
        return 0
    target.write_text(render(example.read_text(encoding="utf-8")), encoding="utf-8")
    target.chmod(0o600)
    print("Created .env with generated local-only secrets (git-ignored).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
