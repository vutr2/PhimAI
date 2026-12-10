"""Structured JSON logging with request/run/job correlation IDs.

A redactor is injected by the composition root (normally ``phimai.observability.redaction.redact``)
so core does not depend on observability. Structured fields are passed as
``logger.info("msg", extra={"fields": {...}})`` and are always redacted before output.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

Redactor = Callable[[Any], Any]

request_id_var: ContextVar[str | None] = ContextVar("phimai_request_id", default=None)
run_id_var: ContextVar[str | None] = ContextVar("phimai_run_id", default=None)
job_id_var: ContextVar[str | None] = ContextVar("phimai_job_id", default=None)


class JsonFormatter(logging.Formatter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self._redact = redactor

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": self._redact(record.getMessage()),
        }
        for key, var in (
            ("request_id", request_id_var),
            ("run_id", run_id_var),
            ("job_id", job_id_var),
        ):
            value = var.get()
            if value is not None:
                payload[key] = value
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload["fields"] = self._redact(fields)
        if record.exc_info:
            payload["exception"] = self._redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str, redactor: Redactor) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(redactor))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
