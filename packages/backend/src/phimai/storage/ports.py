"""Object storage port. Private bucket only; access is granted per request by short-lived URLs.

Object keys are random and scoped (``quarantine/<user>/<project>/<random>``,
``assets/<user>/<project>/<random>``), but authorization never relies on key names: ownership is
checked in PostgreSQL (RLS) before any URL is issued.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

# Defaults from handouts §14: upload URLs 10 minutes, download URLs 5 minutes.
UPLOAD_URL_TTL_SECONDS = 600
DOWNLOAD_URL_TTL_SECONDS = 300

_KEY = re.compile(r"^(quarantine|assets)/[0-9a-f-]{36}/[0-9a-f-]{36}/[0-9a-f]{32}$")

KeyArea = Literal["quarantine", "assets"]


def new_object_key(area: KeyArea, user_id: UUID, project_id: UUID) -> str:
    return f"{area}/{user_id}/{project_id}/{secrets.token_hex(16)}"


def is_valid_key(key: str) -> bool:
    return bool(_KEY.fullmatch(key))


@dataclass(frozen=True, slots=True)
class SignedRequest:
    """A bearer credential: never logged, cached or stored."""

    method: Literal["PUT", "GET"]
    url: str
    headers: dict[str, str]
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    size_bytes: int
    content_type: str | None


class ObjectStore(Protocol):
    def presign_upload(
        self, key: str, *, content_type: str, size_bytes: int, ttl_seconds: int
    ) -> SignedRequest: ...

    def presign_download(
        self, key: str, *, filename: str, content_type: str, ttl_seconds: int
    ) -> SignedRequest: ...

    def head(self, key: str) -> ObjectInfo | None: ...

    def read(self, key: str, *, max_bytes: int) -> bytes: ...

    def write(self, key: str, data: bytes, *, content_type: str) -> None: ...

    def delete(self, key: str) -> None: ...


class ObjectTooLargeError(Exception):
    """The stored object is larger than the caller allowed; nothing beyond the limit was read."""
