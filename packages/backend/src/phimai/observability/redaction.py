"""Redaction of secrets and credentials from log/trace payloads.

Two layers: values under sensitive keys are replaced entirely, and free text is scrubbed of
URL credentials, bearer tokens and signed-URL query parameters. Redaction is best-effort defence
in depth; code must still avoid logging sensitive values in the first place.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

REDACTED = "[REDACTED]"
_MAX_DEPTH = 8

_SENSITIVE_KEY = re.compile(
    r"(pass(word|wd)?|secret|token|authorization|api[_-]?key|signature|cookie|session"
    r"|credential|private[_-]?key|dsn|signed[_-]?url|jwt|otp)",
    re.IGNORECASE,
)
_URL_CREDENTIALS = re.compile(
    r"(?P<scheme>\b[a-z][a-z0-9+.-]*://)[^/\s:@]*:[^/\s@]+@", re.IGNORECASE
)
_BEARER = re.compile(r"(?P<prefix>\bBearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_QUERY_SECRET = re.compile(
    r"(?P<prefix>[?&](?:X-Amz-Signature|X-Amz-Credential|X-Amz-Security-Token|signature|sig"
    r"|token|access_token|api_key|apikey|key)=)[^&\s#]+",
    re.IGNORECASE,
)


def is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key))


def redact_text(text: str) -> str:
    text = _URL_CREDENTIALS.sub(lambda m: f"{m.group('scheme')}{REDACTED}@", text)
    text = _BEARER.sub(lambda m: f"{m.group('prefix')}{REDACTED}", text)
    return _QUERY_SECRET.sub(lambda m: f"{m.group('prefix')}{REDACTED}", text)


def redact(value: Any, _depth: int = 0) -> Any:
    """Return a redacted copy of ``value`` (mappings, sequences and strings are traversed)."""
    if _depth > _MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, bytes | bytearray):
        return f"<{len(value)} bytes>"
    if isinstance(value, Mapping):
        return {
            str(k): (REDACTED if is_sensitive_key(str(k)) else redact(v, _depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, Sequence):
        return [redact(item, _depth + 1) for item in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return redact_text(str(value))
