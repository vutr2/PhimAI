from __future__ import annotations

import json
import logging

import pytest

from phimai.core.logging import JsonFormatter, request_id_var
from phimai.observability.redaction import REDACTED, redact, redact_text


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("postgresql+psycopg://phimai:s3cr3t@db:5432/x failed", "s3cr3t"),
        ("redis://:brokerpw@broker:6380/0", "brokerpw"),
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi.payload.sig"),
        ("https://r2.example/obj?X-Amz-Signature=abcdef123&X-Amz-Expires=300", "abcdef123"),
        ("https://api.example/v1?api_key=topsecret", "topsecret"),
    ],
)
def test_redact_text_removes_credentials(raw: str, secret: str) -> None:
    cleaned = redact_text(raw)
    assert secret not in cleaned
    assert REDACTED in cleaned


def test_redact_nested_structures() -> None:
    data = {
        "user": "u1",
        "password": "pw",
        "nested": {"api_key": "k", "items": [{"refresh_token": "t"}, "redis://:pw2@h:1/0"]},
        "blob": b"\x00" * 10,
        "count": 3,
    }
    out = redact(data)
    assert out["user"] == "u1"
    assert out["password"] == REDACTED
    assert out["nested"]["api_key"] == REDACTED
    assert out["nested"]["items"][0]["refresh_token"] == REDACTED
    assert "pw2" not in out["nested"]["items"][1]
    assert out["blob"] == "<10 bytes>"
    assert out["count"] == 3


def test_json_formatter_redacts_fields_and_adds_correlation() -> None:
    formatter = JsonFormatter(redact)
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "connect %s", ("redis://:pw@h:1/0",), None
    )
    record.fields = {"token": "abc", "project_id": "p1"}
    token = request_id_var.set("req-12345678")
    try:
        line = json.loads(formatter.format(record))
    finally:
        request_id_var.reset(token)
    assert line["request_id"] == "req-12345678"
    assert line["fields"] == {"token": REDACTED, "project_id": "p1"}
    assert "pw" not in line["message"]
