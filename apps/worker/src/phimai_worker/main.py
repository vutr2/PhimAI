"""Process entry point for the Celery CLI: ``celery -A phimai_worker.main:celery_app worker``.

Settings are loaded (and validated, fail closed) at import time only here, never in app.py, so tests
can build isolated apps.
"""

from __future__ import annotations

from phimai.core.config import get_settings
from phimai.core.logging import configure_logging
from phimai.observability.redaction import redact
from phimai_worker.app import create_celery_app

_settings = get_settings()
configure_logging(_settings.log_level.value, redact)
celery_app = create_celery_app(_settings)
