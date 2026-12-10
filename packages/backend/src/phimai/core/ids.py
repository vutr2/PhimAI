"""Identifier helpers. All persistent identifiers are server-generated UUIDs."""

from __future__ import annotations

import re
import uuid

_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def new_id() -> uuid.UUID:
    return uuid.uuid4()


def new_request_id() -> str:
    return uuid.uuid4().hex


def is_safe_request_id(value: str) -> bool:
    """Accept an inbound correlation ID only if short and free of control/log-injection chars."""
    return bool(_REQUEST_ID.fullmatch(value))
